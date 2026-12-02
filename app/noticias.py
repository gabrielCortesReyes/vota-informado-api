"""Noticias por diputado: prensa oficial de la Cámara y prensa general rotulada como no oficial.

1) Prensa oficial. Fuente: el Centro de Prensa de la Cámara de Diputadas y Diputados, que es un WordPress en
https://www.camara.cl/cms con su API pública (/cms/wp-json/wp/v2/posts). Cada nota trae título, bajada
(«extracto», escrita por la Cámara) y el texto completo.

Cada corrida lee las notas de los últimos NOTICIAS_DIAS días que aún no estén guardadas, busca en el texto a los
diputados en ejercicio («Diego Schalper», «la diputada Bello»...) y guarda la nota solo si nombra a alguno.
- Con ANTHROPIC_API_KEY, Claude escribe un resumen en lenguaje simple y, por cada diputado nombrado, una frase
  con lo que la nota dice que hizo (y descarta coincidencias de nombre que no son él o ella).
- Sin la clave, el resumen es la bajada oficial y la frase es la oración de la nota donde aparece el diputado.

2) Prensa general (sincronizar_prensa, requiere ANTHROPIC_API_KEY). Cada corrida toma los PRENSA_POR_CORRIDA
diputados que llevan más tiempo sin buscar y le pide a Claude, con su búsqueda web, notas de medios de los últimos
PRENSA_DIAS días (resumen y qué hizo el diputado). Solo se aceptan enlaces que aparecieron en los resultados de la
búsqueda. La app las muestra como «Prensa · no es fuente oficial».

camara.cl está detrás de Cloudflare, que puede responder 403 a los accesos automáticos. Este módulo NO intenta
saltarse esa protección: se identifica con su User-Agent, va lento y, si lo bloquean, se detiene y lo informa
(resultado["bloqueado"]).

Uso:  python -m app.cli noticias [--dias N]   o   POST /admin/noticias/sincronizar
      (en producción lo corre el job de Cloud Run "vota-informado-noticias", programado con Cloud Scheduler)
"""
import asyncio
import html
import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session

from app.config import (ANTHROPIC_API_KEY, CAMARA_WEB_URL, NOTICIAS_DIAS, NOTICIAS_MODELO, NOTICIAS_PAUSA_SEGUNDOS,
                        NOTICIAS_USER_AGENT, PRENSA_BUSQUEDAS_MAX, PRENSA_DIAS, PRENSA_POR_CORRIDA)
from app.models import Noticia, NoticiaBusqueda, NoticiaParlamentario, Parliamentarian

logger = logging.getLogger(__name__)

FUENTE = "camara"
EMISOR = "Cámara de Diputadas y Diputados"
POR_PAGINA = 50
MAX_PAGINAS = 10
MAX_TEXTO_IA = 20000  # caracteres de la nota que se envían a Claude (las notas de la Cámara rara vez pasan de 8000)


class CamaraBloqueada(Exception):
    """camara.cl (Cloudflare) rechazó el acceso automático."""


# --- Texto ----------------------------------------------------------------------------------

def texto_plano(contenido_html: str | None) -> str:
    if not contenido_html:
        return ""
    t = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", contenido_html, flags=re.S | re.I)
    t = re.sub(r"</(p|div|li|h\d)>|<br\s*/?>", "\n", t, flags=re.I)
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"[ \t\xa0]+", " ", re.sub(r"\n\s*\n+", "\n", t)).strip()


