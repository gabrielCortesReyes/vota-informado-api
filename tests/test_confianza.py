"""Confianza en la participación: opinión «del distrito», filtro previo e historial de ediciones."""
import pytest

from app.database import SessionLocal
from app.filtro import dato_prohibido, requiere_revision
from app.models import CommentEdit, Parliamentarian, User
from app.security import limiter


def _rut(n: int) -> str:
    s, m = 0, 2
    for d in reversed(str(n)):
        s += int(d) * m
        m = 2 if m == 7 else m + 1
    dv = 11 - s % 11
    return f"{n}-{'0' if dv == 11 else 'K' if dv == 10 else dv}"


def _registrar(api, n: int, nombre: str, comuna: int):
    limiter.reset()
    r = api.post("/auth/register", json={"fiscal_id": _rut(n), "names": nombre, "last_names": "Prueba",
                                         "email": f"{nombre.lower()}@confianza.cl", "password": "clave-segura-1",
                                         "commune_id": comuna})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def escenario(api):
    db = SessionLocal()
    p = Parliamentarian(chamber="diputado", external_id=990101, first_name="Diputada", last_name="Confianza",
                        district="10")
    db.add(p)
    db.commit()
    pid = p.id
    db.close()
    # Ñuñoa (13120) es del distrito 10; Maipú (13101), del 8
    u = {"vecina": _registrar(api, 31_000_001, "Vecina", 13120), "lejana": _registrar(api, 31_000_002, "Lejana", 13101),
         "admin": _registrar(api, 31_000_003, "Admin", 13101)}
    db = SessionLocal()
    db.query(User).filter_by(email="admin@confianza.cl").update({"is_admin": True})
    db.commit()
    db.close()
    yield pid, u
    db = SessionLocal()
    from app.routes.usuario import borrar_usuario
    for uid in [x.id for x in db.query(User).filter(User.email.like("%@confianza.cl"))]:
        borrar_usuario(db, uid)
    db.query(Parliamentarian).filter_by(id=pid).delete()
    db.commit()
    db.close()


def test_nota_y_comentarios_del_distrito(api, escenario):
    pid, u = escenario
    r = api.put(f"/parlamentarios/{pid}/calificacion", json={"score": 5}, headers=u["vecina"]).json()
    assert r["resumen_distrito"]["cantidad"] == 1
    api.put(f"/parlamentarios/{pid}/calificacion", json={"score": 1}, headers=u["lejana"])
    ficha = api.get(f"/parlamentarios/{pid}").json()
    assert ficha["calificacion"]["cantidad"] == 2 and ficha["calificacion"]["promedio"] == 3.0
    assert ficha["calificacion_distrito"]["cantidad"] == 1 and ficha["calificacion_distrito"]["promedio"] == 5.0

    api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Vivo en Ñuñoa"}, headers=u["vecina"])
    api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Vivo en Maipú"}, headers=u["lejana"])
    sellos = {c["text"]: c["del_distrito"] for c in api.get(f"/parlamentarios/{pid}/comentarios").json()}
    assert sellos == {"Vivo en Ñuñoa": True, "Vivo en Maipú": False}


def test_filtro_previo(api, escenario):
    pid, u = escenario
    for texto, motivo in (("Mira www.spam.cl", "enlaces"), ("Llámalo al +56 9 8765 4321", "teléfono"),
                          ("Su RUT es 12.345.678-5", "RUT"), ("Escríbele a x@y.cl", "correos")):
        r = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": texto}, headers=u["vecina"])
        assert r.status_code == 422 and motivo in r.json()["detail"], texto

    # un insulto queda en revisión: solo lo ve su autora
    c = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Es un weoooon"}, headers=u["vecina"]).json()
    assert c["en_revision"]
    assert api.get(f"/parlamentarios/{pid}/comentarios").json() == []
    assert api.get(f"/parlamentarios/{pid}/comentarios", headers=u["lejana"]).json() == []
    assert [x["id"] for x in api.get(f"/parlamentarios/{pid}/comentarios", headers=u["vecina"]).json()] == [c["id"]]
    assert api.get(f"/parlamentarios/{pid}").json()["comentarios"] == 0

    # el admin lo ve en la cola y lo aprueba
    assert api.get("/admin/comentarios/en-revision", headers=u["vecina"]).status_code == 403
    cola = api.get("/admin/comentarios/en-revision", headers=u["admin"]).json()
    assert [x["id"] for x in cola] == [c["id"]] and cola[0]["parlamentario"] == "Diputada Confianza"
    api.patch(f"/admin/comentarios/{c['id']}", json={"hidden": False}, headers=u["admin"])
    publico = api.get(f"/parlamentarios/{pid}/comentarios").json()
    assert [x["id"] for x in publico] == [c["id"]] and not publico[0]["en_revision"]
    assert api.get("/admin/comentarios/en-revision", headers=u["admin"]).json() == []


