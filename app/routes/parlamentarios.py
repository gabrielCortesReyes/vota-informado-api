"""Padrón de diputados y senadores (guardado en la base), con comentarios y calificaciones."""
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.asistencia import resumen_diputado
from app.database import get_db
from app.routes.causas import conteo as conteo_causas
from app.distritos import diputados_del_distrito
from app.filtro import dato_prohibido, requiere_revision
from app.models import (Comment, CommentEdit, CommentReport, CommentUseful, Parliamentarian, Party, Rating, User, UserBlock,
                        UserPreferences)
from app.schemas import (AsistenciaResumen, CommentIn, CommentOut, ParliamentarianDetail, ParliamentarianOut, PartyWithCount,
                         RatingIn, RatingOut, RatingSummary)
from app.security import current_user, decode, escritor, get_active_user, limiter

OrdenComentarios = Literal["recientes", "utiles"]
RESPUESTAS_POR_COMENTARIO = 50
COMENTARIOS_POR_DIA = 20  # por cuenta: frena el spam y la manipulación del ranking de comentarios

router = APIRouter(tags=["Parlamentarios"])
optional_bearer = HTTPBearer(auto_error=False)


def _get(db: Session, parl_id: int) -> Parliamentarian:
    p = db.get(Parliamentarian, parl_id)
    if not p:
        raise HTTPException(status_code=404, detail="Parlamentario no encontrado")
    return p


def _rating_summary(db: Session, parl_id: int, distrito: Optional[int] = None) -> RatingSummary:
    """Notas de un parlamentario; con distrito, solo las de quienes viven en él."""
    query = db.query(Rating.score, func.count()).filter(Rating.parliamentarian_id == parl_id)
    if distrito is not None:
        query = (query.join(UserPreferences, UserPreferences.user_id == Rating.user_id)
                 .filter(UserPreferences.district == distrito))
    rows = query.group_by(Rating.score).all()
    dist = {i: 0 for i in range(1, 6)}
    dist.update({score: n for score, n in rows})
    total = sum(dist.values())
    promedio = round(sum(s * n for s, n in dist.items()) / total, 2) if total else None
    return RatingSummary(promedio=promedio, cantidad=total, distribucion=dist)


def _distrito(p: Parliamentarian) -> Optional[int]:
    """Distrito de un diputado (los senadores tienen circunscripción: no aplica)."""
    if p.chamber != "diputado" or not p.district or not str(p.district).isdigit():
        return None
    return int(p.district)


def _optional_user(creds: Optional[HTTPAuthorizationCredentials] = Depends(optional_bearer),
                   db: Session = Depends(get_db)) -> Optional[User]:
    if not creds:
        return None
    return get_active_user(db, int(decode(creds.credentials, "access")["sub"]))


# --- Padrón -------------------------------------------------------------------------

@router.get("/partidos", response_model=list[PartyWithCount], summary="Partidos con su número de parlamentarios en ejercicio")
def partidos(db: Session = Depends(get_db)):
    conteo = dict()
    for party_id, chamber, n in (db.query(Parliamentarian.party_id, Parliamentarian.chamber, func.count())
                                 .filter(Parliamentarian.current.is_(True))
                                 .group_by(Parliamentarian.party_id, Parliamentarian.chamber)):
        conteo[(party_id, chamber)] = n
    return [
        PartyWithCount.model_validate(p).model_copy(update={
            "diputados": conteo.get((p.id, "diputado"), 0), "senadores": conteo.get((p.id, "senador"), 0)})
        for p in db.query(Party).order_by(Party.name)
    ]


@router.get("/distritos/{distrito}/diputados", response_model=list[ParliamentarianOut],
            summary="Diputados en ejercicio de un distrito (1 a 28)")
def diputados_distrito(distrito: int = Path(..., ge=1, le=60), db: Session = Depends(get_db)):
    return diputados_del_distrito(db, distrito)


