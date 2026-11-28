"""Sanciones escalonadas (aviso, suspensión, baja) con una apelación, y cuentas oficiales de parlamentarios.

- Aviso: queda registrado y la persona lo ve en su cuenta.
- Suspensión: por N días no puede publicar (comentar, responder, calificar, opinar). Puede apelar una vez.
- Baja: la cuenta queda deshabilitada (no puede ingresar).
- Cuenta oficial: un parlamentario o su equipo la pide desde la app y un admin la verifica a mano
  (por ejemplo, con un correo desde @camara.cl o @senado.cl). Sus comentarios llevan el sello «oficial».
"""
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session, joinedload

from app.database import get_db
from app.models import Parliamentarian, Sancion, SolicitudOficial, User
from app.security import admin_user, current_user

router = APIRouter(tags=["Usuario"])
admin_router = APIRouter(prefix="/admin", tags=["Administración"], dependencies=[Depends(admin_user)])

TipoSancion = Literal["aviso", "suspension", "baja"]


def _ahora() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class SancionIn(BaseModel):
    tipo: TipoSancion
    motivo: str = Field(min_length=3, max_length=300)
    dias: int = Field(7, ge=1, le=365, description="Solo suspensión")


class SancionOut(BaseModel):
    id: int
    user_id: int
    usuario: str
    tipo: TipoSancion
    motivo: str
    hasta: Optional[datetime] = None
    apelacion: Optional[str] = None
    apelacion_estado: Optional[str] = None
    created_at: datetime


class ApelacionIn(BaseModel):
    texto: str = Field(min_length=10, max_length=2000)


class DecisionApelacionIn(BaseModel):
    aceptar: bool


class SolicitudOficialIn(BaseModel):
    parliamentarian_id: int
    mensaje: Optional[str] = Field(None, max_length=1000, description="Cómo verificar: correo institucional, cargo…")


class SolicitudOficialOut(BaseModel):
    id: int
    user_id: int
    usuario: str
    email: Optional[str] = None
    parliamentarian_id: int
    parlamentario: str
    mensaje: Optional[str] = None
    estado: str
    created_at: datetime


class DecisionSolicitudIn(BaseModel):
    aprobar: bool


def _sancion_out(s: Sancion) -> SancionOut:
    return SancionOut(id=s.id, user_id=s.user_id, usuario=s.user.display_name, tipo=s.tipo, motivo=s.motivo,
                      hasta=s.hasta, apelacion=s.apelacion, apelacion_estado=s.apelacion_estado,
                      created_at=s.created_at)


def _solicitud_out(s: SolicitudOficial) -> SolicitudOficialOut:
    return SolicitudOficialOut(id=s.id, user_id=s.user_id, usuario=s.user.display_name, email=s.user.email,
                               parliamentarian_id=s.parliamentarian_id, parlamentario=s.parliamentarian.full_name,
                               mensaje=s.mensaje, estado=s.estado, created_at=s.created_at)


# --- La persona -------------------------------------------------------------------------

