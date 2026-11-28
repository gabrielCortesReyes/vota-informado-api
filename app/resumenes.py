"""Carga los resúmenes en lenguaje simple escritos como archivos JSON (app/data/resumenes/<boletín>.json).

Por defecto solo agrega los que faltan, para no pisar los que un administrador haya editado con
PUT /admin/proyectos/{boletin}/resumen. Con actualizar=True reemplaza también los que cambiaron.
"""
import json
import logging
import re
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app.models import ProyectoResumen
from app.schemas import ResumenProyectoIn

logger = logging.getLogger(__name__)
CARPETA = Path(__file__).parent / "data" / "resumenes"
BOLETIN = re.compile(r"^\d{1,6}-\d{2}$")


def importar_resumenes(db: Session, carpeta: Path = CARPETA, actualizar: bool = False) -> dict:
    resultado = {"nuevos": 0, "actualizados": 0, "sin_cambios": 0, "errores": []}
    for ruta in sorted(Path(carpeta).glob("*.json")):
        boletin = ruta.stem
        try:
            if not BOLETIN.match(boletin):
                raise ValueError("el nombre del archivo no es un boletín")
            valores = ResumenProyectoIn(**json.loads(ruta.read_text(encoding="utf-8"))).model_dump()
        except Exception as e:  # un archivo malo no detiene a los demás
            resultado["errores"].append(f"{ruta.name}: {e}")
            continue
        r = db.get(ProyectoResumen, boletin)
        if r is None:
            db.add(ProyectoResumen(boletin=boletin, actualizado_at=datetime.now(), **valores))
            resultado["nuevos"] += 1
        elif actualizar and any(getattr(r, k) != v for k, v in valores.items()):
            for k, v in valores.items():
                setattr(r, k, v)
            r.actualizado_at = datetime.now()
            resultado["actualizados"] += 1
        else:
            resultado["sin_cambios"] += 1
    db.commit()
    if resultado["errores"]:
        logger.warning(f"Resúmenes con errores: {resultado['errores']}")
    return resultado
