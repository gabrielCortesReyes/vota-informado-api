"""Configuración leída desde variables de entorno (o un archivo .env)."""
import logging
import os
from urllib.parse import quote_plus

from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)


def _database_url() -> str:
    """DATABASE_URL > variables PGSQL_* > SQLite local."""
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]
    host = os.getenv("PGSQL_HOSTNAME")
    if host:
        user = os.getenv("PGSQL_USERNAME", "postgres")
        password = quote_plus(os.getenv("PGSQL_PASSWORD", ""))
        name = os.getenv("PGSQL_DBNAME", "vota_informado")
        port = os.getenv("PGSQL_PORT", "5432")
        if host.startswith("/"):  # socket de Cloud SQL (/cloudsql/proyecto:region:instancia)
            return f"postgresql://{user}:{password}@/{name}?host={host}"
        return f"postgresql://{user}:{password}@{host}:{port}/{name}"
    return "sqlite:///./vota_informado.db"


DATABASE_URL = _database_url()

SECRET_KEY = os.getenv("APP_SECRET_KEY", "cambia-esta-clave")
ALGORITHM = os.getenv("APP_ALGORITHM", "HS256")
ACCESS_TOKEN_MINUTES = int(os.getenv("APP_ACCESS_TOKEN_EXPIRE", "60"))
REFRESH_TOKEN_DAYS = int(os.getenv("APP_REFRESH_TOKEN_EXPIRE_DAYS", "7"))
if SECRET_KEY == "cambia-esta-clave":
    logger.warning("⚠️ APP_SECRET_KEY no está configurada: no usar así en producción")

CAMARA_BASE_URL = os.getenv("CAMARA_BASE_URL", "https://opendata.camara.cl/camaradiputados/WServices")
CAMARA_TIMEOUT = float(os.getenv("CAMARA_TIMEOUT_SECONDS", "30"))
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "3600"))  # 1 hora
# Asistencia a la Sala: se cuenta desde el inicio del período legislativo vigente (LVII: 11-03-2026)
PERIODO_INICIO = os.getenv("PERIODO_INICIO", "2026-03-11")
# Las sesiones de los últimos N días se vuelven a leer: la Cámara agrega justificaciones después
ASISTENCIA_RECARGAR_DIAS = int(os.getenv("ASISTENCIA_RECARGAR_DIAS", "30"))
# Proyectos de ley: cuántos detalles (materias y autores) se piden por corrida y desde qué año
PROYECTOS_DETALLES_POR_CORRIDA = int(os.getenv("PROYECTOS_DETALLES_POR_CORRIDA", "500"))
PROYECTOS_DESDE_ANNO = int(os.getenv("PROYECTOS_DESDE_ANNO", "2025"))

WPP_ENDPOINT = os.getenv("WPP_ENDPOINT")
WPP_TOKEN = os.getenv("WPP_TOKEN")

SENADO_SENADORES_URL = os.getenv("SENADO_SENADORES_URL", "https://tramitacion.senado.cl/wspublico/senadores_vigentes.php")
WIKIPEDIA_API = os.getenv("WIKIPEDIA_API", "https://es.wikipedia.org")
# Wikimedia pide un User-Agent que identifique la app y un contacto (URL o correo del proyecto)
WIKIPEDIA_USER_AGENT = os.getenv("WIKIPEDIA_USER_AGENT", "VotaInformado/3.0 (https://opendata.camara.cl/)")
WIKIDATA_API = os.getenv("WIKIDATA_API", "https://www.wikidata.org/w/api.php")
COMMONS_API = os.getenv("COMMONS_API", "https://commons.wikimedia.org/w/api.php")

# Declaraciones de patrimonio (CPLT + Contraloría, CC BY 4.0)
INFOPROBIDAD_URL = os.getenv("INFOPROBIDAD_URL", "https://www.infoprobidad.cl")

# Gastos operacionales desde las fichas de camara.cl (app/gastos_camara.py). Cloudflare bloquea hoy los accesos
# automáticos: el scraper se identifica y no intenta saltarse esa protección.
CAMARA_WEB_URL = os.getenv("CAMARA_WEB_URL", "https://www.camara.cl")
GASTOS_USER_AGENT = os.getenv("GASTOS_USER_AGENT", "VotaInformado/3.0 (gastos de transparencia; https://opendata.camara.cl/)")
GASTOS_PAUSA_SEGUNDOS = float(os.getenv("GASTOS_PAUSA_SEGUNDOS", "2"))

# Noticias de prensa oficial (app/noticias.py): Centro de Prensa de la Cámara (WordPress en camara.cl/cms).
# Igual que los gastos, está detrás de Cloudflare: el lector se identifica y no intenta saltarse un bloqueo.
NOTICIAS_USER_AGENT = os.getenv("NOTICIAS_USER_AGENT", "VotaInformado/3.0 (noticias de prensa oficial; https://opendata.camara.cl/)")
NOTICIAS_DIAS = int(os.getenv("NOTICIAS_DIAS", "7"))              # cuántos días hacia atrás revisa cada corrida
NOTICIAS_PAUSA_SEGUNDOS = float(os.getenv("NOTICIAS_PAUSA_SEGUNDOS", "2"))
# Resúmenes con Claude: opcionales. Sin ANTHROPIC_API_KEY se muestra la bajada que escribe la propia Cámara.
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY")
NOTICIAS_MODELO = os.getenv("NOTICIAS_MODELO", "claude-opus-5-5")
# Prensa general (no oficial) con la búsqueda web de Claude; requiere ANTHROPIC_API_KEY. Cada corrida busca a
# PRENSA_POR_CORRIDA diputados (los que llevan más tiempo sin buscar), con notas de los últimos PRENSA_DIAS días.
PRENSA_POR_CORRIDA = int(os.getenv("PRENSA_POR_CORRIDA", "10"))
PRENSA_DIAS = int(os.getenv("PRENSA_DIAS", "14"))
PRENSA_BUSQUEDAS_MAX = int(os.getenv("PRENSA_BUSQUEDAS_MAX", "3"))   # búsquedas web por diputado
