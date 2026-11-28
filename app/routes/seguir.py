"""Seguir proyectos de ley: la persona marca los que le interesan y ve sus novedades (nuevas votaciones
en Sala desde la última vez que revisó). Sin avisos push: la app muestra las novedades al abrirse.
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.camara.client import consultar_o_404
from app.database import get_db
from app.models import ProyectoLey, ProyectoResumen, Seguimiento, User
from app.proyectos import _votaciones_del_anno, boletin_de
from app.routes.opinion import _boletin
from app.security import current_user
from app.titulos import titulo_simple

router = APIRouter(tags=["Seguir proyectos"])
WS = "WSLegislativo"
MAXIMO_SEGUIDOS = 200


class SiguiendoOut(BaseModel):
    boletin: str
    siguiendo: bool


class UltimaVotacion(BaseModel):
    id: int
    fecha: Optional[datetime] = None
    resultado: Optional[str] = None
    si: int = 0
    no: int = 0


class Seguido(BaseModel):
    boletin: str
    titulo: str = Field(description="Frase en simple, título simple o nombre oficial, en ese orden")
    nombre: Optional[str] = Field(None, description="Nombre oficial, si está guardado")
    desde: datetime
    votaciones_nuevas: int = Field(description="Votaciones en Sala desde la última revisión (o desde que lo sigue)")
    ultima_votacion: Optional[UltimaVotacion] = None


class SeguidosOut(BaseModel):
    con_novedades: int
    proyectos: list[Seguido]


def _ahora() -> datetime:
    """Hora de Chile sin zona: la Cámara informa las fechas de votación en hora local."""
    return datetime.now(ZoneInfo("America/Santiago")).replace(tzinfo=None)


@router.get("/proyectos/{boletin}/seguir", response_model=SiguiendoOut, summary="¿Sigo este proyecto?")
def estado(boletin: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _boletin(boletin)
    return SiguiendoOut(boletin=b, siguiendo=db.query(Seguimiento).filter_by(user_id=user.id, boletin=b).first() is not None)


@router.put("/proyectos/{boletin}/seguir", response_model=SiguiendoOut, summary="Seguir un proyecto")
async def seguir(boletin: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _boletin(boletin)
    if not db.query(Seguimiento).filter_by(user_id=user.id, boletin=b).first():
        if db.query(Seguimiento).filter_by(user_id=user.id).count() >= MAXIMO_SEGUIDOS:
            raise HTTPException(status_code=422, detail=f"Puedes seguir hasta {MAXIMO_SEGUIDOS} proyectos")
        await consultar_o_404(WS, "retornarProyectoLey", "Proyecto no encontrado", prmNumeroBoletin=b)
        db.add(Seguimiento(user_id=user.id, boletin=b, visto_at=_ahora()))
        db.commit()
    return SiguiendoOut(boletin=b, siguiendo=True)


@router.delete("/proyectos/{boletin}/seguir", status_code=204, summary="Dejar de seguir un proyecto")
def dejar(boletin: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Seguimiento).filter_by(user_id=user.id, boletin=_boletin(boletin)).delete()
    db.commit()
    return Response(status_code=204)


async def _votaciones_por_boletin(boletines: set[str]) -> dict[str, list[dict]]:
    """Votaciones de Sala de este año y el anterior de los boletines pedidos (la lista anual está en caché)."""
    por: dict[str, list[dict]] = {}
    vistas: set[int] = set()
    hoy = date.today()
    for anno in (hoy.year - 1, hoy.year):
        try:
            lista = await _votaciones_del_anno(anno)
        except HTTPException:
            continue  # la Cámara no responde: se muestra sin votaciones
        for v in lista:
            b = boletin_de(v.get("Descripcion"))
            if b in boletines and isinstance(v.get("Id"), int) and v["Id"] not in vistas:
                vistas.add(v["Id"])
                por.setdefault(b, []).append(v)
    return por


def _fecha(valor) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(valor)[:19]) if valor else None
    except ValueError:
        return None


@router.get("/user/me/seguidos", response_model=SeguidosOut, tags=["Usuario"],
            summary="Proyectos que sigo, con sus votaciones nuevas desde la última revisión")
async def seguidos(user: User = Depends(current_user), db: Session = Depends(get_db)):
    filas = db.query(Seguimiento).filter_by(user_id=user.id).all()
    boletines = {f.boletin for f in filas}
    nombres = {p.boletin: p.nombre for p in db.query(ProyectoLey).filter(ProyectoLey.boletin.in_(boletines))} if boletines else {}
    frases = {r.boletin: r.en_una_frase for r in db.query(ProyectoResumen).filter(ProyectoResumen.boletin.in_(boletines))} if boletines else {}
    votaciones = await _votaciones_por_boletin(boletines)
    salida = []
    for f in filas:
        vs = sorted(votaciones.get(f.boletin, []), key=lambda v: (str(v.get("Fecha") or ""), v["Id"]))
        corte = f.visto_at or f.created_at
        nuevas = [v for v in vs if (_fecha(v.get("Fecha")) or datetime.min) > corte]
        ultima = vs[-1] if vs else None
        salida.append(Seguido(
            boletin=f.boletin, nombre=nombres.get(f.boletin), desde=f.created_at, votaciones_nuevas=len(nuevas),
            titulo=frases.get(f.boletin) or titulo_simple(f.boletin) or nombres.get(f.boletin) or f"Boletín {f.boletin}",
            ultima_votacion=UltimaVotacion(
                id=ultima["Id"], fecha=_fecha(ultima.get("Fecha")),
                resultado=(ultima.get("Resultado") or {}).get("Nombre") if isinstance(ultima.get("Resultado"), dict) else None,
                si=int(ultima.get("TotalSi") or 0), no=int(ultima.get("TotalNo") or 0)) if ultima else None))
    # con novedades primero; luego por la votación más reciente
    salida.sort(key=lambda s: (s.votaciones_nuevas == 0,
                               -(s.ultima_votacion.fecha.timestamp() if s.ultima_votacion and s.ultima_votacion.fecha else 0)))
    return SeguidosOut(con_novedades=sum(1 for s in salida if s.votaciones_nuevas), proyectos=salida)


@router.post("/user/me/seguidos/visto", status_code=204, tags=["Usuario"],
             summary="Marcar como vistas las novedades (de todos o de un boletín)")
def marcar_visto(boletin: Optional[str] = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = db.query(Seguimiento).filter_by(user_id=user.id)
    if boletin:
        q = q.filter_by(boletin=_boletin(boletin))
    q.update({"visto_at": _ahora()}, synchronize_session=False)
    db.commit()
    return Response(status_code=204)