@router.get("/user/me/sanciones", response_model=list[SancionOut], summary="Mis avisos y suspensiones")
def mis_sanciones(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = (db.query(Sancion).options(joinedload(Sancion.user)).filter(Sancion.user_id == user.id)
            .order_by(Sancion.created_at.desc(), Sancion.id.desc()).all())
    return [_sancion_out(s) for s in rows]


@router.post("/user/me/sanciones/{sancion_id}/apelar", response_model=SancionOut,
             summary="Apelar una sanción (una sola vez)")
def apelar(sancion_id: int, body: ApelacionIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    s = db.get(Sancion, sancion_id)
    if not s or s.user_id != user.id:
        raise HTTPException(status_code=404, detail="Sanción no encontrada")
    if s.apelacion:
        raise HTTPException(status_code=409, detail="Ya apelaste esta sanción")
    s.apelacion, s.apelacion_estado = body.texto.strip(), "pendiente"
    db.commit()
    db.refresh(s)
    return _sancion_out(s)


@router.post("/user/me/solicitud-oficial", response_model=SolicitudOficialOut, status_code=201,
             summary="Pedir que mi cuenta sea la oficial de un parlamentario (la verifica un admin)")
def pedir_oficial(body: SolicitudOficialIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if not db.get(Parliamentarian, body.parliamentarian_id):
        raise HTTPException(status_code=404, detail="Parlamentario no encontrado")
    if db.query(SolicitudOficial).filter_by(user_id=user.id, estado="pendiente").first():
        raise HTTPException(status_code=409, detail="Ya tienes una solicitud pendiente")
    s = SolicitudOficial(user_id=user.id, parliamentarian_id=body.parliamentarian_id,
                         mensaje=(body.mensaje or "").strip() or None)
    db.add(s)
    db.commit()
    db.refresh(s)
    return _solicitud_out(s)


# --- Admin --------------------------------------------------------------------------------

@admin_router.post("/usuarios/{user_id}/sanciones", response_model=SancionOut, status_code=201,
                   summary="Avisar, suspender por N días o dar de baja una cuenta")
def sancionar(user_id: int, body: SancionIn, admin: User = Depends(admin_user), db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u or u.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    if u.id == admin.id:
        raise HTTPException(status_code=422, detail="No puedes sancionarte a ti mismo")
    s = Sancion(user_id=u.id, tipo=body.tipo, motivo=body.motivo.strip())
    if body.tipo == "suspension":
        s.hasta = _ahora() + timedelta(days=body.dias)
        u.suspended_until, u.suspension_reason = s.hasta, s.motivo
    elif body.tipo == "baja":
        u.enabled = False
    db.add(s)
    db.commit()
    db.refresh(s)
    return _sancion_out(s)


@admin_router.get("/apelaciones", response_model=list[SancionOut], summary="Apelaciones pendientes")
def apelaciones(limit: int = Query(100, le=500), db: Session = Depends(get_db)):
    rows = (db.query(Sancion).options(joinedload(Sancion.user)).filter(Sancion.apelacion_estado == "pendiente")
            .order_by(Sancion.created_at).limit(limit).all())
    return [_sancion_out(s) for s in rows]


@admin_router.patch("/sanciones/{sancion_id}", response_model=SancionOut,
                    summary="Aceptar (levanta la sanción) o rechazar una apelación")
def decidir_apelacion(sancion_id: int, body: DecisionApelacionIn, db: Session = Depends(get_db)):
    s = db.get(Sancion, sancion_id)
    if not s or s.apelacion_estado != "pendiente":
        raise HTTPException(status_code=404, detail="No hay una apelación pendiente con ese id")
    s.apelacion_estado = "aceptada" if body.aceptar else "rechazada"
    if body.aceptar:
        if s.tipo == "suspension" and s.user.suspended_until == s.hasta:
            s.user.suspended_until, s.user.suspension_reason = None, None
        elif s.tipo == "baja":
            s.user.enabled = True
    db.commit()
    db.refresh(s)
    return _sancion_out(s)


@admin_router.get("/solicitudes-oficiales", response_model=list[SolicitudOficialOut],
                  summary="Solicitudes de cuenta oficial pendientes")
def solicitudes_oficiales(db: Session = Depends(get_db)):
    rows = (db.query(SolicitudOficial).options(joinedload(SolicitudOficial.user), joinedload(SolicitudOficial.parliamentarian))
            .filter(SolicitudOficial.estado == "pendiente").order_by(SolicitudOficial.created_at).all())
    return [_solicitud_out(s) for s in rows]


@admin_router.patch("/solicitudes-oficiales/{solicitud_id}", response_model=SolicitudOficialOut,
                    summary="Aprobar (la cuenta pasa a ser oficial) o rechazar")
def decidir_solicitud(solicitud_id: int, body: DecisionSolicitudIn, db: Session = Depends(get_db)):
    s = db.get(SolicitudOficial, solicitud_id)
    if not s or s.estado != "pendiente":
        raise HTTPException(status_code=404, detail="No hay una solicitud pendiente con ese id")
    s.estado = "aprobada" if body.aprobar else "rechazada"
    if body.aprobar:
        s.user.official_parliamentarian_id = s.parliamentarian_id
    db.commit()
    db.refresh(s)
    return _solicitud_out(s)


@admin_router.delete("/usuarios/{user_id}/oficial", status_code=204, summary="Quitar el sello de cuenta oficial")
def quitar_oficial(user_id: int, db: Session = Depends(get_db)):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(status_code=404, detail="Usuario no encontrado")
    u.official_parliamentarian_id = None
    db.commit()
    return Response(status_code=204)
