"""Gastos operacionales desde las fichas de camara.cl (Transparencia Activa).

Página: https://www.camara.cl/diputados/detalle/gastosoperacionales.aspx?prmId=<Id del diputado>
- prmId es el mismo Id de la Cámara que usa opendata (Parliamentarian.external_id).
- Es un formulario ASP.NET WebForms: al abrirla muestra el último mes; los demás se piden con un postback
  (__EVENTTARGET = el <select> del mes o del año, más __VIEWSTATE y __EVENTVALIDATION de la página anterior).
- La tabla `table.tabla` trae una fila por categoría («TRASLACIÓN», «TELEFONÍA»...) con el monto en pesos
  («3.334.340»). Si el mes aún no se publica (la Cámara publica con dos meses de desfase) no hay tabla y aparece
  «Los datos de transparencia para el mes seleccionado no han sido publicados».

camara.cl está detrás de Cloudflare, que hoy responde 403 a los accesos automáticos. Este módulo NO intenta
saltarse esa protección: se identifica con su User-Agent, va lento y, si lo bloquean, se detiene y lo informa
(`CamaraBloqueada`). Para esos casos hay dos caminos que usan el mismo parser:
- guardar la ficha desde el navegador («Guardar como… → Página web, solo HTML», con el mes elegido) y cargarla con
  `python -m app.cli gastos-html ficha.html` o `POST /admin/gastos/html`;
- pedir a la Cámara que permita el acceso del bot o entregue la base (docs/solicitud_transparencia_gastos.md).

Uso:  python -m app.cli gastos-camara [--diputado 1009] [--anno 2026] [--mes 8]
"""
import asyncio
import logging
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

import httpx
from sqlalchemy.orm import Session

from app import gastos
from app.config import CAMARA_WEB_URL, GASTOS_PAUSA_SEGUNDOS, GASTOS_USER_AGENT
from app.models import Parliamentarian
from app.schemas import GastoIn

logger = logging.getLogger(__name__)

NO_PUBLICADO = "no han sido publicados"
_SUFIJO_DIPUTADO, _SUFIJO_MES, _SUFIJO_ANNO = "$ddlDiputados", "$ddlMes", "$ddlAno"


class CamaraBloqueada(Exception):
    """camara.cl (Cloudflare) rechazó el acceso automático."""


class FichaInvalida(ValueError):
    """El HTML no es una ficha de gastos operacionales."""


@dataclass
class FichaGastos:
    diputado_id: int | None
    diputado: str | None
    anno: int | None
    mes: int | None
    publicada: bool
    categorias: dict[str, int] = field(default_factory=dict)   # categoría → pesos (incluye las de $0)
    meses: list[int] = field(default_factory=list)              # meses que ofrece el selector
    annos: list[int] = field(default_factory=list)
    campos: dict[str, str] = field(default_factory=dict)        # campos del formulario, para el postback
    selects: dict[str, str] = field(default_factory=dict)       # sufijo ($ddlMes...) → name completo

    @property
    def total(self) -> int:
        return sum(self.categorias.values())

    def filas(self) -> list[GastoIn]:
        if not self.publicada or self.diputado_id is None or not self.anno or not self.mes:
            return []
        return [GastoIn(diputado_id=self.diputado_id, diputado=self.diputado, anno=self.anno, mes=self.mes,
                        tipo="operacionales", categoria=c, monto=m) for c, m in self.categorias.items()]


