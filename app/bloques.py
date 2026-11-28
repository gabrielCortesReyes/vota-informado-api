"""Oficialismo u oposición, por partido (app/data/bloques.json: criterio, fecha y fuentes)."""
import json
from functools import lru_cache
from pathlib import Path
from typing import Optional

ARCHIVO = Path(__file__).parent / "data" / "bloques.json"


@lru_cache
def datos() -> dict:
    return json.loads(ARCHIVO.read_text())


def bloque_de(alias: Optional[str]) -> Optional[str]:
    return datos()["partidos"].get(alias or "")


from fastapi import APIRouter  # noqa: E402

router = APIRouter(tags=["Parlamentarios"])


@router.get("/bloques", summary="Criterio, fecha y fuentes de la clasificación oficialismo / oposición por partido")
def bloques() -> dict:
    return datos()
