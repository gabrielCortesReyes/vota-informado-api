"""Rankings de participación ciudadana de los diputados: mejor y peor nota, y más y menos comentados.

- Nota: aparecen todos los diputados con al menos una calificación, ordenados por su nota ajustada: un
  promedio bayesiano que acerca al promedio general a quien tiene pocas notas (con una sola nota 5 ya no se
  queda primero). Solo cuentan cuentas activas creadas hace más de 24 horas.
- Comentarios: aparecen todos los diputados con al menos un comentario visible (ni borrado ni oculto por
  moderación), ordenados por personas distintas que comentaron y luego por número de comentarios, para
  que una sola cuenta no infle el ranking.
Sin límite de filas: entran todos los diputados en ejercicio que cumplan eso.
"""
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Comment, Parliamentarian, Rating, User
from app.schemas import RankingComentariosItem, RankingComentariosOut, RankingNotaItem, RankingNotaOut

router = APIRouter(prefix="/ranking", tags=["Ranking"])

# Peso del promedio general en la nota ajustada: equivale a sumar estas notas "promedio" a cada diputado
PESO_PROMEDIO_GENERAL = 5
# Una cuenta recién creada califica, pero su nota no cuenta en el ranking hasta pasado este tiempo
ANTIGUEDAD_MINIMA = timedelta(hours=24)

Camara = Optional[Literal["diputado", "senador"]]  # compatibilidad: con "senador" la lista sale vacía


def _diputados(db: Session, partido_id: Optional[int], distrito: Optional[int]) -> dict[int, Parliamentarian]:
    q = (db.query(Parliamentarian).options(joinedload(Parliamentarian.party))
         .filter(Parliamentarian.chamber == "diputado", Parliamentarian.current.is_(True)))
    if partido_id:
        q = q.filter(Parliamentarian.party_id == partido_id)
    if distrito:
        q = q.filter(Parliamentarian.district == str(distrito))
    return {p.id: p for p in q.all()}


def _nombre(p: Parliamentarian) -> tuple:
    return (p.last_name or "", p.second_last_name or "", p.first_name or "")


@router.get("/calificaciones", response_model=RankingNotaOut,
            summary="Diputados con al menos una calificación, por promedio (desc: mejor evaluados; asc: peor)")
def ranking_calificaciones(orden: Literal["desc", "asc"] = "desc", partido_id: Optional[int] = None,
                           distrito: Optional[int] = None, camara: Camara = None, db: Session = Depends(get_db)):
    if camara == "senador":  # el ranking es solo de diputados (la app publicada aún puede pedir senadores)
        return RankingNotaOut(items=[])
    dip = _diputados(db, partido_id, distrito)
    filas = [(pid, n, s) for pid, n, s in _notas_validas(db) if pid in dip]
    total = sum(n for _, n, _ in filas)
    general = sum(s for _, _, s in filas) / total if total else None
    m = PESO_PROMEDIO_GENERAL
    items = [(round((m * general + s) / (m + n), 2), round(s / n, 2), n, dip[pid]) for pid, n, s in filas]
    signo = -1 if orden == "desc" else 1
    items.sort(key=lambda x: (signo * x[0], -x[2], _nombre(x[3])))
    return RankingNotaOut(promedio_general=round(general, 2) if general is not None else None, items=[
        RankingNotaItem(posicion=i + 1, parlamentario=p, promedio=prom, cantidad=n, nota_ajustada=ajustada)
        for i, (ajustada, prom, n, p) in enumerate(items)])


def _notas_validas(db: Session) -> list[tuple[int, int, int]]:
    """(parlamentario, cantidad, suma) de notas de cuentas activas con más de ANTIGUEDAD_MINIMA."""
    limite = datetime.now(timezone.utc).replace(tzinfo=None) - ANTIGUEDAD_MINIMA
    return (db.query(Rating.parliamentarian_id, func.count(Rating.id), func.sum(Rating.score))
            .join(User, User.id == Rating.user_id)
            .filter(User.enabled.is_(True), User.deleted_at.is_(None), User.created_at <= limite)
            .group_by(Rating.parliamentarian_id).all())


@router.get("/comentarios", response_model=RankingComentariosOut,
            summary="Diputados con al menos un comentario (desc: más comentados; asc: menos comentados)")
def ranking_comentarios(orden: Literal["desc", "asc"] = "desc", partido_id: Optional[int] = None,
                        distrito: Optional[int] = None,
                        desde: Optional[date] = Query(None, description="Solo comentarios desde esta fecha"),
                        camara: Camara = None, db: Session = Depends(get_db)):
    if camara == "senador":
        return RankingComentariosOut(items=[])
    dip = _diputados(db, partido_id, distrito)
    q = (db.query(Comment.parliamentarian_id, func.count(func.distinct(Comment.user_id)), func.count(Comment.id))
         .filter(Comment.deleted_at.is_(None), Comment.hidden.is_(False)))
    if desde:
        q = q.filter(Comment.created_at >= datetime.combine(desde, datetime.min.time()))
    filas = [((personas, n), dip[pid]) for pid, personas, n in q.group_by(Comment.parliamentarian_id).all()
             if pid in dip and n > 0]
    signo = -1 if orden == "desc" else 1
    filas.sort(key=lambda f: (signo * f[0][0], signo * f[0][1], _nombre(f[1])))
    return RankingComentariosOut(items=[
        RankingComentariosItem(posicion=i + 1, parlamentario=p, personas=personas, comentarios=n)
        for i, ((personas, n), p) in enumerate(filas)])
