"""Páginas para compartir votaciones, parlamentarios y rankings.

El sitio (https://vota.softmind.cl, Firebase Hosting) reenvía /v/*, /d/* y /r/* a esta API. Con la app instalada,
el teléfono abre la app directamente (universal links en iOS, app links en Android, ver los archivos de
/.well-known del sitio). Sin la app, se muestra esta página: trae las etiquetas Open Graph para la vista previa en
WhatsApp y redes, y los botones de App Store y Google Play.

Son HTML, no JSON, y quedan fuera del esquema OpenAPI. No cambian ningún endpoint existente.
"""
import logging
from datetime import datetime
from html import escape
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from app.camara.client import consultar, consultar_o_404
from app.database import get_db
from app.models import Parliamentarian
from app.votaciones import boletin_de, enriquecer_votacion

logger = logging.getLogger(__name__)
router = APIRouter(include_in_schema=False)

SITIO = "https://vota.softmind.cl"
IMAGEN = f"{SITIO}/assets/og-image.png"
APP_STORE_ID = "6832350155"
APP_STORE = f"https://apps.apple.com/cl/app/id{APP_STORE_ID}"
ANDROID_PACKAGE = "com.softmind.votaInteligenteApp"
PLAY_STORE = f"https://play.google.com/store/apps/details?id={ANDROID_PACKAGE}"

# El CDN de Firebase Hosting guarda la página una hora: el enlace de un chat grupal no golpea la API en cada vista.
CACHE = "public, max-age=300, s-maxage=3600"

RANKINGS = {
    "asistencia": ("Ranking de asistencia", "Qué diputadas y diputados más y menos asisten a la Sala."),
    "gastos": ("Gastos de los diputados", "Cuánto gasta cada diputada y diputado en gastos operacionales."),
    "ciudadano": ("Ranking ciudadano", "Las diputadas y diputados mejor y peor evaluados por la ciudadanía."),
}


def _nombre(v: Any) -> Optional[str]:
    """Los campos con atributo vienen como {"Valor": 1, "Nombre": "Aprobado"}."""
    if isinstance(v, dict):
        return v.get("Nombre")
    return str(v) if v not in (None, "") else None


def _fecha(v: Any) -> Optional[str]:
    try:
        f = datetime.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None
    meses = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
    return f"{f.day} {meses[f.month - 1]} {f.year}"


def _corto(texto: str, maximo: int) -> str:
    texto = " ".join(texto.split())
    return texto if len(texto) <= maximo else texto[: maximo - 1].rstrip() + "…"


def _pagina(ruta: str, titulo: str, descripcion: str, imagen: str = IMAGEN, status: int = 200) -> HTMLResponse:
    url = f"{SITIO}{ruta}"
    t, d, u, i = escape(titulo), escape(descripcion), escape(url), escape(imagen)
    # Android: intent:// abre la app si está instalada (también desde el navegador interno de WhatsApp o Instagram)
    # y si no, Google Play.
    intent = escape(f"intent://vota.softmind.cl{ruta}#Intent;scheme=https;package={ANDROID_PACKAGE};"
                    f"S.browser_fallback_url={PLAY_STORE};end")
    html = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t} · Vota Informado</title>
