"""Opinión ciudadana sobre las leyes: postura, comentarios en proyectos y votaciones, y «tú vs. tu diputado»."""
import httpx
import pytest

from app.camara import client as camara
from app.database import SessionLocal
from app.models import Parliamentarian, Postura, User
from app.routes import opinion
from app.security import limiter
from conftest import NS, camara_falsa

BOLETIN = "15000-07"


def _rut(n: int) -> str:
    s, m = 0, 2
    for d in reversed(str(n)):
        s += int(d) * m
        m = 2 if m == 7 else m + 1
    dv = 11 - s % 11
    return f"{n}-{'0' if dv == 11 else 'K' if dv == 10 else dv}"


def _registrar(api, n: int, nombre: str, comuna: int | None = 13120):
    limiter.reset()
    r = api.post("/auth/register", json={"fiscal_id": _rut(n), "names": nombre, "last_names": "Opina",
                                         "email": f"{nombre.lower()}@opinion.cl", "password": "clave-segura-1",
                                         **({"commune_id": comuna} if comuna else {})})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _vpl(id_, tipo, fecha):
    return (f"<VotacionProyectoLey><Id>{id_}</Id><Descripcion>Boletín N°{BOLETIN}</Descripcion><Fecha>{fecha}</Fecha>"
            f"<TipoVotacionProyectoLey Valor=\"1\">{tipo}</TipoVotacionProyectoLey><Articulo>Artículo 1</Articulo>"
            f"</VotacionProyectoLey>")


# Votación en general (77001, la de referencia) y una particular más nueva (77002), que no se usa
PROYECTO = (f"<ProyectoLey {NS}><Id>1</Id><NumeroBoletin>{BOLETIN}</NumeroBoletin><Votaciones>"
            f"{_vpl(77001, 'General', '2026-10-01T10:00:00')}{_vpl(77002, 'Particular', '2026-10-08T10:00:00')}"
            f"</Votaciones></ProyectoLey>")
DETALLE = (f"<Votacion {NS}><Id>77001</Id><Descripcion>Boletín N° {BOLETIN}</Descripcion><Votos>"
           f"<Voto><Diputado><Id>990201</Id></Diputado><OpcionVoto Valor=\"1\">Afirmativo</OpcionVoto></Voto>"
           f"<Voto><Diputado><Id>990202</Id></Diputado><OpcionVoto Valor=\"0\">En Contra</OpcionVoto></Voto>"
           f"</Votos></Votacion>")


ANNO = (f"<VotacionesColeccion {NS}><Votacion><Id>77001</Id><Descripcion>Boletín N° {BOLETIN}</Descripcion>"
        f"<Fecha>2026-10-01T10:00:00</Fecha><TotalSi>90</TotalSi><TotalNo>10</TotalNo>"
        f"<Resultado Valor=\"1\">Aprobado</Resultado></Votacion></VotacionesColeccion>")


def _red(request: httpx.Request) -> httpx.Response:
    op = request.url.path.rsplit("/", 1)[-1]
    if op == "retornarVotacionesXAnno":
        return httpx.Response(200, content=ANNO.encode())
    if op == "retornarVotacionesXProyectoLey" and request.url.params.get("prmNumeroBoletin") == BOLETIN:
        return httpx.Response(200, content=PROYECTO.encode())
    if op == "retornarVotacionDetalle" and request.url.params.get("prmVotacionId") == "77001":
        return httpx.Response(200, content=DETALLE.encode())
    return camara_falsa(request)


@pytest.fixture()
def escenario(api):
    anterior = camara._client
    camara._client = httpx.AsyncClient(transport=httpx.MockTransport(_red))
    camara.limpiar_cache()
    db = SessionLocal()
    for ext, nombre in ((990201, "Coincide"), (990202, "Difiere")):
        db.add(Parliamentarian(chamber="diputado", external_id=ext, first_name=nombre, last_name="Distrito",
                               district="10", current=True))
    db.commit()
    db.close()
    u = {"vecina": _registrar(api, 32_000_001, "Vecina"), "sin_comuna": _registrar(api, 32_000_002, "Nomade", None)}
    yield u
    db = SessionLocal()
    from app.routes.usuario import borrar_usuario
    for uid in [x.id for x in db.query(User).filter(User.email.like("%@opinion.cl"))]:
        borrar_usuario(db, uid)
    db.query(Postura).delete()
    db.query(Parliamentarian).filter(Parliamentarian.external_id.in_([990201, 990202])).delete()
    db.commit()
    db.close()
    camara._client = anterior
    camara.limpiar_cache()


