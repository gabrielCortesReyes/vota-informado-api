"""Filtro previo de comentarios, antes de publicarlos.

- Datos personales y enlaces: se rechazan (422) con un mensaje que dice qué quitar. Protege a terceros
  (RUT, teléfonos, correos) y frena el spam con enlaces.
- Insultos: el comentario se guarda «en revisión», visible solo para su autor hasta que un admin lo apruebe.
  La lista es corta a propósito: criticar la gestión de un diputado es legítimo, insultarlo no.
"""
import re
import unicodedata
from typing import Optional

_ENLACE = re.compile(r"(https?://|www\.)\S+|\b[\w-]+\.(com|cl|net|org|ly|io|me|info|xyz)(/\S*)?\b", re.I)
_CORREO = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
# RUT con o sin puntos y con guion: 12.345.678-5, 12345678-K
_RUT = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b")
# Teléfono chileno: +56 9 1234 5678, 912345678, 2 2345 6789 (9 dígitos, con o sin espacios)
_TELEFONO = re.compile(r"(\+?56[\s-]?)?\b[29][\s-]?\d{4}[\s-]?\d{4}\b")

# Raíces de insultos y descalificaciones personales frecuentes en Chile (sin tildes, en minúscula)
_INSULTOS = (
    "weon", "hueon", "huevon", "aweonao", "ahueonao", "conchetumare", "conchatumadre", "ctm", "csm",
    "chucha tu madre", "culiao", "culiado", "maricon", "puta", "hijo de puta", "hdp", "mierda",
    "imbecil", "idiota", "subnormal", "retrasado", "mongolico", "tonto culiao", "perkin", "sapo culiao",
    "pendejo", "cabron", "muerete", "ojala te mueras", "te voy a matar", "hay que matar",
)
_INSULTO = re.compile(r"\b(" + "|".join(re.escape(i) for i in _INSULTOS) + r")\w*\b")


def _normalizar(texto: str) -> str:
    sin_tildes = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"(.)\1+", r"\1", sin_tildes.lower())  # «weoooon» → «weon» (la lista no tiene letras dobles)


def dato_prohibido(texto: str) -> Optional[str]:
    """Mensaje para la persona si el texto trae enlaces o datos personales; None si no."""
    if _CORREO.search(texto):
        return "No publiques correos electrónicos en los comentarios"
    if _ENLACE.search(texto):
        return "Quita los enlaces del comentario"
    if _RUT.search(texto):
        return "No publiques RUT en los comentarios"
    if _TELEFONO.search(texto):
        return "No publiques números de teléfono en los comentarios"
    return None


def requiere_revision(texto: str) -> bool:
    """True si el texto trae insultos o amenazas: se publica solo tras revisión."""
    return bool(_INSULTO.search(_normalizar(texto)))
