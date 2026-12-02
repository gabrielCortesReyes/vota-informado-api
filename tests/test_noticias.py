"""Noticias de prensa oficial (Centro de Prensa de la Cámara, WordPress): detección de diputados nombrados,
resumen oficial o con IA, bloqueo de Cloudflare y endpoint de la ficha."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest

from app import noticias
from app.database import SessionLocal
from app.models import Noticia, NoticiaBusqueda, Parliamentarian


def _fecha(dias_atras: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=dias_atras)).strftime("%Y-%m-%dT%H:%M:%S")


NOTAS = [
    {"id": 501, "date_gmt": _fecha(1), "link": "https://www.camara.cl/cms/2026/12/01/ley-del-mono/",
     "title": {"rendered": "Despachan ampliaci&oacute;n de &#8220;Ley del mono&#8221;"},
     "excerpt": {"rendered": "<p>La propuesta amplía el régimen de regularización de viviendas.</p>\n"},
     "content": {"rendered": "<p>La Sala despachó el proyecto.</p><p>La diputada Camila Rojo explicó que beneficia a "
                             "miles de familias.</p><p>El diputado Ibarra votó en contra.</p>"}},
    {"id": 502, "date_gmt": _fecha(2), "link": "https://www.camara.cl/cms/2026/11/30/sesion/",
     "title": {"rendered": "Sesión especial"}, "excerpt": {"rendered": "<p>Sin diputados nombrados.</p>"},
     "content": {"rendered": "<p>La Comisión de Hacienda revisó el presupuesto.</p>"}},
    {"id": 503, "date_gmt": _fecha(3), "link": "https://www.camara.cl/cms/2026/11/29/homonimo/",
     "title": {"rendered": "Visita del alcalde"}, "excerpt": {"rendered": "<p>Visita.</p>"},
     "content": {"rendered": "<p>El alcalde Tomás Ibarra, homónimo del diputado, visitó el Congreso.</p>"}},
]


def _camara(peticiones, bloquear=False):
    def responder(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        if bloquear:
            return httpx.Response(403, headers={"content-type": "text/html", "cf-mitigated": "challenge"},
                                  text="<html>Just a moment...</html>")
        assert request.url.path == "/cms/wp-json/wp/v2/posts"
        return httpx.Response(200, json=NOTAS, headers={"X-WP-TotalPages": "1"})
    return lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(responder), **kw)


DIPUTADOS = {95001: ("CAMILA ANDREA", "ROJO"), 95002: ("TOMÁS", "IBARRA"), 95003: ("ELENA", "SOTO")}


@pytest.fixture(autouse=True, scope="module")
def _borrar_diputados_al_final():
    """Las pruebas que vienen después cuentan diputados: se borran los de este archivo."""
    yield
    _limpiar_noticias()
    db = SessionLocal()
    try:
        db.query(Parliamentarian).filter(Parliamentarian.external_id.in_(list(DIPUTADOS))).delete()
        db.commit()
    finally:
        db.close()


def _id(external_id: int) -> int:
    """Diputados propios de esta prueba (nombres que no usan las demás)."""
    db = SessionLocal()
    try:
        p = db.query(Parliamentarian).filter_by(chamber="diputado", external_id=external_id).first()
        if not p:
            nombre, apellido = DIPUTADOS[external_id]
            p = Parliamentarian(chamber="diputado", external_id=external_id, first_name=nombre, last_name=apellido,
                                current=True)
            db.add(p)
            db.commit()
        return p.id
    finally:
        db.close()


def _correr(**kw) -> dict:
    db = SessionLocal()
    try:
        return asyncio.run(noticias.sincronizar_noticias(db, **kw))
    finally:
        db.close()


def _limpiar():
    for e in DIPUTADOS:
        _id(e)
    _limpiar_noticias()


def _limpiar_noticias():
    db = SessionLocal()
    try:
        for n in db.query(Noticia).all():
            db.delete(n)
        db.commit()
    finally:
        db.close()


def test_menciones_y_resumen_oficial(api, monkeypatch):
    _limpiar()
    peticiones = []
    monkeypatch.setattr(noticias, "_cliente", _camara(peticiones))
    r = _correr(usar_ia=False)
    assert r["bloqueado"] is None and r["revisadas"] == 3
    # 501 nombra a Camila Rojo y a Ibarra; 502 a nadie; 503 a «Tomás Ibarra» (sin IA no se distingue el homónimo)
    assert (r["nuevas"], r["sin_diputados"], r["resumen_ia"]) == (2, 1, 0)
    assert peticiones[0].headers["user-agent"].startswith("VotaInformado")

    rojo = api.get(f"/parlamentarios/{_id(95001)}/noticias").json()
    assert rojo["total"] == 1
    nota = rojo["items"][0]
    assert nota["titulo"] == "Despachan ampliación de “Ley del mono”"
    assert nota["resumen"] == "La propuesta amplía el régimen de regularización de viviendas."
    assert nota["resumen_ia"] is False and nota["emisor"] == "Cámara de Diputadas y Diputados" and nota["oficial"]
    assert nota["rol"] == "La diputada Camila Rojo explicó que beneficia a miles de familias."

    ibarra = api.get(f"/parlamentarios/{_id(95002)}/noticias").json()
    assert [n["titulo"] for n in ibarra["items"]] == ["Despachan ampliación de “Ley del mono”", "Visita del alcalde"]
    assert ibarra["items"][0]["rol"] == "El diputado Ibarra votó en contra."
    assert api.get(f"/parlamentarios/{_id(95003)}/noticias").json()["total"] == 0

    # la segunda corrida no duplica
    assert _correr(usar_ia=False)["nuevas"] == 0


def test_resumen_con_ia(api, monkeypatch):
    _limpiar()
    monkeypatch.setattr(noticias, "_cliente", _camara([]))
    pedidos = []

    async def create(**kw):
        pedidos.append(kw)
        ids = [int(x.split(":")[0]) for x in kw["messages"][0]["content"].split("- id ")[1:]]
        es_homonimo = "alcalde" in kw["messages"][0]["content"]
        datos = {"resumen": "Resumen simple.",
                 "diputados": [{"id": i, "es_la_persona": not es_homonimo, "que_hizo": f"Hizo algo ({i})."} for i in ids]}
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(datos))])

    monkeypatch.setattr(noticias, "_anthropic", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    r = _correr(usar_ia=True, prensa=0)
    # el homónimo (nota 503) se descarta
    assert (r["nuevas"], r["resumen_ia"], r["sin_diputados"]) == (1, 1, 2)
    assert pedidos[0]["output_config"]["format"]["type"] == "json_schema"
    rojo = api.get(f"/parlamentarios/{_id(95001)}/noticias").json()["items"][0]
    assert rojo["resumen"] == "Resumen simple." and rojo["resumen_ia"] is True
    assert rojo["rol"] == f"Hizo algo ({_id(95001)})."
    assert api.get(f"/parlamentarios/{_id(95002)}/noticias").json()["total"] == 1


class _Bloque(SimpleNamespace):
    def model_dump(self):
        return dict(vars(self))


def test_prensa_general_con_busqueda_web(api, monkeypatch):
    """Claude busca prensa de un diputado: solo se aceptan enlaces que vinieron de la búsqueda; se rotula no oficial."""
    _limpiar()
    db = SessionLocal()
    db.query(NoticiaBusqueda).delete()
    db.commit()
    db.close()
    pedidos = []
    url = "https://www.biobiochile.cl/noticias/2026/11/28/diputada-rojo.shtml"

    async def create(**kw):
        pedidos.append(kw)
        resultados = _Bloque(type="web_search_tool_result", content=[
            {"type": "web_search_result", "url": url, "title": "Diputada Rojo presenta proyecto"}])
        respuesta = {"noticias": [
            {"url": url, "titulo": "Diputada Rojo presenta proyecto", "medio": "BioBioChile",
             "fecha": _fecha(3)[:10], "resumen": "Presentó un proyecto de vivienda.", "que_hizo": "Presentó el proyecto."},
            {"url": "https://inventado.cl/nota", "titulo": "Enlace que no vino de la búsqueda", "medio": "X",
             "fecha": _fecha(3)[:10], "resumen": "-", "que_hizo": "-"}]}
        texto = _Bloque(type="text", text="Encontré esto:\n" + json.dumps(respuesta))
        return SimpleNamespace(stop_reason="end_turn", content=[resultados, texto])

    monkeypatch.setattr(noticias, "_anthropic", SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    _id(95001)
    db = SessionLocal()
    try:
        # solo Camila Rojo «nunca buscada»: los demás quedan marcados como buscados recién
        for e in (95002, 95003):
            db.add(NoticiaBusqueda(parliamentarian_id=_id(e), buscado_at=datetime.now()))
        for p in db.query(Parliamentarian).filter(Parliamentarian.chamber == "diputado",
                                                  ~Parliamentarian.external_id.in_(list(DIPUTADOS))):
            db.add(NoticiaBusqueda(parliamentarian_id=p.id, buscado_at=datetime.now()))
        db.commit()
        r = asyncio.run(noticias.sincronizar_prensa(db, limite=1))
    finally:
        db.close()
    assert r == {"diputados": 1, "fallidas": 0, "nuevas": 1, "menciones": 1}
    assert "Camila Andrea Rojo" in pedidos[0]["messages"][0]["content"]
    assert pedidos[0]["tools"][0]["type"] == "web_search_20260209"
    rojo = api.get(f"/parlamentarios/{_id(95001)}/noticias").json()
    assert "no son fuente oficial" in rojo["aviso_prensa"]
    nota = rojo["items"][0]
    assert (nota["url"], nota["emisor"], nota["oficial"], nota["resumen_ia"]) == (url, "BioBioChile", False, True)
    assert nota["rol"] == "Presentó el proyecto." and rojo["total"] == 1

    # la siguiente corrida busca a otro (el que lleva más tiempo) y no duplica la nota
    db = SessionLocal()
    try:
        assert asyncio.run(noticias.sincronizar_prensa(db, limite=1))["nuevas"] == 0
        db.query(NoticiaBusqueda).delete()
        db.commit()
    finally:
        db.close()
    assert "Camila" not in pedidos[1]["messages"][0]["content"]


def test_bloqueo_cloudflare(api, monkeypatch):
    """Si Cloudflare bloquea, se detiene en la primera petición, no reintenta ni lo esquiva."""
    _limpiar()
    peticiones = []
    monkeypatch.setattr(noticias, "_cliente", _camara(peticiones, bloquear=True))
    r = _correr(usar_ia=False)
    assert "403" in r["bloqueado"] and len(peticiones) == 1 and r["nuevas"] == 0


def test_noticias_parlamentario_inexistente(api):
    assert api.get("/parlamentarios/999999/noticias").status_code == 404
