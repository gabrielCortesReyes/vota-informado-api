"""Noticias en que aparece cada diputado: prensa oficial y prensa general rotulada (ver app/noticias.py)."""
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Noticia, NoticiaParlamentario, Parliamentarian
from app.noticias import EMISOR, FUENTE

router = APIRouter(tags=["Noticias"])

AVISO_IA = "Resumen escrito con IA a partir de la nota; revisa la fuente."
AVISO_PRENSA = ("Las notas de prensa no son fuente oficial: vienen de los medios que las publican. "
                "Revisa la nota original.")


class NoticiaOut(BaseModel):
    id: int
    titulo: str
    url: str
    emisor: str
    oficial: bool = Field(description="True: prensa institucional (Cámara); False: prensa general, no es fuente oficial")
    publicada_at: datetime
    resumen: Optional[str] = None
    resumen_ia: bool = Field(description="True si el resumen lo escribió una IA; False si es la bajada oficial")
    rol: Optional[str] = Field(None, description="Lo que la nota dice que hizo, dijo o votó este diputado")


class NoticiasOut(BaseModel):
    parliamentarian_id: int
    fuente: str
    aviso_ia: str
    aviso_prensa: str
    total: int
    items: list[NoticiaOut]


def _rol(rol: Optional[str], resumen: Optional[str]) -> Optional[str]:
    """Sin la cita si repite el resumen (pasa cuando la bajada misma nombra al diputado)."""
    if rol and resumen:
        a, b = rol.rstrip("…"), resumen.rstrip("…")
        k = min(len(a), len(b), 120)
        if k >= 40 and a[:k] == b[:k]:
            return None
    return rol


@router.get("/parlamentarios/{parl_id}/noticias", response_model=NoticiasOut,
            summary="Noticias que nombran al diputado: prensa oficial de la Cámara y prensa general (no oficial)")
def ver_noticias(parl_id: int, limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db)):
    if not db.get(Parliamentarian, parl_id):
        raise HTTPException(status_code=404, detail="Parlamentario no encontrado")
    q = (db.query(Noticia, NoticiaParlamentario.rol).join(NoticiaParlamentario)
         .filter(NoticiaParlamentario.parliamentarian_id == parl_id))
    filas = q.order_by(Noticia.publicada_at.desc(), Noticia.id.desc()).offset(offset).limit(limit).all()
    return NoticiasOut(
        parliamentarian_id=parl_id, fuente=f"Centro de Prensa, {EMISOR}, y medios de comunicación", aviso_ia=AVISO_IA,
        aviso_prensa=AVISO_PRENSA, total=q.count(),
        items=[NoticiaOut(id=n.id, titulo=n.titulo, url=n.url, oficial=n.fuente == FUENTE,
                          emisor=n.emisor or (EMISOR if n.fuente == FUENTE else "Prensa"), publicada_at=n.publicada_at,
                          resumen=n.resumen, resumen_ia=n.resumen_ia, rol=_rol(rol, n.resumen)) for n, rol in filas])