def _norm(texto: str) -> str:
    """minúsculas y sin tildes (la ñ queda como n), para comparar nombres."""
    t = unicodedata.normalize("NFKD", texto.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


# --- Diputados nombrados en una nota --------------------------------------------------------

@dataclass
class Candidato:
    parl: Parliamentarian
    patrones: list[re.Pattern]


def candidatos(db: Session) -> list[Candidato]:
    """Patrones de búsqueda de cada diputado en ejercicio.

    - Un nombre de pila + el apellido paterno («diego schalper», «jaime bassa»).
    - «diputado/a + apellido» solo si ningún otro diputado en ejercicio tiene ese apellido paterno
      (hay tres Ramírez, tres Muñoz, dos Kast...).
    """
    diputados = (db.query(Parliamentarian)
                 .filter(Parliamentarian.chamber == "diputado", Parliamentarian.current.is_(True)).all())
    por_apellido: dict[str, int] = {}
    for p in diputados:
        por_apellido[_norm(p.last_name)] = por_apellido.get(_norm(p.last_name), 0) + 1
    salida = []
    for p in diputados:
        apellido = re.escape(_norm(p.last_name).strip())
        nombres = [re.escape(n) for n in _norm(p.first_name).split() if len(n) >= 3 and n not in ("del", "las", "los")]
        patrones = [re.compile(rf"\b{n}\s+{apellido}\b") for n in nombres]
        if por_apellido[_norm(p.last_name)] == 1:
            patrones.append(re.compile(rf"\bdiputad[oa]s?\s+(?:[a-z]+\s+){{0,2}}?{apellido}\b"))
        salida.append(Candidato(p, patrones))
    return salida


def mencionados(texto: str, cands: list[Candidato]) -> list[Parliamentarian]:
    t = _norm(texto)
    return [c.parl for c in cands if any(pat.search(t) for pat in c.patrones)]


def oracion_con(texto: str, p: Parliamentarian, cands: list[Candidato]) -> str | None:
    """La primera oración de la nota que nombra al diputado (resumen sin IA)."""
    patrones = next((c.patrones for c in cands if c.parl.id == p.id), [])
    for oracion in re.split(r"(?<=[.!?»”])\s+|\n", texto):
        if any(pat.search(_norm(oracion)) for pat in patrones):
            o = oracion.strip()
            return o if len(o) <= 400 else o[:397].rsplit(" ", 1)[0] + "…"
    return None


# --- Lectura de la fuente --------------------------------------------------------------------

_cliente = httpx.AsyncClient  # las pruebas lo reemplazan por uno con MockTransport


def cliente() -> httpx.AsyncClient:
    return _cliente(timeout=30, follow_redirects=True,
                    headers={"User-Agent": NOTICIAS_USER_AGENT, "Accept": "application/json"})


def _revisar(r: httpx.Response) -> None:
    if (r.status_code in (403, 429, 503) or r.headers.get("cf-mitigated")
            or "application/json" not in r.headers.get("content-type", "")):
        raise CamaraBloqueada(f"camara.cl respondió {r.status_code} ({r.headers.get('content-type', 'sin tipo')}); "
                              "Cloudflare puede estar bloqueando el acceso automático")
    r.raise_for_status()


async def leer_notas(http: httpx.AsyncClient, desde: datetime) -> list[dict]:
    """Notas publicadas desde `desde` (UTC), de la más nueva a la más antigua."""
    notas: list[dict] = []
    for pagina in range(1, MAX_PAGINAS + 1):
        r = await http.get(f"{CAMARA_WEB_URL}/cms/wp-json/wp/v2/posts", params={
            "after": desde.strftime("%Y-%m-%dT%H:%M:%S"), "per_page": POR_PAGINA, "page": pagina,
            "orderby": "date", "order": "desc", "_fields": "id,date_gmt,link,title,excerpt,content"})
        if r.status_code == 400 and pagina > 1:  # WordPress: página fuera de rango
            break
        _revisar(r)
        lote = r.json()
        notas.extend(lote)
        if len(lote) < POR_PAGINA or pagina >= int(r.headers.get("X-WP-TotalPages", pagina)):
            break
        await asyncio.sleep(NOTICIAS_PAUSA_SEGUNDOS)
    return notas


# --- Resumen con Claude -----------------------------------------------------------------------

SISTEMA = (
    "Resumes notas de prensa de la Cámara de Diputadas y Diputados de Chile para una app ciudadana que ayuda a "
    "saber si un diputado representa a sus votantes. Escribe en español de Chile, en lenguaje simple, neutral y "
    "sin adjetivos valorativos. Usa solo lo que dice la nota: no agregues contexto, opiniones ni datos externos."
)
ESQUEMA = {
    "type": "object",
    "properties": {
        "resumen": {"type": "string", "description": "2 o 3 oraciones: qué pasó y por qué le importa a la ciudadanía"},
        "diputados": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "id": {"type": "integer"},
                "es_la_persona": {"type": "boolean",
                                  "description": "false si el nombre coincide pero la nota habla de otra persona"},
                "que_hizo": {"type": "string",
                             "description": "una oración con lo que la nota dice que hizo, dijo o votó"},
            },
            "required": ["id", "es_la_persona", "que_hizo"], "additionalProperties": False}},
    },
    "required": ["resumen", "diputados"], "additionalProperties": False,
}

