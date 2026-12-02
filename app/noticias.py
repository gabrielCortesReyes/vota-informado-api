"""Noticias por diputado: prensa oficial de la Cámara y prensa general rotulada como no oficial.

1) Prensa oficial. Fuente: el Centro de Prensa de la Cámara de Diputadas y Diputados, que es un WordPress en
https://www.camara.cl/cms con su API pública (/cms/wp-json/wp/v2/posts). Cada nota trae título, bajada
(«extracto», escrita por la Cámara) y el texto completo.

Cada corrida lee las notas de los últimos NOTICIAS_DIAS días que aún no estén guardadas, busca en el texto a los
diputados en ejercicio («Diego Schalper», «la diputada Bello»...) y guarda la nota solo si nombra a alguno.
El resumen es la bajada oficial y «qué hizo» es la oración de la nota donde aparece el diputado.

2) Prensa general (sincronizar_prensa): RSS públicos de medios chilenos (PRENSA_FEEDS). Se guardan solo las notas
de los últimos PRENSA_DIAS días que nombran a un diputado, con título, enlace, fecha y un trozo de la bajada que
publica el propio medio. La app las muestra como «Prensa · no es fuente oficial». Sin IA.

camara.cl está detrás de Cloudflare, que hoy responde 403 a los accesos automáticos (probado el 2026-12-02).
Este módulo NO intenta saltarse esa protección: se identifica con su User-Agent, va lento y, si lo bloquean, se detiene y lo informa
(resultado["bloqueado"]).

Uso:  python -m app.cli noticias [--dias N]   o   POST /admin/noticias/sincronizar
      (en producción lo corre el job de Cloud Run "vota-informado-noticias", programado con Cloud Scheduler)
"""
import asyncio
import hashlib
import html
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import unquote, urljoin
from xml.etree import ElementTree

import httpx
from sqlalchemy.orm import Session

from app.config import CAMARA_WEB_URL, NOTICIAS_DIAS, NOTICIAS_PAUSA_SEGUNDOS, NOTICIAS_USER_AGENT, PRENSA_DIAS, PRENSA_FEEDS
from app.models import Noticia, NoticiaParlamentario, Parliamentarian

logger = logging.getLogger(__name__)

FUENTE = "camara"
EMISOR = "Cámara de Diputadas y Diputados"
POR_PAGINA = 50
MAX_PAGINAS = 10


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
        if _es_homonimo(p):
            # comparte nombre con una figura pública: solo cuenta con el segundo apellido o «diputado … Kast»
            patrones = [re.compile(rf"\bdiputad[oa]\s+(?:[a-z]+\s+){{0,2}}?{apellido}\b")]
            if p.second_last_name:
                patrones.append(re.compile(rf"\b{apellido}\s+{re.escape(_norm(p.second_last_name).strip())}\b"))
        elif por_apellido[_norm(p.last_name)] == 1:
            patrones.append(re.compile(rf"\bdiputad[oa]s?\s+(?:[a-z]+\s+){{0,2}}?{apellido}\b"))
        salida.append(Candidato(p, patrones))
    return salida


# Diputados que comparten nombre de pila y apellido con una figura pública más nombrada en la prensa.
# Para ellos no basta «José Antonio Kast»: hace falta el segundo apellido o que la nota diga «diputado».
HOMONIMOS = ("jose antonio kast",)


def _es_homonimo(p: Parliamentarian) -> bool:
    nombre = _norm(f"{p.first_name} {p.last_name}")
    return any(re.search(rf"\b{h}\b", nombre) for h in HOMONIMOS)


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


# --- Sincronización ---------------------------------------------------------------------------

def _fecha(nota: dict) -> datetime:
    return datetime.fromisoformat(nota["date_gmt"]).replace(tzinfo=None)  # UTC, como el resto de la base


async def sincronizar_noticias(db: Session, dias: int | None = None) -> dict:
    """Prensa oficial de la Cámara y prensa general (RSS de medios chilenos)."""
    resultado = await sincronizar_camara(db, dias=dias)
    resultado["prensa"] = await sincronizar_prensa(db)
    logger.info(f"Noticias: {resultado}")
    return resultado


async def sincronizar_camara(db: Session, dias: int | None = None) -> dict:
    dias = dias or NOTICIAS_DIAS
    resultado = {"revisadas": 0, "nuevas": 0, "sin_diputados": 0, "menciones": 0, "bloqueado": None}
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
        n = Noticia(fuente=FUENTE, externo_id=str(nota["id"]), url=nota["link"], titulo=titulo[:300], emisor=EMISOR,
                    extracto=extracto, resumen=extracto, resumen_ia=False, publicada_at=_fecha(nota))
        for p in diputados:
            n.menciones.append(NoticiaParlamentario(parliamentarian_id=p.id, rol=oracion_con(texto, p, cands)))
        db.add(n)
        db.commit()
        resultado["nuevas"] += 1
        resultado["menciones"] += len(n.menciones)
    return resultado


# --- Prensa general (no oficial): RSS públicos de medios chilenos ------------------------------

FUENTE_PRENSA = "prensa"
MAX_BAJADA = 300  # caracteres de la bajada del medio que se guardan (el resto se lee en el medio)
_NS = {"content": "http://purl.org/rss/1.0/modules/content/"}


