"""Opinión ciudadana sobre las leyes: postura en cada proyecto, comentarios en proyectos y votaciones,
y «tú vs. tu diputado» (cuánto coincide tu postura con cómo votaron los diputados de tu distrito).

- Postura: «¿Estás a favor?» a_favor / en_contra / no_se, una por cuenta y boletín.
- Resultados: siempre el total; los conteos y porcentajes solo desde MINIMO_RESULTADOS respuestas
  (con 3 personas un 67 % engaña). Son opiniones de usuarios, no una muestra representativa.
- Coincidencia: tu postura se compara con el voto de cada diputado en la votación de referencia del
  proyecto: la última votación en general en Sala o, si no hay, la última votación del proyecto.
"""
import asyncio
import re
from datetime import datetime
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.camara.client import consultar, consultar_o_404
from app.database import get_db
from app.distritos import diputados_del_distrito
from app.models import Comment, Postura, User, UserPreferences
from app.routes.parlamentarios import OrdenComentarios, _optional_user, crear_comentario, listar_comentarios
from app.schemas import CommentIn, CommentOut, ParliamentarianOut
from app.security import current_user, limiter

router = APIRouter(tags=["Opinión ciudadana"])
WS = "WSLegislativo"

MINIMO_RESULTADOS = 30
POSTURAS_COMPARADAS = 40  # las más recientes de la persona, para no consultar cientos de votaciones
BOLETIN = re.compile(r"^\d{1,6}-\d{1,2}$")

Valor = Literal["a_favor", "en_contra", "no_se"]


class PosturaIn(BaseModel):
    valor: Valor


class PosturaOut(BaseModel):
    boletin: str
    valor: Optional[Valor] = Field(None, description="null si aún no respondes")
    updated_at: Optional[datetime] = None


class ResultadosPostura(BaseModel):
    boletin: str
    distrito: Optional[int] = Field(None, description="Si se pidió: solo quienes viven en ese distrito")
    total: int
    minimo: int = MINIMO_RESULTADOS
    suficientes: bool = Field(description="false: aún no se muestran conteos ni porcentajes")
    a_favor: Optional[int] = None
    en_contra: Optional[int] = None
    no_se: Optional[int] = None
    porcentaje_a_favor: Optional[float] = Field(None, description="Sobre quienes dijeron a favor o en contra")
    aviso: str = "Opinión de usuarios de Vota Informado, no una encuesta representativa."


class ProyectoComparado(BaseModel):
    boletin: str
    mi_postura: Valor
    votacion_id: Optional[int] = None
    voto: Optional[str] = Field(None, description="a_favor | en_contra | otro (abstención, pareo…) | null si no votó")
    coincide: Optional[bool] = None


class CoincidenciaDiputado(BaseModel):
    diputado: ParliamentarianOut
    comparados: int = Field(description="Proyectos donde tú y el diputado tomaron posición (a favor o en contra)")
    coinciden: int
    porcentaje: Optional[float] = None
    proyectos: list[ProyectoComparado]


class CoincidenciaOut(BaseModel):
    distrito: int
    posturas: int = Field(description="Tus posturas a favor o en contra consideradas")
    diputados: list[CoincidenciaDiputado]


def _boletin(boletin: str) -> str:
    b = boletin.strip()
    if not BOLETIN.match(b):
        raise HTTPException(status_code=422, detail="Boletín inválido (ejemplo: 18224-18)")
    return b


async def _proyecto_existe(boletin: str) -> None:
    await consultar_o_404(WS, "retornarProyectoLey", "Proyecto no encontrado", prmNumeroBoletin=boletin)


# --- Postura -----------------------------------------------------------------------

