"""Causas judiciales: reglas de carga (fuente oficial, sentencia firme, revisión) y lectura pública."""
from datetime import date, timedelta

from app.database import SessionLocal
from app.models import Causa, Parliamentarian, User
from app.security import limiter

HOY = date.today().isoformat()
OFICIAL = {"url": "https://www.fiscaliadechile.cl/noticia-1", "emisor": "Fiscalía de Chile", "tipo": "oficial",
           "respalda": "Formalización"}
PRENSA = {"url": "https://www.ciperchile.cl/nota", "emisor": "CIPER", "tipo": "prensa"}


def causa(**extra):
    base = {"clave": "caso-prueba-2025", "ambito": "penal", "titulo": "Investigación por presunto fraude al fisco",
            "resumen": "La Fiscalía investiga presuntos pagos irregulares durante 2024.", "rol_del_diputado": "formalizado",
            "estado": "formalizado", "rol_causa": "RUC 2400000000-0", "fecha_inicio": "2025-01-10",
            "fecha_estado": "2025-03-12", "verificado_at": HOY, "publicado": True, "revisado_por": "Gabriel",
            "fuentes": [OFICIAL, PRENSA],
            "eventos": [{"fecha": "2025-03-12", "estado": "formalizado", "descripcion": "Audiencia de formalización",
                         "fuente": 0}]}
    return {**base, **extra}


def _admin(api):
    limiter.reset()
    r = api.post("/auth/register", json={"fiscal_id": "16543219-3", "names": "Admin", "last_names": "Causas",
                                         "email": "admin@causas.cl", "password": "clave-segura-1"})
    assert r.status_code == 201, r.text
    db = SessionLocal()
    db.query(User).filter_by(email="admin@causas.cl").update({"is_admin": True})
    db.commit(); db.close()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_causas(api):
    db = SessionLocal()
    p = db.query(Parliamentarian).filter_by(chamber="diputado", external_id=9999).first()
    if not p:
        p = Parliamentarian(chamber="diputado", external_id=9999, first_name="Prueba", last_name="Causas")
        db.add(p); db.commit()
    pid = p.id
    db.close()
    h = _admin(api)
    url = "/admin/diputados/9999/causas"

    assert api.get(f"/parlamentarios/{pid}/causas").json()["items"] == []
    assert api.get(f"/parlamentarios/{pid}").json()["causas"] is None

    # reglas de carga
    def rechaza(c):
        r = api.put(url, json={"causas": [c]}, headers=h)
        assert r.status_code == 422, r.text
    rechaza(causa(fuentes=[PRENSA]))                                            # publicar con un solo medio
    rechaza(causa(fuentes=[PRENSA, {**PRENSA, "url": "https://www.ciperchile.cl/otra"}]))  # dos notas del mismo medio
    rechaza(causa(revisado_por=None))                                           # publicar sin revisión
    rechaza(causa(estado="absuelto"))                                           # terminal sin sentencia_firme
    rechaza(causa(sentencia_firme=True))                                        # en curso con sentencia_firme
    rechaza(causa(estado="condenado", sentencia_firme=False, publicado=False, fuentes=[PRENSA]))  # condena sin oficial
    rechaza(causa(eventos=[{"fecha": HOY, "estado": "formalizado", "descripcion": "Algo pasó", "fuente": 5}]))
    rechaza(causa(fuentes=[{**OFICIAL, "url": "javascript:alert(1)"}]))
    rechaza(causa(estado="inventado"))
    assert api.put(url, json={"causas": [causa(), causa()]}, headers=h).status_code == 422  # claves repetidas
    assert api.put(url, json={"diputado_id": 1, "causas": []}, headers=h).status_code == 422
    assert api.put("/admin/diputados/123456/causas", json={"causas": []}, headers=h).status_code == 404

    # un borrador solo con prensa se puede guardar, pero no se muestra
    viejo = (date.today() - timedelta(days=200)).isoformat()
    datos = {"diputado_id": 9999, "causas": [
        causa(),
        causa(clave="desafuero-2023", estado="desafuero_rechazado", sentencia_firme=True, fecha_estado="2023-06-01",
              fecha_inicio="2023-01-01", verificado_at=viejo, eventos=[]),
        causa(clave="borrador", publicado=False, revisado_por=None, fuentes=[PRENSA]),
        causa(clave="solo-prensa", fecha_estado="2024-01-01", fecha_inicio="2024-01-01", eventos=[],
              fuentes=[PRENSA, {"url": "https://www.biobiochile.cl/nota", "emisor": "BioBioChile", "tipo": "prensa"}]),
    ]}
    r = api.put(url, json=datos, headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"parliamentarian_id": pid, "guardadas": 4, "publicadas": 3}

    leido = api.get(f"/parlamentarios/{pid}/causas").json()
    assert "presume inocente" in leido["aviso"]
    assert leido["conteo"] == {"en_curso": 2, "sin_condena": 1, "salida_alternativa": 0, "condena": 0}
    assert [c["clave"] for c in leido["items"]] == ["caso-prueba-2025", "solo-prensa", "desafuero-2023"]
    actual, prensa, cerrado = leido["items"]
    assert prensa["sin_confirmacion_oficial"] is True
    assert actual["grupo"] == "en_curso" and actual["estado_texto"] == "Formalizado"
    assert actual["fuentes"][0]["emisor"] == "Fiscalía de Chile" and not actual["sin_confirmacion_oficial"]
    assert actual["eventos"] == [{"fecha": "2025-03-12", "estado": "formalizado", "estado_texto": "Formalizado",
                                  "descripcion": "Audiencia de formalización", "fuente": 0}]
    assert not actual["verificacion_vencida"]
    assert cerrado["grupo"] == "sin_condena" and cerrado["sentencia_firme"] is True and cerrado["verificacion_vencida"]
    assert api.get(f"/parlamentarios/{pid}").json()["causas"]["en_curso"] == 2

    # volver a subir reemplaza todo
    assert api.put(url, json={"causas": []}, headers=h).status_code == 200
    db = SessionLocal()
    assert db.query(Causa).filter_by(parliamentarian_id=pid).count() == 0
    from app.routes.usuario import borrar_usuario
    borrar_usuario(db, db.query(User).filter_by(email="admin@causas.cl").one().id)
    db.query(Parliamentarian).filter_by(id=pid).delete()  # no alterar los conteos de otras pruebas
    db.commit(); db.close()
    assert api.get("/parlamentarios/999999/causas").status_code == 404