@router.get("/parlamentarios", response_model=list[ParliamentarianOut], summary="Buscar diputados y senadores")
def listar(
    camara: Optional[Literal["diputado", "senador"]] = None,
    partido_id: Optional[int] = None,
    distrito: Optional[int] = Query(None, description="Número de distrito (diputados) o circunscripción (senadores)"),
    q: Optional[str] = Query(None, description="Texto en nombre o apellidos"),
    solo_vigentes: bool = True,
    limit: int = Query(200, le=500),
    offset: int = 0,
    db: Session = Depends(get_db),
):
    query = db.query(Parliamentarian).options(joinedload(Parliamentarian.party))
    if camara:
        query = query.filter(Parliamentarian.chamber == camara)
    if partido_id:
        query = query.filter(Parliamentarian.party_id == partido_id)
    if distrito:
        query = query.filter(Parliamentarian.district == str(distrito))
    if solo_vigentes:
        query = query.filter(Parliamentarian.current.is_(True))
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(Parliamentarian.first_name.ilike(like), Parliamentarian.last_name.ilike(like),
                                 Parliamentarian.second_last_name.ilike(like)))
    return query.order_by(Parliamentarian.last_name, Parliamentarian.first_name).offset(offset).limit(limit).all()


@router.get("/parlamentarios/{parl_id}", response_model=ParliamentarianDetail,
            summary="Ficha: datos, descripción de Wikipedia, calificación promedio y número de comentarios")
def detalle(parl_id: int, db: Session = Depends(get_db)):
    p = _get(db, parl_id)
    data = ParliamentarianDetail.model_validate(p)
    data.calificacion = _rating_summary(db, parl_id)
    if (distrito := _distrito(p)) is not None:
        data.calificacion_distrito = _rating_summary(db, parl_id, distrito)
    data.comentarios = db.query(Comment).filter(Comment.parliamentarian_id == parl_id, Comment.deleted_at.is_(None),
                                                Comment.hidden.is_(False)).count()
    if p.chamber == "diputado":
        data.asistencia = AsistenciaResumen(**resumen_diputado(db, p.external_id))
    n = conteo_causas(db, parl_id)
    if any(n.model_dump().values()):
        data.causas = n
    if p.description:
        data.licencia_descripcion = "Texto de Wikipedia, licencia CC BY-SA 4.0"
    return data


# --- Comentarios ------------------------------------------------------------------------

def _comment_out(c: Comment, viewer: Optional[User]) -> CommentOut:
    prefs = c.user.preferences
    distrito = _distrito(c.parliamentarian) if c.parliamentarian else None
    return CommentOut(id=c.id, parliamentarian_id=c.parliamentarian_id, boletin=c.boletin, votacion_id=c.votacion_id,
                      autor=c.user.display_name, autor_id=c.user_id,
                      es_mio=bool(viewer and viewer.id == c.user_id), text=c.text,
                      created_at=c.created_at, updated_at=c.updated_at,
                      del_distrito=bool(distrito and prefs and prefs.district == distrito),
                      en_revision=bool(c.en_revision), parent_id=c.parent_id,
                      es_oficial=bool(c.user.official_parliamentarian_id),
                      oficial_de=c.user.official_parliamentarian.full_name if c.user.official_parliamentarian else None,
                      oculto=bool(c.hidden and not c.en_revision), motivo_oculto=c.moderation_reason if c.hidden else None)


def _filtrar(texto: str) -> bool:
    """422 si trae enlaces o datos personales; True si debe quedar en revisión."""
    if motivo := dato_prohibido(texto):
        raise HTTPException(status_code=422, detail=motivo)
    return requiere_revision(texto)


@router.get("/parlamentarios/{parl_id}/comentarios", response_model=list[CommentOut], tags=["Comentarios"])
def ver_comentarios(parl_id: int, limit: int = Query(50, le=200), offset: int = 0,
                    orden: OrdenComentarios = "recientes",
                    db: Session = Depends(get_db), viewer: Optional[User] = Depends(_optional_user)):
    _get(db, parl_id)
    return listar_comentarios(db, Comment.parliamentarian_id == parl_id, viewer, limit, offset, orden)




def _visibles(db: Session, viewer: Optional[User]):
    """Comentarios que puede ver quien consulta: no borrados ni ocultos (salvo los suyos en revisión)
    y sin los de quienes bloqueó."""
    visible = Comment.hidden.is_(False)
    if viewer:  # su autor ve los suyos en revisión u ocultos, con el motivo
        visible = or_(visible, Comment.user_id == viewer.id)
    query = (db.query(Comment).options(joinedload(Comment.user).joinedload(User.preferences),
                                       joinedload(Comment.user).joinedload(User.official_parliamentarian),
                                       joinedload(Comment.parliamentarian))
             .filter(Comment.deleted_at.is_(None), visible))
    if viewer:
        bloqueados = db.query(UserBlock.blocked_id).filter(UserBlock.blocker_id == viewer.id)
        query = query.filter(Comment.user_id.not_in(bloqueados))
    return query