def test_editar_guarda_historial_y_no_si_esta_reportado(api, escenario):
    pid, u = escenario
    c = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Primera versión"}, headers=u["vecina"]).json()
    r = api.put(f"/comentarios/{c['id']}", json={"text": "Segunda versión"}, headers=u["vecina"])
    assert r.status_code == 200 and r.json()["text"] == "Segunda versión"
    db = SessionLocal()
    assert [e.previous_text for e in db.query(CommentEdit).filter_by(comment_id=c["id"])] == ["Primera versión"]
    db.close()
    # editar con enlaces también se rechaza
    assert api.put(f"/comentarios/{c['id']}", json={"text": "ver bit.ly/x"}, headers=u["vecina"]).status_code == 422

    api.post(f"/comentarios/{c['id']}/reportar", json={"motivo": "ofensivo"}, headers=u["lejana"])
    r = api.put(f"/comentarios/{c['id']}", json={"text": "Tercera versión"}, headers=u["vecina"])
    assert r.status_code == 409 and "reportado" in r.json()["detail"]


def test_filtro_sin_falsos_positivos():
    for texto in ("El boletín 12345-07 es bueno", "En 2025 votó 1234 veces", "Una disputa legítima",
                  "Debería asistir más a la comisión de Hacienda"):
        assert dato_prohibido(texto) is None and not requiere_revision(texto), texto


def test_respuestas_y_me_sirve(api, escenario):
    pid, u = escenario
    c = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Faltó a la comisión"}, headers=u["vecina"]).json()
    otro = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Votó bien"}, headers=u["vecina"]).json()
    r = api.post(f"/comentarios/{c['id']}/respuestas", json={"text": "Tenía licencia"}, headers=u["lejana"])
    assert r.status_code == 201 and r.json()["parent_id"] == c["id"] and r.json()["parliamentarian_id"] == pid
    # un solo nivel, y el filtro también aplica a las respuestas
    assert api.post(f"/comentarios/{r.json()['id']}/respuestas", json={"text": "Ok"}, headers=u["vecina"]).status_code == 422
    assert api.post(f"/comentarios/{c['id']}/respuestas", json={"text": "ver www.x.cl"}, headers=u["lejana"]).status_code == 422

    # «me sirve»: no el propio, una por persona
    assert api.put(f"/comentarios/{c['id']}/util", headers=u["vecina"]).status_code == 422
    assert api.put(f"/comentarios/{c['id']}/util", headers=u["lejana"]).status_code == 204
    assert api.put(f"/comentarios/{c['id']}/util", headers=u["lejana"]).status_code == 204
    api.put(f"/comentarios/{c['id']}/util", headers=u["admin"])

    lista = api.get(f"/parlamentarios/{pid}/comentarios", params={"orden": "utiles"}, headers=u["lejana"]).json()
    assert [x["id"] for x in lista] == [c["id"], otro["id"]]  # las respuestas no van sueltas
    assert lista[0]["utiles"] == 2 and lista[0]["me_sirve"] and not lista[1]["me_sirve"]
    assert [x["text"] for x in lista[0]["respuestas"]] == ["Tenía licencia"]
    recientes = api.get(f"/parlamentarios/{pid}/comentarios").json()
    assert [x["id"] for x in recientes] == [otro["id"], c["id"]]

    assert api.delete(f"/comentarios/{c['id']}/util", headers=u["lejana"]).status_code == 204
    assert api.get(f"/parlamentarios/{pid}/comentarios").json()[1]["utiles"] == 1


