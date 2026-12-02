"""Noticias de prensa oficial (Centro de Prensa de la Cámara, WordPress): detección de diputados nombrados,
resumen oficial o con IA, bloqueo de Cloudflare y endpoint de la ficha."""
import asyncio
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import httpx
import pytest

from app import noticias
from app.database import SessionLocal
from app.models import Noticia, Parliamentarian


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


DIPUTADOS = {95001: ("CAMILA ANDREA", "ROJO"), 95002: ("TOMÁS", "IBARRA"), 95003: ("ELENA", "SOTO"),
             95004: ("JOSÉ ANTONIO", "KAST", "ADRIASOLA")}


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
            nombre, apellido, *segundo = DIPUTADOS[external_id]
            p = Parliamentarian(chamber="diputado", external_id=external_id, first_name=nombre, last_name=apellido,
                                second_last_name=segundo[0] if segundo else None, current=True)
            db.add(p)
            db.commit()
        return p.id
    finally:
        db.close()


def _correr(**kw) -> dict:
    """Solo la Cámara (sin_prensa)."""
    db = SessionLocal()
    try:
        return asyncio.run(noticias.sincronizar_camara(db, **kw))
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
    r = _correr()
    assert r["bloqueado"] is None and r["revisadas"] == 3
    # 501 nombra a Camila Rojo y a Ibarra; 502 a nadie; 503 a «Tomás Ibarra» (sin IA no se distingue el homónimo)
    assert (r["nuevas"], r["sin_diputados"]) == (2, 1)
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
    assert _correr()["nuevas"] == 0


def _rss_fecha(dias_atras: float) -> str:
    return format_datetime(datetime.now(timezone.utc) - timedelta(days=dias_atras))


RSS = f"""<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"
  xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><title>Medio</title>
  <item><title>Diputada Rojo presenta proyecto de transporte rural</title>
    <link>https://medio.cl/2026/11/30/rojo-transporte/</link><pubDate>{_rss_fecha(2)}</pubDate>
    <description><![CDATA[<p>La diputada Camila Rojo presentó un proyecto para mejorar los recorridos rurales. {"Detalle " * 80}</p>]]></description>
    <content:encoded><![CDATA[<p>El texto completo.</p>]]></content:encoded></item>
  <item><title>Nota antigua del diputado Ibarra</title><link>https://medio.cl/vieja/</link>
    <pubDate>{_rss_fecha(30)}</pubDate><description>El diputado Ibarra habló.</description></item>
  <item><title>Sin diputados</title><link>https://medio.cl/otra/</link><pubDate>{_rss_fecha(1)}</pubDate>
    <description>Nada que ver.</description></item>
</channel></rss>"""


def test_prensa_rss(api, monkeypatch):
    """RSS de medios: guarda solo notas recientes que nombran a diputados; un medio caído no detiene a los demás."""
    _limpiar()
    peticiones = []

    def responder(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        if request.url.host == "caido.cl":
            return httpx.Response(403, text="Forbidden")
        return httpx.Response(200, text=RSS, headers={"content-type": "application/rss+xml"})

    monkeypatch.setattr(noticias, "_cliente", lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(responder), **kw))
    monkeypatch.setattr(noticias, "NOTICIAS_PAUSA_SEGUNDOS", 0)
    feeds = {"Medio Caído": "https://caido.cl/feed/", "Medio de Prueba": "https://medio.cl/feed/"}
    db = SessionLocal()
    try:
        r = asyncio.run(noticias.sincronizar_prensa(db, feeds=feeds))
        assert asyncio.run(noticias.sincronizar_prensa(db, feeds=feeds))["nuevas"] == 0  # no duplica
    finally:
        db.close()
    assert (r["medios"], r["items"], r["nuevas"], r["menciones"]) == (1, 2, 1, 1)
    assert "Medio Caído" in r["errores"][0]
    assert peticiones[0].headers["user-agent"].startswith("VotaInformado")

    rojo = api.get(f"/parlamentarios/{_id(95001)}/noticias").json()
    nota = rojo["items"][0]
    assert (nota["emisor"], nota["oficial"], nota["resumen_ia"]) == ("Medio de Prueba", False, False)
    assert nota["url"] == "https://medio.cl/2026/11/30/rojo-transporte/"
    assert nota["resumen"].startswith("La diputada Camila Rojo presentó")
    assert nota["rol"] is None  # la cita repetiría el resumen
    assert len(nota["resumen"]) <= 300 and nota["resumen"].endswith("…")
    assert "no son fuente oficial" in rojo["aviso_prensa"]
    assert api.get(f"/parlamentarios/{_id(95002)}/noticias").json()["total"] == 0  # la nota de Ibarra es antigua