def listar_comentarios(db: Session, sobre, viewer: Optional[User], limit: int, offset: int,
                       orden: OrdenComentarios = "recientes") -> list[CommentOut]:
    """Comentarios visibles de un tema (`sobre` = filtro de SQLAlchemy), con sus respuestas y «me sirve»."""
    utiles = (db.query(CommentUseful.comment_id, func.count().label("n"))
              .group_by(CommentUseful.comment_id).subquery())
    query = (_visibles(db, viewer).filter(sobre, Comment.parent_id.is_(None))
             .outerjoin(utiles, utiles.c.comment_id == Comment.id))
    if orden == "utiles":
        query = query.order_by(func.coalesce(utiles.c.n, 0).desc(), Comment.created_at.desc(), Comment.id.desc())
    else:
        query = query.order_by(Comment.created_at.desc(), Comment.id.desc())
    rows = query.offset(offset).limit(limit).all()
    respuestas: dict[int, list[Comment]] = {}
    if rows:
        for r in (_visibles(db, viewer).filter(Comment.parent_id.in_([c.id for c in rows]))
                  .order_by(Comment.created_at, Comment.id)):
            lista = respuestas.setdefault(r.parent_id, [])
            if len(lista) < RESPUESTAS_POR_COMENTARIO:
                lista.append(r)
    ids = [c.id for c in rows] + [r.id for l in respuestas.values() for r in l]
    conteo = dict(db.query(CommentUseful.comment_id, func.count()).filter(CommentUseful.comment_id.in_(ids))
                  .group_by(CommentUseful.comment_id).all()) if ids else {}
    mios = {x for (x,) in db.query(CommentUseful.comment_id).filter(
        CommentUseful.comment_id.in_(ids), CommentUseful.user_id == viewer.id)} if viewer and ids else set()

    def out(c: Comment) -> CommentOut:
        o = _comment_out(c, viewer)
        o.utiles, o.me_sirve = conteo.get(c.id, 0), c.id in mios
        return o

    salida = []
    for c in rows:
        o = out(c)
        o.respuestas = [out(r) for r in respuestas.get(c.id, [])]
        salida.append(o)
    return salida


@router.post("/parlamentarios/{parl_id}/comentarios", response_model=CommentOut, status_code=201, tags=["Comentarios"])
@limiter.limit("10/minute")
def comentar(parl_id: int, body: CommentIn, request: Request, user: User = Depends(escritor),
             db: Session = Depends(get_db)):
    _get(db, parl_id)
    return crear_comentario(db, user, body.text, parliamentarian_id=parl_id)


def crear_comentario(db: Session, user: User, texto: str, **sobre) -> CommentOut:
    """Publica (o deja en revisión) un comentario sobre un parlamentario, un boletín o una votación."""
    hace_un_dia = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=1)
    if db.query(Comment).filter(Comment.user_id == user.id, Comment.created_at >= hace_un_dia).count() >= COMENTARIOS_POR_DIA:
        raise HTTPException(status_code=429, detail=f"Puedes publicar hasta {COMENTARIOS_POR_DIA} comentarios al día")
    texto = texto.strip()
    revision = _filtrar(texto)
    c = Comment(user_id=user.id, text=texto, hidden=revision, en_revision=revision, **sobre)
    db.add(c)
    db.commit()
    db.refresh(c)
    return _comment_out(c, user)


def _own_comment(db: Session, comment_id: int, user: User) -> Comment:
    c = db.get(Comment, comment_id)
    if not c or c.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Comentario no encontrado")
    if c.user_id != user.id and not user.is_admin:
        raise HTTPException(status_code=403, detail="Solo puedes modificar tus comentarios")
    return c


@router.put("/comentarios/{comment_id}", response_model=CommentOut, tags=["Comentarios"])
def editar_comentario(comment_id: int, body: CommentIn, user: User = Depends(escritor), db: Session = Depends(get_db)):
    c = _own_comment(db, comment_id, user)
    texto = body.text.strip()
    if texto == c.text:
        return _comment_out(c, user)
    reportado = db.query(CommentReport).filter_by(comment_id=c.id, status="pendiente").first()
    if reportado and not user.is_admin:
        raise HTTPException(status_code=409, detail="Este comentario fue reportado: no se puede editar mientras se revisa")
    if c.hidden and not c.en_revision and not user.is_admin:
        raise HTTPException(status_code=409, detail="Este comentario fue ocultado por la moderación")
    revision = _filtrar(texto)
    db.add(CommentEdit(comment_id=c.id, previous_text=c.text))
    c.text = texto
    if revision or c.en_revision:  # pasa (o sale) de revisión según el texto nuevo
        c.en_revision, c.hidden = revision, revision
    db.commit()
    db.refresh(c)
    return _comment_out(c, user)