_anthropic = None  # cliente compartido; las pruebas lo reemplazan


def _cliente_ia():
    global _anthropic
    if _anthropic is None:
        import anthropic
        _anthropic = anthropic.AsyncAnthropic(api_key=ANTHROPIC_API_KEY)
    return _anthropic


async def resumir_con_ia(titulo: str, texto: str, diputados: list[Parliamentarian]) -> dict | None:
    """{"resumen": str, "diputados": {id: "qué hizo" | None si no es la persona}} o None si no se pudo."""
    lista = "\n".join(f"- id {p.id}: {p.full_name.title()}" for p in diputados)
    try:
        r = await _cliente_ia().beta.messages.create(
            model=NOTICIAS_MODELO, max_tokens=4000, system=SISTEMA,
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESQUEMA}},
            messages=[{"role": "user", "content": (
                f"<nota>\n<titulo>{titulo}</titulo>\n<texto>\n{texto[:MAX_TEXTO_IA]}\n</texto>\n</nota>\n\n"
                f"Diputados cuyo nombre aparece en la nota:\n{lista}\n\n"
                "Resume la nota y, para cada diputado de la lista, indica si la nota realmente habla de esa persona "
                "y qué hizo, dijo o votó según la nota.")}],
        )
    except Exception as e:  # la IA es opcional: si falla, queda el resumen oficial
        logger.warning(f"Claude no pudo resumir «{titulo}»: {e}")
        return None
    if r.stop_reason != "end_turn":
        logger.warning(f"Claude no terminó el resumen de «{titulo}» (stop_reason={r.stop_reason})")
        return None
    try:
        datos = json.loads(next(b.text for b in r.content if b.type == "text"))
    except (StopIteration, ValueError) as e:
        logger.warning(f"Respuesta de Claude ilegible para «{titulo}»: {e}")
        return None
    ids = {p.id for p in diputados}
    try:
        return {"resumen": datos["resumen"].strip(),
                "diputados": {d["id"]: (d["que_hizo"].strip() if d["es_la_persona"] else None)
                              for d in datos["diputados"] if d["id"] in ids}}
    except (KeyError, TypeError, AttributeError) as e:
        logger.warning(f"Respuesta de Claude incompleta para «{titulo}»: {e}")
        return None


# --- Sincronización ---------------------------------------------------------------------------

def _fecha(nota: dict) -> datetime:
    return datetime.fromisoformat(nota["date_gmt"]).replace(tzinfo=None)  # UTC, como el resto de la base


async def sincronizar_noticias(db: Session, dias: int | None = None, usar_ia: bool | None = None,
                               prensa: int | None = None) -> dict:
    """Prensa oficial de la Cámara y, con Claude, prensa general de `prensa` diputados (PRENSA_POR_CORRIDA)."""
    usar_ia = bool(ANTHROPIC_API_KEY) if usar_ia is None else usar_ia
    resultado = await sincronizar_camara(db, dias=dias, usar_ia=usar_ia)
    prensa = PRENSA_POR_CORRIDA if prensa is None else prensa
    resultado["prensa"] = await sincronizar_prensa(db, limite=prensa) if usar_ia and prensa > 0 else None
    logger.info(f"Noticias: {resultado}")
    return resultado