class _Lector(HTMLParser):
    """Recorre el HTML una vez y junta los <select>, los <input hidden> y las filas de table.tabla."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inputs: dict[str, str] = {}
        self.selects: dict[str, list[tuple[str, str, bool]]] = {}
        self._select: str | None = None
        self._option: list | None = None
        self.filas: list[list[str]] = []
        self._en_tabla = 0
        self._fila: list[str] | None = None
        self._celda: list[str] | None = None
        self.texto: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "input" and a.get("name"):
            if (a.get("type") or "text").lower() in ("hidden", "text"):
                self.inputs[a["name"]] = a.get("value") or ""
        elif tag == "select" and a.get("name"):
            self._select = a["name"]
            self.selects[self._select] = []
        elif tag == "option" and self._select is not None:
            self._option = [a.get("value") or "", [], "selected" in a]
        elif tag == "table":
            if self._en_tabla or "tabla" in (a.get("class") or "").split():
                self._en_tabla += 1
        elif self._en_tabla and tag == "tr":
            self._fila = []
        elif self._en_tabla and tag in ("td", "th") and self._fila is not None:
            self._celda = []

    def handle_endtag(self, tag):
        if tag == "option" and self._option is not None and self._select is not None:
            valor, texto, sel = self._option
            self.selects[self._select].append((valor, " ".join("".join(texto).split()), sel))
            self._option = None
        elif tag == "select":
            self._select = None
        elif self._en_tabla and tag in ("td", "th") and self._celda is not None and self._fila is not None:
            self._fila.append(" ".join("".join(self._celda).replace("\xa0", " ").split()))
            self._celda = None
        elif self._en_tabla and tag == "tr" and self._fila is not None:
            self.filas.append(self._fila)
            self._fila = None
        elif tag == "table" and self._en_tabla:
            self._en_tabla -= 1

    def handle_data(self, data):
        if self._option is not None:
            self._option[1].append(data)
        if self._celda is not None:
            self._celda.append(data)
        self.texto.append(data)


def _seleccion(opciones: list[tuple[str, str, bool]]) -> tuple[str, str] | None:
    elegida = next((o for o in opciones if o[2]), opciones[0] if opciones else None)
    return (elegida[0], elegida[1]) if elegida else None


def _entero(valor) -> int | None:
    return int(valor) if str(valor or "").strip().isdigit() else None


def parsear(html: str) -> FichaGastos:
    """Lee una ficha de gastos operacionales (la que entrega camara.cl o la guardada desde el navegador)."""
    lector = _Lector()
    lector.feed(html)
    texto = " ".join(" ".join(lector.texto).split())
    if "cf-error-details" in html or "Attention Required! | Cloudflare" in html:
        raise CamaraBloqueada("camara.cl devolvió la página de bloqueo de Cloudflare")

    selects = {suf: nombre for nombre in lector.selects
               for suf in (_SUFIJO_DIPUTADO, _SUFIJO_MES, _SUFIJO_ANNO) if nombre.endswith(suf)}
    if _SUFIJO_MES not in selects:
        raise FichaInvalida("No es una ficha de gastos operacionales de camara.cl (falta el selector de mes)")

    diputado = _seleccion(lector.selects.get(selects.get(_SUFIJO_DIPUTADO, ""), []))
    mes = _seleccion(lector.selects[selects[_SUFIJO_MES]])
    anno = _seleccion(lector.selects.get(selects.get(_SUFIJO_ANNO, ""), []))
    diputado_id = _entero(diputado[0]) if diputado else None
    if diputado_id is None:  # p. ej. una página guardada sin el selector: se usa el prmId del formulario
        m = re.search(r"prmId=(\d+)", html, re.I)
        diputado_id = int(m.group(1)) if m else None

    categorias: dict[str, int] = {}
    for fila in lector.filas:
        if len(fila) < 2 or not fila[0] or fila[0].lower() in ("gastos", "total"):
            continue
        if not re.fullmatch(r"\$?\s*-?[\d.]+(,\d+)?", fila[1].strip()):
            continue
        categoria = re.sub(r"\s+", " ", fila[0]).strip().upper()
        categorias[categoria] = categorias.get(categoria, 0) + gastos._monto(fila[1])

    campos = dict(lector.inputs)
    for nombre, opciones in lector.selects.items():
        sel = _seleccion(opciones)
        if sel:
            campos[nombre] = sel[0]

    return FichaGastos(
        diputado_id=diputado_id, diputado=diputado[1] if diputado else None,
        anno=_entero(anno[0]) if anno else None, mes=_entero(mes[0]) if mes else None,
        publicada=bool(categorias) and NO_PUBLICADO not in texto, categorias=categorias,
        meses=[int(v) for v, _, _ in lector.selects[selects[_SUFIJO_MES]] if v.isdigit()],
        annos=[int(v) for v, _, _ in lector.selects.get(selects.get(_SUFIJO_ANNO, ""), []) if v.isdigit()],
        campos=campos, selects=selects)


# --- Descarga ------------------------------------------------------------------------------------

def url_ficha(diputado_id: int) -> str:
    return f"{CAMARA_WEB_URL}/diputados/detalle/gastosoperacionales.aspx?prmId={diputado_id}"


_cliente = httpx.AsyncClient  # las pruebas lo reemplazan por uno con MockTransport


def cliente() -> httpx.AsyncClient:
    return _cliente(timeout=30, follow_redirects=True,
                    headers={"User-Agent": GASTOS_USER_AGENT, "Accept-Language": "es-CL,es;q=0.9"})


def _revisar(response: httpx.Response) -> FichaGastos:
    if response.status_code in (403, 429, 503) or "cf-error-details" in response.text:
        raise CamaraBloqueada(f"camara.cl respondió {response.status_code} (Cloudflare bloquea el acceso automático)")
    response.raise_for_status()
    return parsear(response.text)


async def _postback(http: httpx.AsyncClient, url: str, ficha: FichaGastos, sufijo: str, valor: int) -> FichaGastos:
    nombre = ficha.selects[sufijo]
    datos = {**ficha.campos, "__EVENTTARGET": nombre, "__EVENTARGUMENT": "", nombre: str(valor)}
    return _revisar(await http.post(url, data=datos, headers={"Referer": url}))


async def descargar(http: httpx.AsyncClient, diputado_id: int, anno: int | None = None,
                    mes: int | None = None, pausa: float = 0) -> FichaGastos:
    """Ficha de un diputado para un mes (por defecto, el que muestra camara.cl al abrirla)."""
    url = url_ficha(diputado_id)
    ficha = _revisar(await http.get(url))
    if anno and ficha.anno != anno and _SUFIJO_ANNO in ficha.selects:
        if anno not in ficha.annos:
            raise ValueError(f"camara.cl no ofrece el año {anno} (años: {ficha.annos})")
        await asyncio.sleep(pausa)
        ficha = await _postback(http, url, ficha, _SUFIJO_ANNO, anno)
    if mes and ficha.mes != mes:
        if mes not in ficha.meses:
            raise ValueError(f"camara.cl no ofrece el mes {mes} (meses: {ficha.meses})")
        await asyncio.sleep(pausa)
        ficha = await _postback(http, url, ficha, _SUFIJO_MES, mes)
    return ficha


async def sincronizar_gastos_camara(db: Session, diputado_ids: list[int] | None = None, anno: int | None = None,
                                    meses: list[int] | None = None, pausa: float | None = None) -> dict:
    """Recorre las fichas de camara.cl y guarda los gastos operacionales con `gastos.importar`.

    Sin `diputado_ids` usa los diputados en ejercicio del padrón; sin `meses`, todos los que ofrece la ficha.
    Si camara.cl bloquea el acceso, se detiene y guarda lo que alcanzó a leer (`bloqueado` en la respuesta).
    """
    pausa = GASTOS_PAUSA_SEGUNDOS if pausa is None else pausa
    if not diputado_ids:
        diputado_ids = [p.external_id for p in db.query(Parliamentarian.external_id).filter(
            Parliamentarian.chamber == "diputado", Parliamentarian.current.is_(True)).order_by(Parliamentarian.external_id)]
    filas: list[GastoIn] = []
    leidos, no_publicados, errores, bloqueado = 0, [], [], None
    async with cliente() as http:
        for dip in diputado_ids:
            try:
                ficha = await descargar(http, dip, anno=anno)
                pendientes = [m for m in (meses or ficha.meses) if m in ficha.meses]
                pendientes.sort(key=lambda m: m != ficha.mes)  # el mes que ya muestra la ficha, primero
                for m in pendientes:
                    if m != ficha.mes:
                        await asyncio.sleep(pausa)
                        ficha = await _postback(http, url_ficha(dip), ficha, _SUFIJO_MES, m)
                    leidos += 1
                    if ficha.publicada:
                        filas.extend(ficha.filas())
                    else:
                        no_publicados.append(f"{dip}:{ficha.anno}-{ficha.mes:02d}")
            except CamaraBloqueada as e:
                logger.warning(f"Gastos camara.cl: {e}; se detiene en el diputado {dip}")
                bloqueado = str(e)
                break
            except (httpx.HTTPError, FichaInvalida, ValueError) as e:
                logger.error(f"Gastos camara.cl, diputado {dip}: {e}")
                errores.append(f"{dip}: {e}")
            await asyncio.sleep(pausa)
    resultado = gastos.importar(db, filas, fuente="camara.cl (Transparencia Activa)") if filas else \
        {"filas": 0, "meses": 0, "sin_identificar": []}
    return {**resultado, "fichas_leidas": leidos, "no_publicados": no_publicados, "errores": errores,
            "bloqueado": bloqueado}


def importar_html(db: Session, paginas: list[str]) -> dict:
    """Carga fichas guardadas desde el navegador (una por diputado y mes)."""
    filas, no_publicados = [], []
    for html in paginas:
        ficha = parsear(html)
        if ficha.diputado_id is None:
            raise FichaInvalida("La ficha no dice de qué diputado es (falta prmId)")
        if not ficha.publicada:
            no_publicados.append(f"{ficha.diputado_id}:{ficha.anno}-{ficha.mes:02d}")
        filas.extend(ficha.filas())
    resultado = gastos.importar(db, filas, fuente="camara.cl (ficha guardada)") if filas else \
        {"filas": 0, "meses": 0, "sin_identificar": []}
    return {**resultado, "no_publicados": no_publicados}
