"""(Corre después de test_transparencia_gastos.) Scraper de las fichas de gastos operacionales de camara.cl:
parser, postback de ASP.NET para elegir el mes, bloqueo de Cloudflare y carga de fichas guardadas."""
import asyncio
from urllib.parse import parse_qs

import httpx
import pytest

from app import gastos_camara
from app.database import SessionLocal
from app.models import GastoParlamentario

PREFIJO = "ctl00$ctl00$ctl00$ContentPlaceHolder1$ContentPlaceHolder1$"
MES, ANNO, DIP = PREFIJO + "DetallePlaceHolder$ddlMes", PREFIJO + "DetallePlaceHolder$ddlAno", PREFIJO + "ddlDiputados"
MESES = ["marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre"]
MONTOS = {  # (diputado, mes) → categorías publicadas; el resto de los meses "no han sido publicados"
    (1009, 7): {"TRASPASO DESDE GASTOS OPERACIONALES A ASIGNACIÓN PERSONAL DE APOYO": "1.080.383", "TELEFONÍA": "43.285",
                "TRASLACIÓN": "3.334.340", "DIFUSIÓN": "0", "SERVICIOS MENORES": "658.819"},
    (1009, 6): {"TRASLACIÓN": "100.000", "DIFUSIÓN": "0"},
    (1010, 7): {"TRASLACIÓN": "200.000"},
}


def ficha_html(dip: int, mes: int = 11, anno: int = 2026) -> str:
    """Imita la ficha real (estructura de noviembre de 2026)."""
    opciones = "".join(f'<option {"selected=\"selected\" " if i + 3 == mes else ""}value="{i + 3}">{m}</option>'
                       for i, m in enumerate(MESES))
    diputados = "".join(f'<option {"selected=\"selected\" " if i == dip else ""}value="{i}">{n}</option>'
                        for i, n in ((1009, "Pérez, Ana"), (1010, "Muñoz, Luis")))
    montos = MONTOS.get((dip, mes))
    if montos:
        filas = "".join(f'<tr> <td> {c} &nbsp; </td> <td style="text-align: right;"> {m} &nbsp; </td> <td> </td> </tr>'
                        for c, m in montos.items())
        detalle = (f'<div style="margin-left: 10px"> <table class="tabla"> <thead> <tr id="mytr"> <th>Gastos</th>'
                   f'<th>Monto</th> <th>&nbsp; </th> </tr> </thead> <tbody> {filas} </tbody> </table></div>')
    else:
        detalle = ('<div id="ContentPlaceHolder1_ContentPlaceHolder1_DetallePlaceHolder_nodata"> '
                   '<p>Los datos de transparencia para el mes seleccionado no han sido publicados</p> </div>')
    return f"""<html><body><form method="post" action="./gastosoperacionales.aspx?prmId={dip}" id="form1">
      <input type="hidden" name="__EVENTTARGET" id="__EVENTTARGET" value="" />
      <input type="hidden" name="__VIEWSTATE" id="__VIEWSTATE" value="vs-{dip}-{mes}" />
      <input type="hidden" name="__EVENTVALIDATION" id="__EVENTVALIDATION" value="ev-{dip}-{mes}" />
      <select name="{DIP}" id="ContentPlaceHolder1_ContentPlaceHolder1_ddlDiputados">{diputados}</select>
      <div id="ajax-container"><h4>Gastos Operacionales</h4>
        <select name="{MES}" onchange="javascript:setTimeout('__doPostBack(\\'{MES}\\',\\'\\')', 0)">{opciones}</select>
        <select name="{ANNO}"><option selected="selected" value="{anno}">{anno}</option></select>
        <div class="table-responsive">{detalle}</div></div></form></body></html>"""


CLOUDFLARE = ('<html><head><title>Attention Required! | Cloudflare</title></head><body>'
              '<div id="cf-error-details">Sorry, you have been blocked</div></body></html>')