def test_postura_y_resultados(api, escenario, monkeypatch):
    h = escenario["vecina"]
    assert api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "a_favor"}).status_code in (401, 403)
    assert api.put("/proyectos/abc/postura", json={"valor": "a_favor"}, headers=h).status_code == 422
    assert api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "quizas"}, headers=h).status_code == 422
    assert api.get(f"/proyectos/{BOLETIN}/postura", headers=h).json()["valor"] is None
    r = api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "en_contra"}, headers=h)
    assert r.status_code == 200 and r.json()["valor"] == "en_contra"
    api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "a_favor"}, headers=h)  # la reemplaza
    assert api.get(f"/proyectos/{BOLETIN}/postura", headers=h).json()["valor"] == "a_favor"
    api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "en_contra"}, headers=escenario["sin_comuna"])

    # bajo el mínimo: solo el total
    r = api.get(f"/proyectos/{BOLETIN}/postura/resultados").json()
    assert r["total"] == 2 and not r["suficientes"] and r["a_favor"] is None and r["porcentaje_a_favor"] is None
    monkeypatch.setattr(opinion, "MINIMO_RESULTADOS", 1)
    r = api.get(f"/proyectos/{BOLETIN}/postura/resultados").json()
    assert (r["a_favor"], r["en_contra"], r["no_se"], r["porcentaje_a_favor"]) == (1, 1, 0, 50.0)
    # solo el distrito 10 (Ñuñoa): la vecina
    r = api.get(f"/proyectos/{BOLETIN}/postura/resultados", params={"distrito": 10}).json()
    assert r["total"] == 1 and r["a_favor"] == 1 and r["distrito"] == 10

    assert api.delete(f"/proyectos/{BOLETIN}/postura", headers=h).status_code == 204
    assert api.get(f"/proyectos/{BOLETIN}/postura", headers=h).json()["valor"] is None


def test_comentarios_en_proyectos_y_votaciones(api, escenario):
    h = escenario["vecina"]
    c = api.post(f"/proyectos/{BOLETIN}/comentarios", json={"text": "Buen proyecto"}, headers=h)
    assert c.status_code == 201 and c.json()["boletin"] == BOLETIN and c.json()["parliamentarian_id"] is None
    assert api.post(f"/proyectos/{BOLETIN}/comentarios", json={"text": "ver www.x.cl"}, headers=h).status_code == 422
    assert [x["text"] for x in api.get(f"/proyectos/{BOLETIN}/comentarios").json()] == ["Buen proyecto"]

    v = api.post("/votaciones/77001/comentarios", json={"text": "Votaron bien"}, headers=h)
    assert v.status_code == 201 and v.json()["votacion_id"] == 77001
    assert [x["text"] for x in api.get("/votaciones/77001/comentarios").json()] == ["Votaron bien"]
    # los comentarios de proyectos no aparecen en otros temas, y se pueden reportar como cualquiera
    assert api.get("/votaciones/77002/comentarios").json() == []
    r = api.post(f"/comentarios/{v.json()['id']}/reportar", json={"motivo": "spam"}, headers=escenario["sin_comuna"])
    assert r.status_code == 201


def test_coincidencia(api, escenario):
    h = escenario["vecina"]
    assert api.get("/user/me/coincidencia", headers=escenario["sin_comuna"]).status_code == 422
    api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "a_favor"}, headers=h)
    api.put("/proyectos/16000-01/postura", json={"valor": "no_se"}, headers=h)  # no_se no se compara
    r = api.get("/user/me/coincidencia", headers=h).json()
    assert r["distrito"] == 10 and r["posturas"] == 1
    por = {d["diputado"]["external_id"]: d for d in r["diputados"]}
    assert por[990201]["porcentaje"] == 100.0 and por[990201]["proyectos"][0]["votacion_id"] == 77001
    assert por[990202]["porcentaje"] == 0.0 and por[990202]["proyectos"][0]["voto"] == "en_contra"
    # los que coinciden más van primero
    ids = [d["diputado"]["external_id"] for d in r["diputados"]]
    assert ids.index(990201) < ids.index(990202)