def _clave(url: str) -> str:
    return hashlib.sha1(url.split("#")[0].rstrip("/").encode()).hexdigest()[:40]


def _recortar(texto: str, n: int) -> str:
    return texto if len(texto) <= n else texto[:n - 1].rsplit(" ", 1)[0] + "…"


def _sin_pie_wordpress(texto: str) -> str:
    """Quita el pie que WordPress agrega a la bajada: «The post X appeared first on Y.» / «La entrada X se publicó primero en Y.»"""
    t = re.sub(r"\s*(The post .*? appeared first on|La entrada .*? se public[oó] primero en) .*$", "", texto, flags=re.S)
    return t.strip()


_HREF = re.compile(r"""<a[^>]*href=["']([^"']+)""")


def leer_feed(xml_texto: str, base: str = "") -> list[dict]:
    """Ítems de un RSS 2.0: título, enlace, fecha (UTC sin zona), bajada y texto (si el feed lo trae)."""
    raiz = ElementTree.fromstring(xml_texto)
    items = []
    for it in raiz.iter("item"):
        titulo_crudo = html.unescape((it.findtext("title") or "").strip())
        enlace = (it.findtext("link") or "").strip()
        titulo = texto_plano(titulo_crudo)  # algunos feeds (Interferencia) traen el título como <a href=…>
        if "%3ca" in enlace.lower():
            enlace = unquote(enlace)
        href = None
        if "<a" in enlace or not enlace.startswith("http"):
            href = _HREF.search(html.unescape(enlace)) or _HREF.search(titulo_crudo)
        if href:
            enlace = urljoin(enlace if enlace.startswith("http") else base, href.group(1))
        if not titulo or not enlace.startswith("http"):
            continue
        try:
            fecha = parsedate_to_datetime(it.findtext("pubDate") or "")
            fecha = fecha.astimezone(timezone.utc).replace(tzinfo=None) if fecha.tzinfo else fecha
        except (TypeError, ValueError):
            fecha = None
        items.append({"titulo": titulo, "url": enlace, "fecha": fecha,
                      "bajada": _sin_pie_wordpress(texto_plano(it.findtext("description"))),
                      "texto": texto_plano(it.findtext("content:encoded", namespaces=_NS))})
    return items


async def sincronizar_prensa(db: Session, feeds: dict[str, str] | None = None, dias: int | None = None) -> dict:
    """Lee los RSS de PRENSA_FEEDS y guarda las notas recientes que nombran a diputados en ejercicio.

    Solo se guarda lo que el propio medio publica en su feed: título, enlace, fecha y un trozo de la bajada.
    Si un medio bloquea o falla, se anota y se sigue con el siguiente (no se intenta saltar ningún bloqueo).
    """
    feeds = PRENSA_FEEDS if feeds is None else feeds
    desde = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=dias or PRENSA_DIAS)
    resultado = {"medios": 0, "items": 0, "nuevas": 0, "menciones": 0, "errores": []}
    cands = candidatos(db)
    async with _cliente(timeout=30, follow_redirects=True,
                        headers={"User-Agent": NOTICIAS_USER_AGENT,
                                 "Accept": "application/rss+xml, application/xml, text/xml"}) as http:
        for medio, url in feeds.items():
            try:
                r = await http.get(url)
                r.raise_for_status()
                items = leer_feed(r.text, base=url)
            except (httpx.HTTPError, ElementTree.ParseError) as e:
                resultado["errores"].append(f"{medio}: {e}")
                logger.warning(f"Prensa: no se pudo leer {medio} ({url}): {e}")
                continue
            resultado["medios"] += 1
            for it in items:
                if it["fecha"] and it["fecha"] < desde:
                    continue
                resultado["items"] += 1
                clave = _clave(it["url"])
                if db.query(Noticia.id).filter_by(fuente=FUENTE_PRENSA, externo_id=clave).first():
                    continue
                texto = "\n".join(x for x in (it["titulo"], it["bajada"], it["texto"]) if x)
                diputados = mencionados(texto, cands)
                if not diputados:
                    continue
                bajada = _recortar(it["bajada"], MAX_BAJADA) if it["bajada"] else None
                n = Noticia(fuente=FUENTE_PRENSA, externo_id=clave, url=it["url"][:500], titulo=it["titulo"][:300],
                            emisor=medio, extracto=bajada, resumen=bajada, resumen_ia=False,
                            publicada_at=it["fecha"] or datetime.now(timezone.utc).replace(tzinfo=None))
                for p in diputados:
                    # la oración de la bajada o del texto que lo nombra (el título ya se muestra aparte)
                    rol = oracion_con("\n".join(x for x in (it["bajada"], it["texto"]) if x), p, cands)
                    n.menciones.append(NoticiaParlamentario(parliamentarian_id=p.id,
                                                            rol=_recortar(rol, MAX_BAJADA) if rol else None))
                db.add(n)
                db.commit()
                resultado["nuevas"] += 1
                resultado["menciones"] += len(n.menciones)
            await asyncio.sleep(NOTICIAS_PAUSA_SEGUNDOS)
    return resultado