def test_parsear():
    f = gastos_camara.parsear(ficha_html(1009, mes=7))
    assert (f.diputado_id, f.diputado, f.anno, f.mes, f.publicada) == (1009, "Pérez, Ana", 2026, 7, True)
    assert f.categorias["TRASLACIÓN"] == 3_334_340 and f.categorias["DIFUSIÓN"] == 0 and len(f.categorias) == 5
    assert f.total == 1_080_383 + 43_285 + 3_334_340 + 658_819
    assert f.meses == list(range(3, 12)) and f.annos == [2026]
    assert f.campos["__VIEWSTATE"] == "vs-1009-7" and f.campos[MES] == "7"
    assert [(r.diputado_id, r.anno, r.mes, r.tipo) for r in f.filas()][0] == (1009, 2026, 7, "operacionales")

    vacia = gastos_camara.parsear(ficha_html(1009))
    assert (vacia.mes, vacia.publicada, vacia.filas()) == (11, False, [])

    with pytest.raises(gastos_camara.CamaraBloqueada):
        gastos_camara.parsear(CLOUDFLARE)
    with pytest.raises(gastos_camara.FichaInvalida):
        gastos_camara.parsear("<html><body>otra página</body></html>")


def _camara(peticiones: list, bloquear_desde: int | None = None):
    def responder(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        if bloquear_desde is not None and len(peticiones) > bloquear_desde:
            return httpx.Response(403, text=CLOUDFLARE)
        dip = int(request.url.params["prmId"])
        if request.method == "GET":
            return httpx.Response(200, text=ficha_html(dip))
        datos = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        assert datos["__EVENTTARGET"] == MES and datos["__VIEWSTATE"].startswith(f"vs-{dip}-")  # postback válido
        return httpx.Response(200, text=ficha_html(dip, mes=int(datos[MES])))
    return lambda **kw: httpx.AsyncClient(transport=httpx.MockTransport(responder), **kw)


def _gastos(dip, mes):
    db = SessionLocal()
    try:
        return {g.categoria: g.monto for g in db.query(GastoParlamentario).filter_by(diputado_id=dip, anno=2026, mes=mes)}
    finally:
        db.close()


def test_sincronizar(api, monkeypatch):
    peticiones = []
    monkeypatch.setattr(gastos_camara, "_cliente", _camara(peticiones))
    db = SessionLocal()
    try:
        r = asyncio.run(gastos_camara.sincronizar_gastos_camara(db, diputado_ids=[1009, 1010], meses=[6, 7, 11], pausa=0))
    finally:
        db.close()
    assert r["bloqueado"] is None and r["errores"] == [] and r["fichas_leidas"] == 6
    assert r["no_publicados"] == ["1009:2026-11", "1010:2026-11", "1010:2026-06"]
    assert (r["filas"], r["meses"]) == (8, 3)
    assert [p.method for p in peticiones] == ["GET", "POST", "POST"] * 2  # noviembre viene en el GET
    assert peticiones[0].headers["user-agent"].startswith("VotaInformado")
    assert _gastos(1009, 7)["TRASLACIÓN"] == 3_334_340 and _gastos(1010, 7) == {"TRASLACIÓN": 200_000}
    assert api.get("/gastos/diputados", params={"desde": "2026-07", "hasta": "2026-07"}).json()[0]["total"] == 5_116_827


def test_bloqueo_cloudflare(api, monkeypatch):
    """Si Cloudflare bloquea, se detiene (no reintenta ni lo esquiva) y guarda lo que alcanzó a leer."""
    peticiones = []
    monkeypatch.setattr(gastos_camara, "_cliente", _camara(peticiones, bloquear_desde=3))
    db = SessionLocal()
    try:
        r = asyncio.run(gastos_camara.sincronizar_gastos_camara(db, diputado_ids=[1009, 1010], meses=[6, 7], pausa=0))
    finally:
        db.close()
    assert "403" in r["bloqueado"] and len(peticiones) == 4 and r["fichas_leidas"] == 2 and r["meses"] == 2


def test_cargar_html(api):
    from app.security import limiter
    limiter.reset()  # el administrador lo crea test_transparencia_gastos
    r = api.post("/auth/login", json={"username": "admin@gastos.cl", "password": "clave-segura-1"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}", "content-type": "text/html"}
    r = api.post("/admin/gastos/html", content=ficha_html(1010, mes=7).replace("200.000", "250.000").encode(), headers=h)
    assert r.status_code == 200, r.text
    assert r.json() == {"filas": 1, "meses": 1, "sin_identificar": [], "no_publicados": []}
    assert _gastos(1010, 7) == {"TRASLACIÓN": 250_000}
    assert api.post("/admin/gastos/html", content=CLOUDFLARE, headers=h).status_code == 422
    assert api.post("/admin/gastos/html", content=ficha_html(1010), headers=h).json()["no_publicados"] == ["1010:2026-11"]