<meta name="description" content="{d}">
<link rel="canonical" href="{u}">
<link rel="icon" href="{SITIO}/assets/favicon-64.png">
<meta name="apple-itunes-app" content="app-id={APP_STORE_ID}, app-argument={u}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Vota Informado">
<meta property="og:locale" content="es_CL">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<meta property="og:url" content="{u}">
<meta property="og:image" content="{i}">
<meta name="twitter:card" content="summary_large_image">
<style>
  body{{margin:0;font-family:Inter,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;background:#F4F6FB;color:#0B1B3F}}
  main{{max-width:440px;margin:0 auto;padding:48px 24px;text-align:center}}
  .logo{{height:40px;margin-bottom:32px}}
  h1{{font-size:24px;line-height:1.25;margin:0 0 12px}}
  p{{font-size:16px;line-height:1.5;color:#45526E;margin:0 0 32px}}
  a.boton{{display:block;padding:15px;border-radius:999px;font-weight:700;text-decoration:none;margin-bottom:12px}}
  .abrir{{background:#0B2E73;color:#fff}}
  .tienda{{background:#fff;color:#0B2E73;border:1.5px solid #D5DBEA}}
  small{{display:block;margin-top:24px;color:#7A869F}}
  [hidden]{{display:none!important}}
</style>
</head>
<body>
<main>
  <img class="logo" src="{SITIO}/assets/logo.svg" alt="Vota Informado">
  <h1>{t}</h1>
  <p>{d}</p>
  <a class="boton abrir" id="abrir" href="{intent}" hidden>Abrir en la app</a>
  <a class="boton tienda" id="ios" href="{APP_STORE}">Descargar en el App Store</a>
  <a class="boton tienda" id="android" href="{PLAY_STORE}">Descargar en Google Play</a>
  <small>Si ya tienes Vota Informado, este enlace abre la app.</small>
</main>
<script>
  var ua = navigator.userAgent;
  if (/android/i.test(ua)) {{ document.getElementById('abrir').hidden = false; document.getElementById('ios').hidden = true; }}
  else if (/iphone|ipad|ipod/i.test(ua)) {{ document.getElementById('android').hidden = true; }}
</script>
</body>
</html>"""
    return HTMLResponse(html, status_code=status, headers={"Cache-Control": CACHE})


@router.get("/v/{votacion_id}", response_class=HTMLResponse)
async def compartir_votacion(votacion_id: int):
    ruta = f"/v/{votacion_id}"
    try:
        v = await enriquecer_votacion(await consultar_o_404("WSLegislativo", "retornarVotacionDetalle",
                                                            "Votación no encontrada", prmVotacionId=votacion_id))
    except HTTPException as e:
        if e.status_code != 404:
            logger.warning(f"Compartir votación {votacion_id}: {e.detail}")
        return _pagina(ruta, "Votación en la Cámara", "Mira cómo votó cada diputada y diputado.",
                       status=404 if e.status_code == 404 else 200)
    v = v if isinstance(v, dict) else {}
    q = v.get("QueSeVota") if isinstance(v.get("QueSeVota"), dict) else {}
    que_se_vota = q.get("titulo")  # «Votación general», «Artículo 3»…
    # El nombre del proyecto (ya en caché: enriquecer_votacion consultó lo mismo).
    proyecto = None
    boletin = boletin_de(v.get("Descripcion"))
    if boletin:
        try:
            proyecto = ((await consultar("WSLegislativo", "retornarVotacionesXProyectoLey", prmNumeroBoletin=boletin))
                        or {}).get("Nombre")
        except HTTPException:
            pass
    tema = proyecto or que_se_vota or v.get("Descripcion") or f"Votación N° {votacion_id}"
    resultado = _nombre(v.get("Resultado"))
    titulo = _corto(f"{resultado}: {tema}" if resultado else tema, 110)
    partes = [f"A favor {v.get('TotalSi') or 0}", f"En contra {v.get('TotalNo') or 0}",
              f"Abstención {v.get('TotalAbstencion') or 0}"]
    if proyecto and que_se_vota:
        partes.insert(0, _corto(que_se_vota, 60))
    fecha = _fecha(v.get("Fecha"))
    if fecha:
        partes.append(fecha)
    descripcion = " · ".join(partes) + ". Mira cómo votó cada diputada y diputado."
    return _pagina(ruta, titulo, descripcion)


@router.get("/d/{parl_id}", response_class=HTMLResponse)
def compartir_parlamentario(parl_id: int, db: Session = Depends(get_db)):
    ruta = f"/d/{parl_id}"
    p = db.get(Parliamentarian, parl_id)
    if not p:
        return _pagina(ruta, "Parlamentario", "Conoce, califica y comenta a tus parlamentarios.", status=404)
    senado = p.chamber == "senador"
    if p.gender == "Femenino":
        cargo = "Senadora" if senado else "Diputada"
    elif p.gender == "Masculino":
        cargo = "Senador" if senado else "Diputado"
    else:
        cargo = "Senado" if senado else "Cámara de Diputadas y Diputados"
    detalle = [cargo]
    if p.party:
        detalle.append(p.party.alias or p.party.name)
    if p.district:
        detalle.append(f"{'Circunscripción' if senado else 'Distrito'} {p.district}")
    elif p.region:
        detalle.append(p.region)
    descripcion = " · ".join(detalle) + ". Mira cómo vota, su asistencia y lo que opina la ciudadanía."
    return _pagina(ruta, p.full_name, descripcion, imagen=p.photo_url or IMAGEN)


@router.get("/r/{tipo}", response_class=HTMLResponse)
def compartir_ranking(tipo: str):
    titulo, descripcion = RANKINGS.get(tipo, ("Rankings de parlamentarios", "Asistencia, gastos y evaluación ciudadana."))
    return _pagina(f"/r/{tipo}", titulo, descripcion, status=200 if tipo in RANKINGS else 404)