def test_bloqueo_cloudflare(api, monkeypatch):
    """Si Cloudflare bloquea, se detiene en la primera petición, no reintenta ni lo esquiva."""
    _limpiar()
    peticiones = []
    monkeypatch.setattr(noticias, "_cliente", _camara(peticiones, bloquear=True))
    r = _correr()
    assert "403" in r["bloqueado"] and len(peticiones) == 1 and r["nuevas"] == 0


def test_noticias_parlamentario_inexistente(api):
    assert api.get("/parlamentarios/999999/noticias").status_code == 404


def test_homonimo_y_pie_wordpress(api):
    """El diputado Kast no se confunde con el Presidente; el pie «The post … appeared first on …» se descarta."""
    _limpiar()
    db = SessionLocal()
    try:
        cands = noticias.candidatos(db)
        kast = _id(95004)

        def nombra_a_kast(texto):
            return kast in [p.id for p in noticias.mencionados(texto, cands)]

        assert not nombra_a_kast("El presidente José Antonio Kast firmó el decreto.")
        assert not nombra_a_kast("José Antonio Kast viaja a España.")
        assert nombra_a_kast("El diputado José Antonio Kast Adriasola presentó un proyecto.")
        assert nombra_a_kast("Lo pidió el diputado Kast.")
        assert nombra_a_kast("Kast Adriasola votó a favor.")
    finally:
        db.close()

    rss = """<rss version="2.0"><channel><item><title>Mulet denuncia</title><link>https://m.cl/a/</link>
      <description><![CDATA[<p>El diputado Ibarra votó.</p><p>The post Mulet denuncia appeared first on Medio.</p>]]>
      </description></item></channel></rss>"""
    assert noticias.leer_feed(rss)[0]["bajada"] == "El diputado Ibarra votó."


def test_titulo_con_enlace_html():
    """Interferencia publica el título como <a href=…>: se guarda el texto y el enlace real."""
    rss = """<rss version="2.0"><channel>
      <item><title>&lt;a href="/articulos/los-78"&gt;Estos son los 78 diputados&lt;/a&gt;</title>
        <link>https://interferencia.cl/&lt;a href="/articulos/los-78"&gt;Estos son los 78 diputados&lt;/a&gt;</link></item>
      <item><title>&lt;a href="/articulos/otra"&gt;Otra&lt;/a&gt;</title><link>&lt;a href="/articulos/otra"&gt;Otra&lt;/a&gt;</link></item>
      <item><title>Normal</title><link>https://medio.cl/a%C3%B1o/</link></item>
    </channel></rss>"""
    items = noticias.leer_feed(rss, base="https://interferencia.cl/rss.xml")
    assert [(i["titulo"], i["url"]) for i in items] == [
        ("Estos son los 78 diputados", "https://interferencia.cl/articulos/los-78"),
        ("Otra", "https://interferencia.cl/articulos/otra"),
        ("Normal", "https://medio.cl/a%C3%B1o/")]


def test_rol_que_repite_el_resumen():
    from app.routes.noticias import _rol
    assert _rol("La alcaldesa reprochó al diputado Mulet y remarcó que las críticas fueron netamente políticas.",
                "La alcaldesa reprochó al diputado Mulet y remarcó que las críticas fueron neta…") is None
    assert _rol("El diputado Mulet denunció amenazas.", "Otra bajada.") == "El diputado Mulet denunció amenazas."
