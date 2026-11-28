"""Títulos en lenguaje simple de los proyectos (app/data/titulos_simples.json: {boletín: título}).

Escritos a partir del nombre oficial de cada proyecto de 2025 y 2026 que no tiene resumen, en una
frase corta y sin referencias legales («Multas más altas por manejar sin licencia»). Se agregan como
`TituloSimple` donde la API entrega proyectos; el nombre oficial (`Nombre`) no cambia.
"""
import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Optional

ARCHIVO = Path(__file__).parent / "data" / "titulos_simples.json"


@lru_cache
def titulos() -> dict[str, str]:
    try:
        return json.loads(ARCHIVO.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def titulo_simple(boletin: Any) -> Optional[str]:
    return titulos().get(str(boletin or "").strip()) if boletin else None


def con_titulo(item: Any) -> Any:
    """Copia del proyecto (formato de la Cámara) con `TituloSimple`, si hay uno."""
    if not isinstance(item, dict):
        return item
    t = titulo_simple(item.get("NumeroBoletin"))
    return {**item, "TituloSimple": t} if t else item


def con_titulos(lista: Any) -> Any:
    if isinstance(lista, dict):  # la Cámara devuelve un objeto suelto cuando hay uno solo
        return con_titulo(lista)
    return [con_titulo(x) for x in lista] if isinstance(lista, list) else lista