@router.put("/proyectos/{boletin}/postura", response_model=PosturaOut, summary="¿Estás a favor? (volver a responder la reemplaza)")
@limiter.limit("30/minute")
async def responder_postura(body: PosturaIn, request: Request, boletin: str = Path(..., examples=["18224-18"]),
                            user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _boletin(boletin)
    await _proyecto_existe(b)
    p = db.query(Postura).filter_by(user_id=user.id, boletin=b).first()
    if p:
        p.valor = body.valor
    else:
        p = Postura(user_id=user.id, boletin=b, valor=body.valor)
        db.add(p)
    db.commit()
    db.refresh(p)
    return PosturaOut(boletin=b, valor=p.valor, updated_at=p.updated_at or p.created_at)


@router.get("/proyectos/{boletin}/postura", response_model=PosturaOut, summary="Mi postura en un proyecto")
def mi_postura(boletin: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    b = _boletin(boletin)
    p = db.query(Postura).filter_by(user_id=user.id, boletin=b).first()
    return PosturaOut(boletin=b, valor=p.valor if p else None, updated_at=(p.updated_at or p.created_at) if p else None)


@router.delete("/proyectos/{boletin}/postura", status_code=204, summary="Borrar mi postura")
def borrar_postura(boletin: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(Postura).filter_by(user_id=user.id, boletin=_boletin(boletin)).delete()
    db.commit()
    return Response(status_code=204)


@router.get("/proyectos/{boletin}/postura/resultados", response_model=ResultadosPostura,
            summary="Resultados de «¿Estás a favor?» (conteos solo desde el mínimo de respuestas)")
def resultados_postura(boletin: str, distrito: Optional[int] = Query(None, ge=1, le=28),
                       db: Session = Depends(get_db)):
    b = _boletin(boletin)
    q = (db.query(Postura.valor, func.count()).join(User, User.id == Postura.user_id)
         .filter(Postura.boletin == b, User.enabled.is_(True), User.deleted_at.is_(None)))
    if distrito is not None:
        q = q.join(UserPreferences, UserPreferences.user_id == Postura.user_id).filter(UserPreferences.district == distrito)
    conteo = {v: n for v, n in q.group_by(Postura.valor).all()}
    total = sum(conteo.values())
    out = ResultadosPostura(boletin=b, distrito=distrito, total=total, suficientes=total >= MINIMO_RESULTADOS)
    if out.suficientes:
        si, no = conteo.get("a_favor", 0), conteo.get("en_contra", 0)
        out.a_favor, out.en_contra, out.no_se = si, no, conteo.get("no_se", 0)
        out.porcentaje_a_favor = round(100 * si / (si + no), 1) if si + no else None
    return out


# --- Comentarios en proyectos y votaciones -------------------------------------------

@router.get("/proyectos/{boletin}/comentarios", response_model=list[CommentOut], tags=["Comentarios"])
def comentarios_proyecto(boletin: str, limit: int = Query(50, le=200), offset: int = 0,
                         orden: OrdenComentarios = "recientes",
                         db: Session = Depends(get_db), viewer: Optional[User] = Depends(_optional_user)):
    return listar_comentarios(db, Comment.boletin == _boletin(boletin), viewer, limit, offset, orden)


@router.post("/proyectos/{boletin}/comentarios", response_model=CommentOut, status_code=201, tags=["Comentarios"])
@limiter.limit("10/minute")
async def comentar_proyecto(boletin: str, body: CommentIn, request: Request, user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    b = _boletin(boletin)
    await _proyecto_existe(b)
    return crear_comentario(db, user, body.text, boletin=b)


@router.get("/votaciones/{votacion_id}/comentarios", response_model=list[CommentOut], tags=["Comentarios"])
def comentarios_votacion(votacion_id: int, limit: int = Query(50, le=200), offset: int = 0,
                         orden: OrdenComentarios = "recientes",
                         db: Session = Depends(get_db), viewer: Optional[User] = Depends(_optional_user)):
    return listar_comentarios(db, Comment.votacion_id == votacion_id, viewer, limit, offset, orden)


@router.post("/votaciones/{votacion_id}/comentarios", response_model=CommentOut, status_code=201, tags=["Comentarios"])
@limiter.limit("10/minute")
async def comentar_votacion(votacion_id: int, body: CommentIn, request: Request, user: User = Depends(current_user),
                            db: Session = Depends(get_db)):
    await consultar_o_404(WS, "retornarVotacionDetalle", "Votación no encontrada", prmVotacionId=votacion_id)
    return crear_comentario(db, user, body.text, votacion_id=votacion_id)


# --- Tú vs. tu diputado ---------------------------------------------------------------

def _lista(x) -> list:
    return x if isinstance(x, list) else ([x] if isinstance(x, dict) else [])


def _nombre(x) -> str:
    return str((x or {}).get("Nombre") or "") if isinstance(x, dict) else str(x or "")


def _opcion(voto: dict) -> str:
    nombre = _nombre(voto.get("OpcionVoto")).lower()
    if nombre.startswith("afirmativo"):
        return "a_favor"
    if nombre.startswith("en contra"):
        return "en_contra"
    return "otro"


async def voto_de_referencia(boletin: str) -> Optional[tuple[int, dict[int, str]]]:
    """(id de la votación, {Id Cámara del diputado: a_favor | en_contra | otro}) o None si no hay votaciones."""
    proyecto = await consultar(WS, "retornarVotacionesXProyectoLey", prmNumeroBoletin=boletin)
    votaciones = [v for v in _lista((proyecto or {}).get("Votaciones")) if isinstance(v, dict) and v.get("Id")]
    if not votaciones:
        return None
    generales = [v for v in votaciones if "general" in _nombre(v.get("TipoVotacionProyectoLey")).lower()]
    elegida = max(generales or votaciones, key=lambda v: (str(v.get("Fecha") or ""), int(v["Id"])))
    detalle = await consultar(WS, "retornarVotacionDetalle", prmVotacionId=int(elegida["Id"]))
    opciones: dict[int, str] = {}
    for voto in _lista((detalle or {}).get("Votos")):
        dip = (voto or {}).get("Diputado") or {}
        if dip.get("Id") is not None:
            opciones[int(dip["Id"])] = _opcion(voto)
    return int(elegida["Id"]), opciones


@router.get("/user/me/coincidencia", response_model=CoincidenciaOut, tags=["Usuario"],
            summary="Tú vs. tus diputados: cuánto coincide tu postura con cómo votaron en Sala")
async def coincidencia(user: User = Depends(current_user), db: Session = Depends(get_db)):
    distrito = user.preferences.district if user.preferences else None
    if not distrito:
        raise HTTPException(status_code=422, detail="Elige tu comuna en tu perfil para compararte con tus diputados")
    posturas = (db.query(Postura).filter(Postura.user_id == user.id, Postura.valor.in_(["a_favor", "en_contra"]))
                .order_by(func.coalesce(Postura.updated_at, Postura.created_at).desc())
                .limit(POSTURAS_COMPARADAS).all())

    async def seguro(boletin: str):
        try:
            return await voto_de_referencia(boletin)
        except HTTPException:
            return None  # la Cámara no responde o el proyecto no existe: no se compara

    referencias = await asyncio.gather(*(seguro(p.boletin) for p in posturas))
    diputados = []
    for d in diputados_del_distrito(db, distrito):
        proyectos = []
        for p, ref in zip(posturas, referencias):
            votacion_id, opciones = ref if ref else (None, {})
            voto = opciones.get(d.external_id)
            coincide = (voto == p.valor) if voto in ("a_favor", "en_contra") else None
            proyectos.append(ProyectoComparado(boletin=p.boletin, mi_postura=p.valor, votacion_id=votacion_id,
                                               voto=voto, coincide=coincide))
        comparados = [x for x in proyectos if x.coincide is not None]
        coinciden = sum(1 for x in comparados if x.coincide)
        diputados.append(CoincidenciaDiputado(
            diputado=ParliamentarianOut.model_validate(d), comparados=len(comparados), coinciden=coinciden,
            porcentaje=round(100 * coinciden / len(comparados), 1) if comparados else None, proyectos=proyectos))
    diputados.sort(key=lambda x: (x.porcentaje is None, -(x.porcentaje or 0), -x.comparados))
    return CoincidenciaOut(distrito=distrito, posturas=len(posturas), diputados=diputados)
