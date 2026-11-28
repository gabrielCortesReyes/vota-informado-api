"""Temas de los proyectos según la comisión a la que entraron (el sufijo del boletín: 18576-06 → 06).

La Cámara dejó de asignar materias a los proyectos nuevos (desde ~2020 `Materias` viene vacío), así que
las «materias» casi no tenían proyectos. El sufijo del boletín sí viene siempre: es la comisión de
ingreso, y sirve como tema. Los temas se guardan como materias con id TEMA_BASE + código, para que
funcionen igual en categorías, «mis materias», materias del diputado y de cada votación.

Solo se usan los códigos cuyo tema se comprobó con los proyectos de 2025 y 2026; los demás quedan sin tema.
"""
import re
from typing import Optional

from sqlalchemy.orm import Session

from app.models import Materia, ProyectoLey, ProyectoMateria

TEMA_BASE = 9_000_000  # muy por sobre los Id de materias de la Cámara (~22.000)

TEMAS: dict[int, str] = {
    1: "Agricultura y mundo rural",
    2: "Defensa",
    3: "Economía y consumidores",
    4: "Educación",
    5: "Hacienda e impuestos",
    6: "Gobierno interior y regiones",
    7: "Constitución y justicia",
    8: "Minería y energía",
    9: "Obras públicas",
    10: "Relaciones exteriores",
    11: "Salud",
    12: "Medio ambiente",
    13: "Trabajo y pensiones",
    14: "Vivienda y ciudad",
    15: "Transporte y telecomunicaciones",
    16: "Funcionamiento del Congreso",
    17: "Derechos humanos y pueblos originarios",
    18: "Familia e infancia",
    19: "Ciencia y tecnología",
    21: "Pesca y mar",
    22: "Emergencias y bomberos",
    24: "Cultura y patrimonio",
    25: "Seguridad ciudadana",
    27: "Zonas extremas",
    29: "Deportes",
    31: "Desarrollo social",
    33: "Recursos hídricos",
    34: "Mujeres y equidad de género",
    35: "Personas mayores y discapacidad",
    36: "Familia e infancia",
    37: "Cultura y patrimonio",
}

_SUFIJO = re.compile(r"-(\d{1,2})\s*$")


def es_tema(materia_id: int) -> bool:
    return materia_id >= TEMA_BASE


def solo_temas(materias: list) -> list:
    """De las materias de un proyecto, sus temas (si tiene); si no, las de la Cámara."""
    temas = [m for m in materias if es_tema(m.id)]
    return temas or list(materias)


def tema_id(boletin: str) -> Optional[int]:
    """Id de la materia-tema de un boletín, o None si el código no tiene tema."""
    m = _SUFIJO.search(str(boletin or ""))
    if not m:
        return None
    codigo = int(m.group(1))
    if codigo not in TEMAS:
        return None
    # códigos con el mismo tema comparten id (36 → 18, 37 → 24)
    primero = min(c for c, n in TEMAS.items() if n == TEMAS[codigo])
    return TEMA_BASE + primero


def materia_tema(db: Session, boletin: str, cache: dict[int, Materia] | None = None) -> Optional[Materia]:
    tid = tema_id(boletin)
    if tid is None:
        return None
    cache = {} if cache is None else cache
    m = cache.get(tid) or db.get(Materia, tid)
    nombre = TEMAS[tid - TEMA_BASE]
    if m is None:
        m = Materia(id=tid, nombre=nombre)
        db.add(m)
        db.flush()
    elif m.nombre != nombre:
        m.nombre = nombre
    cache[tid] = m
    return m


def asignar_temas(db: Session) -> int:
    """Agrega su tema a los proyectos que aún no lo tienen. Devuelve cuántos se asignaron."""
    con_tema = {pid for (pid,) in db.query(ProyectoMateria.proyecto_id).filter(ProyectoMateria.materia_id >= TEMA_BASE)}
    cache: dict[int, Materia] = {}
    n = 0
    for pid, boletin in db.query(ProyectoLey.id, ProyectoLey.boletin):
        if pid in con_tema:
            continue
        m = materia_tema(db, boletin, cache)
        if m:
            db.add(ProyectoMateria(proyecto_id=pid, materia_id=m.id))
            n += 1
    db.commit()
    return n