async def sincronizar_camara(db: Session, dias: int | None = None, usar_ia: bool = False) -> dict:
    dias = dias or NOTICIAS_DIAS
    resultado = {"revisadas": 0, "nuevas": 0, "sin_diputados": 0, "menciones": 0, "resumen_ia": 0,
                 "bloqueado": None}
    desde = datetime.now(timezone.utc) - timedelta(days=dias)
    try:
        async with cliente() as http:
            notas = await leer_notas(http, desde)
    except CamaraBloqueada as e:
        logger.error(f"Noticias: {e}. No se intenta saltar la protección.")
        resultado["bloqueado"] = str(e)
        return resultado
    resultado["revisadas"] = len(notas)
    guardadas = {e for (e,) in db.query(Noticia.externo_id).filter(
        Noticia.fuente == FUENTE, Noticia.externo_id.in_([str(n["id"]) for n in notas]))}
    cands = candidatos(db)
    for nota in reversed(notas):  # de la más antigua a la más nueva
        if str(nota["id"]) in guardadas:
            continue
        titulo = html.unescape((nota.get("title") or {}).get("rendered", "")).strip()
        texto = texto_plano((nota.get("content") or {}).get("rendered"))
        extracto = texto_plano((nota.get("excerpt") or {}).get("rendered")) or None
        diputados = mencionados(f"{titulo}\n{texto}", cands)
        if not diputados or not titulo:
            resultado["sin_diputados"] += 1
            continue
        ia = await resumir_con_ia(titulo, texto, diputados) if usar_ia else None
        roles = ia["diputados"] if ia else {}
        n = Noticia(fuente=FUENTE, externo_id=str(nota["id"]), url=nota["link"], titulo=titulo[:300], emisor=EMISOR,
                    extracto=extracto, resumen=(ia or {}).get("resumen") or extracto, resumen_ia=bool(ia),
                    publicada_at=_fecha(nota))
        for p in diputados:
            if p.id in roles and roles[p.id] is None:  # Claude dice que es otra persona con el mismo nombre
                continue
            n.menciones.append(NoticiaParlamentario(parliamentarian_id=p.id,
                                                    rol=roles.get(p.id) or oracion_con(texto, p, cands)))
        if not n.menciones:
            resultado["sin_diputados"] += 1
            continue
        db.add(n)
        db.commit()
        resultado["nuevas"] += 1
        resultado["menciones"] += len(n.menciones)
        resultado["resumen_ia"] += int(bool(ia))
    return resultado


# --- Prensa general (no oficial) con la búsqueda web de Claude ----------------------------------

FUENTE_PRENSA = "prensa"
SISTEMA_PRENSA = (
    "Buscas notas de prensa chilena sobre diputados para una app ciudadana que ayuda a saber si un diputado "
    "representa a sus votantes. Solo cuentan notas de medios de comunicación (diarios, radios, TV, medios "
    "digitales y regionales) en que la persona indicada aparezca por lo que hizo, dijo o votó como diputada o "
    "diputado. Descarta homónimos, redes sociales, blogs personales, columnas de opinión y sitios del propio "
    "diputado o de su partido. Resume en español de Chile, en lenguaje simple y neutral, usando solo lo que dice "
    "cada nota."
)
FORMATO_PRENSA = (
    'Responde al final SOLO con un objeto JSON, sin texto antes ni después: {"noticias": [{"url": "...", '
    '"titulo": "...", "medio": "...", "fecha": "AAAA-MM-DD", "resumen": "2 oraciones sobre la nota", '
    '"que_hizo": "una oración con lo que hizo, dijo o votó según la nota"}]}. Máximo 5 notas, las más '
    'relevantes. Si no encuentras notas que cumplan, responde {"noticias": []}.'
)


def _urls(obj) -> set[str]:
    """Todas las URL que aparecen en los bloques de resultados de búsqueda (para no aceptar enlaces inventados)."""
    urls: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "url" and isinstance(v, str):
                urls.add(v)
            else:
                urls |= _urls(v)
    elif isinstance(obj, list):
        for v in obj:
            urls |= _urls(v)
    return urls


def _sin_fragmento(url: str) -> str:
    return url.split("#")[0].rstrip("/")


def _json_final(texto: str) -> dict | None:
    inicio, fin = texto.find("{"), texto.rfind("}")
    if inicio < 0 or fin <= inicio:
        return None
    try:
        return json.loads(texto[inicio:fin + 1])
    except ValueError:
        return None


