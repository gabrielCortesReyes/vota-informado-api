"""Páginas HTML para compartir enlaces (vista previa en WhatsApp/redes y botones de las tiendas)."""
from app.database import SessionLocal
from app.models import Parliamentarian


def test_compartir_votacion(api):
    r = api.get("/v/40000")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    assert '<meta property="og:url" content="https://vota.softmind.cl/v/40000">' in r.text
    assert "Aprobado" in r.text and "A favor 1 · En contra 1" in r.text
    assert "apps.apple.com" in r.text and "play.google.com" in r.text and "location.replace" in r.text
    assert "s-maxage" in r.headers["cache-control"]


def test_compartir_parlamentario(api):
    db = SessionLocal()
    try:
        p = Parliamentarian(chamber="diputado", external_id=987654, first_name="Carla",
                            last_name="Díaz", gender="Femenino", district="7", current=True)
        db.add(p); db.commit()
        r = api.get(f"/d/{p.id}")
        assert r.status_code == 200 and "<title>Carla Díaz · Vota Informado</title>" in r.text
        assert "Diputada · Distrito 7" in r.text
        assert api.get("/d/999999").status_code == 404
    finally:
        db.delete(p); db.commit(); db.close()  # no dejarlo en el padrón que usan otras pruebas


def test_compartir_ranking(api):
    r = api.get("/r/asistencia")
    assert r.status_code == 200 and "Ranking de asistencia" in r.text
    assert api.get("/r/otro").status_code == 404


def test_compartir_no_aparece_en_openapi(api):
    rutas = api.get("/openapi.json").json()["paths"]
    assert not any(p.startswith(("/v/", "/d/", "/r/")) for p in rutas)