@router.delete("/comentarios/{comment_id}", status_code=204, tags=["Comentarios"])
def borrar_comentario(comment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = _own_comment(db, comment_id, user)
    c.deleted_at = datetime.now(timezone.utc)
    db.commit()
    return Response(status_code=204)


@router.post("/comentarios/{comment_id}/respuestas", response_model=CommentOut, status_code=201, tags=["Comentarios"],
             summary="Responder un comentario (un solo nivel: no se responde a una respuesta)")
@limiter.limit("10/minute")
def responder(comment_id: int, body: CommentIn, request: Request, user: User = Depends(escritor),
              db: Session = Depends(get_db)):
    padre = db.get(Comment, comment_id)
    if not padre or padre.deleted_at is not None or (padre.hidden and padre.user_id != user.id):
        raise HTTPException(status_code=404, detail="Comentario no encontrado")
    if padre.parent_id is not None:
        raise HTTPException(status_code=422, detail="Responde al comentario original, no a una respuesta")
    if padre.hidden:
        raise HTTPException(status_code=409, detail="Este comentario aún no está publicado")
    return crear_comentario(db, user, body.text, parent_id=padre.id, parliamentarian_id=padre.parliamentarian_id,
                            boletin=padre.boletin, votacion_id=padre.votacion_id)


@router.put("/comentarios/{comment_id}/util", status_code=204, tags=["Comentarios"], summary="Marcar «me sirve»")
@limiter.limit("60/minute")
def marcar_util(comment_id: int, request: Request, user: User = Depends(escritor), db: Session = Depends(get_db)):
    c = db.get(Comment, comment_id)
    if not c or c.deleted_at is not None or c.hidden:
        raise HTTPException(status_code=404, detail="Comentario no encontrado")
    if c.user_id == user.id:
        raise HTTPException(status_code=422, detail="No puedes marcar tu propio comentario")
    if not db.query(CommentUseful).filter_by(comment_id=c.id, user_id=user.id).first():
        db.add(CommentUseful(comment_id=c.id, user_id=user.id))
        db.commit()
    return Response(status_code=204)


@router.delete("/comentarios/{comment_id}/util", status_code=204, tags=["Comentarios"], summary="Quitar «me sirve»")
def quitar_util(comment_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    db.query(CommentUseful).filter_by(comment_id=comment_id, user_id=user.id).delete()
    db.commit()
    return Response(status_code=204)


# --- Calificaciones -----------------------------------------------------------------------

@router.put("/parlamentarios/{parl_id}/calificacion", response_model=RatingOut, tags=["Calificaciones"],
            summary="Calificar de 1 a 5 (una por usuario; volver a enviar la reemplaza)")
@limiter.limit("30/minute")
def calificar(parl_id: int, body: RatingIn, request: Request, user: User = Depends(escritor),
              db: Session = Depends(get_db)):
    _get(db, parl_id)
    r = db.query(Rating).filter_by(user_id=user.id, parliamentarian_id=parl_id).first()
    if r:
        r.score = body.score
    else:
        db.add(Rating(user_id=user.id, parliamentarian_id=parl_id, score=body.score))
    db.commit()
    distrito = _distrito(_get(db, parl_id))
    return RatingOut(parliamentarian_id=parl_id, score=body.score, resumen=_rating_summary(db, parl_id),
                     resumen_distrito=_rating_summary(db, parl_id, distrito) if distrito is not None else None)


@router.get("/parlamentarios/{parl_id}/calificacion", response_model=RatingSummary, tags=["Calificaciones"])
def ver_calificacion(parl_id: int, db: Session = Depends(get_db)):
    _get(db, parl_id)
    return _rating_summary(db, parl_id)


@router.get("/parlamentarios/{parl_id}/calificacion/mia", tags=["Calificaciones"])
def mi_calificacion(parl_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    r = db.query(Rating).filter_by(user_id=user.id, parliamentarian_id=parl_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Aún no calificas a este parlamentario")
    return {"parliamentarian_id": parl_id, "score": r.score}