def test_seguir_proyectos(api, escenario):
    from datetime import datetime
    from app.models import Seguimiento
    h = escenario["vecina"]
    assert api.get(f"/proyectos/{BOLETIN}/seguir", headers=h).json()["siguiendo"] is False
    assert api.put(f"/proyectos/{BOLETIN}/seguir", headers=h).json()["siguiendo"] is True
    assert api.put(f"/proyectos/{BOLETIN}/seguir", headers=h).status_code == 200  # dos veces no duplica
    # recién seguido: sin novedades
    r = api.get("/user/me/seguidos", headers=h).json()
    assert r["con_novedades"] == 0 and [p["boletin"] for p in r["proyectos"]] == [BOLETIN]
    # si lo revisó antes de la votación, la votación es nueva
    db = SessionLocal()
    db.query(Seguimiento).update({"visto_at": datetime(2026, 1, 1)})
    db.commit()
    db.close()
    r = api.get("/user/me/seguidos", headers=h).json()
    assert r["con_novedades"] == 1
    p = r["proyectos"][0]
    assert p["votaciones_nuevas"] == 1 and p["ultima_votacion"]["id"] == 77001
    assert p["ultima_votacion"]["resultado"] == "Aprobado" and p["ultima_votacion"]["si"] == 90
    assert api.post("/user/me/seguidos/visto", headers=h).status_code == 204
    assert api.get("/user/me/seguidos", headers=h).json()["con_novedades"] == 0
    assert api.delete(f"/proyectos/{BOLETIN}/seguir", headers=h).status_code == 204
    assert api.get("/user/me/seguidos", headers=h).json()["proyectos"] == []


def test_representacion_del_distrito(api, escenario, monkeypatch):
    h = escenario["vecina"]
    r = api.get("/distritos/10/representacion").json()
    assert r["proyectos"] == [] and r["minimo"] == opinion.MINIMO_RESULTADOS
    api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "a_favor"}, headers=h)
    # bajo el mínimo: aparece «en camino», sin porcentajes
    r = api.get("/distritos/10/representacion").json()
    assert r["proyectos"] == [] and r["en_camino"][0] == {"boletin": BOLETIN, "titulo": r["en_camino"][0]["titulo"], "respuestas": 1}
    monkeypatch.setattr(opinion, "MINIMO_RESULTADOS", 1)
    r = api.get("/distritos/10/representacion").json()
    p = r["proyectos"][0]
    assert p["boletin"] == BOLETIN and p["distrito"]["mayoria"] == "a_favor" and p["distrito"]["porcentaje_a_favor"] == 100.0
    assert p["votacion_id"] == 77001 and p["diputados"]["a_favor"] == 1 and p["diputados"]["en_contra"] == 1
    assert p["votaron_como_el_distrito"] is None  # empate entre los diputados
    por = {d["diputado"]["external_id"]: d for d in r["diputados"]}
    assert (por[990201]["coinciden"], por[990201]["comparados"], por[990201]["porcentaje"]) == (1, 1, 100.0)
    assert por[990202]["porcentaje"] == 0.0
    # otro distrito no ve las respuestas de este
    assert api.get("/distritos/11/representacion").json()["proyectos"] == []
    assert api.get("/distritos/99/representacion").status_code == 422


def test_preguntas_rapidas(api, escenario):
    h = escenario["vecina"]
    r = api.get("/preguntas").json()
    assert r[0]["boletin"] == BOLETIN and r[0]["fecha"] == "2026-10-01" and r[0]["resultado"] == "Aprobado"
    assert [x["boletin"] for x in api.get("/preguntas", headers=h).json()] == [BOLETIN]
    api.put(f"/proyectos/{BOLETIN}/postura", json={"valor": "no_se"}, headers=h)
    assert api.get("/preguntas", headers=h).json() == []


def test_bloques(api):
    r = api.get("/bloques").json()
    assert r["partidos"]["PREP"] == "oficialismo" and r["fuentes"]
    from app.schemas import PartyOut
    assert PartyOut(id=1, name="Partido Socialista", alias="PS").bloque == "oposicion"
    assert PartyOut(id=2, name="Independientes", alias="IND").bloque is None