async def buscar_prensa(p: Parliamentarian, dias: int | None = None) -> list[dict] | None:
    """Notas de prensa recientes sobre el diputado, o None si la búsqueda falló."""
    dias = dias or PRENSA_DIAS
    genero = "diputada" if (p.gender or "").lower().startswith("f") else "diputado"
    detalle = ", ".join(x for x in (f"distrito {p.district}" if p.district else None,
                                    p.party.name if p.party else None) if x)
    pedido = (f"Busca notas de prensa de los últimos {dias} días (hoy es {datetime.now(timezone.utc):%Y-%m-%d}) "
              f"sobre {p.full_name.title()}, {genero} de Chile{f' ({detalle})' if detalle else ''}.\n\n"
              f"{FORMATO_PRENSA}")
    mensajes = [{"role": "user", "content": pedido}]
    bloques: list = []
    try:
        for _ in range(3):  # pause_turn: el servidor continúa la misma búsqueda
            r = await _cliente_ia().beta.messages.create(
                model=NOTICIAS_MODELO, max_tokens=8000, system=SISTEMA_PRENSA,
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
                output_config={"effort": "low"},
                tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": PRENSA_BUSQUEDAS_MAX,
                        "blocked_domains": ["camara.cl"],
                        "user_location": {"type": "approximate", "country": "CL"}}],
                messages=mensajes)
            bloques.extend(r.content)
            if r.stop_reason != "pause_turn":
                break
            mensajes = [mensajes[0], {"role": "assistant", "content": r.content}]
    except Exception as e:
        logger.warning(f"Búsqueda de prensa falló para {p.full_name}: {e}")
        return None
    if r.stop_reason != "end_turn":
        logger.warning(f"Búsqueda de prensa de {p.full_name} terminó con stop_reason={r.stop_reason}")
        return None
    texto = "".join(b.text for b in r.content if getattr(b, "type", None) == "text")
    datos = _json_final(texto)
    if datos is None:
        logger.warning(f"Respuesta ilegible en la búsqueda de prensa de {p.full_name}")
        return None
    vistas = {_sin_fragmento(u) for u in _urls([b.model_dump() if hasattr(b, "model_dump") else b
                                                 for b in bloques if getattr(b, "type", None) != "text"])}
    notas = []
    for n in datos.get("noticias") or []:
        url = str(n.get("url") or "")
        if not url.startswith("http") or _sin_fragmento(url) not in vistas or "camara.cl" in url:
            continue  # solo enlaces que vinieron de la búsqueda
        try:
            fecha = datetime.fromisoformat(str(n.get("fecha"))[:10])
        except ValueError:
            fecha = None
        if fecha and fecha < datetime.now() - timedelta(days=dias + 2):
            continue
        notas.append({"url": url[:500], "titulo": str(n.get("titulo") or "").strip()[:300],
                      "medio": str(n.get("medio") or "").strip()[:150] or None, "fecha": fecha,
                      "resumen": str(n.get("resumen") or "").strip() or None,
                      "que_hizo": str(n.get("que_hizo") or "").strip() or None})
    return [n for n in notas if n["titulo"]]


def _clave(url: str) -> str:
    import hashlib
    return hashlib.sha1(_sin_fragmento(url).encode()).hexdigest()[:40]


async def sincronizar_prensa(db: Session, limite: int | None = None) -> dict:
    """Busca prensa de los `limite` diputados que llevan más tiempo sin buscar."""
    limite = PRENSA_POR_CORRIDA if limite is None else limite
    resultado = {"diputados": 0, "fallidas": 0, "nuevas": 0, "menciones": 0}
    ultima = {b.parliamentarian_id: b for b in db.query(NoticiaBusqueda)}
    diputados = (db.query(Parliamentarian)
                 .filter(Parliamentarian.chamber == "diputado", Parliamentarian.current.is_(True)).all())
    diputados.sort(key=lambda p: (ultima[p.id].buscado_at if p.id in ultima else datetime.min, p.id))
    for p in diputados[:limite]:
        notas = await buscar_prensa(p)
        resultado["diputados"] += 1
        if notas is None:
            resultado["fallidas"] += 1
            continue
        vistas: set[str] = set()
        for n in notas:
            clave = _clave(n["url"])
            if clave in vistas:
                continue
            vistas.add(clave)
            noticia = db.query(Noticia).filter_by(fuente=FUENTE_PRENSA, externo_id=clave).first()
            if noticia is None:
                noticia = Noticia(fuente=FUENTE_PRENSA, externo_id=clave, url=n["url"], titulo=n["titulo"],
                                  emisor=n["medio"], resumen=n["resumen"], resumen_ia=True,
                                  publicada_at=n["fecha"] or datetime.now(timezone.utc).replace(tzinfo=None))
                db.add(noticia)
                resultado["nuevas"] += 1
            if not any(m.parliamentarian_id == p.id for m in noticia.menciones):
                noticia.menciones.append(NoticiaParlamentario(parliamentarian_id=p.id, rol=n["que_hizo"]))
                resultado["menciones"] += 1
        b = ultima.get(p.id) or NoticiaBusqueda(parliamentarian_id=p.id)
        b.buscado_at, b.encontradas = datetime.now(timezone.utc).replace(tzinfo=None), len(notas)
        db.add(b)
        db.commit()
    return resultado