def test_sanciones_y_apelacion(api, escenario):
    pid, u = escenario
    db = SessionLocal()
    lejana = db.query(User).filter_by(email="lejana@confianza.cl").one().id
    db.close()
    assert api.post(f"/admin/usuarios/{lejana}/sanciones", json={"tipo": "aviso", "motivo": "Insultos"},
                    headers=u["vecina"]).status_code == 403
    r = api.post(f"/admin/usuarios/{lejana}/sanciones", json={"tipo": "suspension", "motivo": "Acoso reiterado", "dias": 7},
                 headers=u["admin"])
    assert r.status_code == 201 and r.json()["hasta"]
    # suspendida: no publica, pero lee y ve su sanción
    r = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Hola"}, headers=u["lejana"])
    assert r.status_code == 403 and "suspendida" in r.json()["detail"] and "Acoso reiterado" in r.json()["detail"]
    assert api.put(f"/parlamentarios/{pid}/calificacion", json={"score": 3}, headers=u["lejana"]).status_code == 403
    assert api.get(f"/parlamentarios/{pid}/comentarios", headers=u["lejana"]).status_code == 200
    assert api.get("/user/me", headers=u["lejana"]).json()["suspension_reason"] == "Acoso reiterado"
    mias = api.get("/user/me/sanciones", headers=u["lejana"]).json()
    assert [s["tipo"] for s in mias] == ["suspension"]

    # apela una vez; el admin la acepta y se levanta
    r = api.post(f"/user/me/sanciones/{mias[0]['id']}/apelar", json={"texto": "Fue un malentendido, pido disculpas"},
                 headers=u["lejana"])
    assert r.status_code == 200 and r.json()["apelacion_estado"] == "pendiente"
    assert api.post(f"/user/me/sanciones/{mias[0]['id']}/apelar", json={"texto": "Otra vez lo mismo, por favor"},
                    headers=u["lejana"]).status_code == 409
    assert [a["id"] for a in api.get("/admin/apelaciones", headers=u["admin"]).json()] == [mias[0]["id"]]
    api.patch(f"/admin/sanciones/{mias[0]['id']}", json={"aceptar": True}, headers=u["admin"])
    assert api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Vuelvo"}, headers=u["lejana"]).status_code == 201


def test_cuenta_oficial_y_motivo_oculto(api, escenario):
    pid, u = escenario
    r = api.post("/user/me/solicitud-oficial", json={"parliamentarian_id": pid, "mensaje": "Escribo desde @camara.cl"},
                 headers=u["lejana"])
    assert r.status_code == 201
    assert api.post("/user/me/solicitud-oficial", json={"parliamentarian_id": pid}, headers=u["lejana"]).status_code == 409
    sol = api.get("/admin/solicitudes-oficiales", headers=u["admin"]).json()
    assert [s["parlamentario"] for s in sol] == ["Diputada Confianza"]
    api.patch(f"/admin/solicitudes-oficiales/{sol[0]['id']}", json={"aprobar": True}, headers=u["admin"])
    c = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Gracias por escribir"}, headers=u["lejana"]).json()
    assert c["es_oficial"] and c["oficial_de"] == "Diputada Confianza"

    # ocultado por un admin con motivo: su autora lo ve con el motivo; los demás no lo ven
    v = api.post(f"/parlamentarios/{pid}/comentarios", json={"text": "Comentario dudoso"}, headers=u["vecina"]).json()
    api.patch(f"/admin/comentarios/{v['id']}", json={"hidden": True, "motivo": "acoso"}, headers=u["admin"])
    propios = {x["id"]: x for x in api.get(f"/parlamentarios/{pid}/comentarios", headers=u["vecina"]).json()}
    assert propios[v["id"]]["oculto"] and propios[v["id"]]["motivo_oculto"] == "acoso"
    assert v["id"] not in {x["id"] for x in api.get(f"/parlamentarios/{pid}/comentarios").json()}
