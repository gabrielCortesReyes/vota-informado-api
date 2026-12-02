"""Administración: sincronizar el padrón, crear encuestas y moderar comentarios y reportes."""
from datetime import date, datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.database import SessionLocal, get_db
from app.models import Comment, CommentEdit, CommentReport, GastoParlamentario, Parliamentarian, Party, ProyectoResumen, Survey
from app.routes.encuestas import crear_encuesta
from app.schemas import CommentReportOut, PartyLogoIn, PartyOut, ReportDecisionIn, SurveyIn, SurveyOut
from app.security import admin_user
from app.asistencia import sincronizar_asistencia
from app.patrimonio import cargar_declaracion, sincronizar_patrimonio
from app.routes.patrimonio import patrimonio_out
from app.schemas import PatrimonioOut, ResumenProyectoIn, ResumenProyectoOut
from app.sync import sincronizar_todo
from app.comisiones import sincronizar_comisiones
from app import gastos, gastos_camara
from app.schemas import GastosImportIn, GastosImportOut, GastosResumenImportOut
from app.proyectos import sincronizar_proyectos
from app.causas import guardar_causas
from app.noticias import sincronizar_noticias
from app.schemas import CausasDiputadoIn, CausasImportOut

router = APIRouter(prefix="/admin", tags=["Administración"], dependencies=[Depends(admin_user)])


async def _sync_en_segundo_plano(wikipedia: bool) -> None:
    db = SessionLocal()
    try:
        await sincronizar_todo(db, wikipedia=wikipedia)
    finally:
        db.close()


@router.post("/sincronizar", status_code=202,
             summary="Carga partidos, diputados (Cámara), senadores (Senado) y descripciones (Wikipedia)")
async def sincronizar(background: BackgroundTasks, wikipedia: bool = True):
    background.add_task(_sync_en_segundo_plano, wikipedia)
    return {"message": "Sincronización iniciada; revisa los logs o GET /parlamentarios en unos minutos"}


async def _proyectos_en_segundo_plano(desde_anno: int | None, limite: int) -> None:
    db = SessionLocal()
    try:
        await sincronizar_proyectos(db, desde_anno=desde_anno, limite=limite)
    finally:
        db.close()


@router.post("/proyectos/sincronizar", status_code=202,
             summary="Carga mociones y mensajes y pide el detalle (materias y autores) de los que falten")
async def sincronizar_proyectos_admin(background: BackgroundTasks, desde_anno: int | None = Query(None, ge=1990, le=2100),
                                      limite: int = Query(500, ge=1, le=5000)):
    background.add_task(_proyectos_en_segundo_plano, desde_anno, limite)
    return {"message": "Carga de proyectos iniciada; revisa GET /materias/categorias en unos minutos"}


async def _asistencia_en_segundo_plano(desde: str | None, recargar_dias: int) -> None:
    db = SessionLocal()
    try:
        await sincronizar_asistencia(db, desde=desde, recargar_dias=recargar_dias)
    finally:
        db.close()


@router.post("/asistencia/sincronizar", status_code=202,
             summary="Carga la asistencia a la Sala y las justificaciones (WSSala) desde una fecha")
async def sincronizar_asistencia_admin(background: BackgroundTasks, desde: date | None = None,
                                       recargar_dias: int = Query(30, ge=0, le=3650)):
    background.add_task(_asistencia_en_segundo_plano, desde.isoformat() if desde else None, recargar_dias)
    return {"message": "Carga de asistencia iniciada; revisa GET /asistencia/diputados en unos minutos"}


async def _patrimonio_en_segundo_plano(forzar: bool) -> None:
    db = SessionLocal()
    try:
        await sincronizar_patrimonio(db, forzar=forzar)
    finally:
        db.close()


@router.post("/patrimonio/sincronizar", status_code=202,
             summary="Busca en InfoProbidad la declaración más reciente de cada diputado y carga las nuevas")
async def sincronizar_patrimonio_admin(background: BackgroundTasks, forzar: bool = False):
    background.add_task(_patrimonio_en_segundo_plano, forzar)
    return {"message": "Carga de patrimonio iniciada; revisa GET /patrimonio/diputados en unos minutos"}


async def _comisiones_en_segundo_plano(anno: int | None) -> None:
    db = SessionLocal()
    try:
        await sincronizar_comisiones(db, anno=anno)
    finally:
        db.close()


@router.post("/comisiones/sincronizar", status_code=202,
             summary="Carga las comisiones vigentes, sus integrantes y las sesiones del año (WSComision)")
async def sincronizar_comisiones_admin(background: BackgroundTasks, anno: int | None = Query(None, ge=2000, le=2100)):
    background.add_task(_comisiones_en_segundo_plano, anno)
    return {"message": "Carga de comisiones iniciada; revisa GET /comisiones en unos minutos"}


# --- Gastos (transparencia) ----------------------------------------------------------------

@router.post("/gastos", response_model=GastosImportOut,
             summary="Carga gastos en JSON; por cada diputado, mes y tipo reemplaza lo que había")
def importar_gastos(body: GastosImportIn, db: Session = Depends(get_db)):
    return gastos.importar(db, body.gastos, fuente=body.fuente)


@router.post("/gastos/csv", response_model=GastosImportOut,
             summary="Carga gastos desde un CSV (cuerpo text/csv): diputado_id,diputado,anno,mes,tipo,categoria,monto",
             openapi_extra={"requestBody": {"content": {"text/csv": {"schema": {"type": "string"}}}, "required": True}})
async def importar_gastos_csv(request: Request, fuente: str | None = Query(None, max_length=300),
                              db: Session = Depends(get_db)):
    crudo = await request.body()
    if len(crudo) > 20_000_000:
        raise HTTPException(status_code=413, detail="El CSV supera los 20 MB")
    try:
        texto = crudo.decode("utf-8")
    except UnicodeDecodeError:
        texto = crudo.decode("latin-1")  # Excel en Windows
    try:
        filas = gastos.leer_csv(texto)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return gastos.importar(db, filas, fuente=fuente)


@router.post("/gastos/html",
             summary="Carga una ficha de gastos operacionales guardada desde camara.cl (cuerpo text/html)",
             openapi_extra={"requestBody": {"content": {"text/html": {"schema": {"type": "string"}}}, "required": True}})
async def importar_gastos_html(request: Request, db: Session = Depends(get_db)):
    crudo = await request.body()
    if len(crudo) > 5_000_000:
        raise HTTPException(status_code=413, detail="El HTML supera los 5 MB")
    try:
        texto = crudo.decode("utf-8")
    except UnicodeDecodeError:
        texto = crudo.decode("latin-1")
    try:
        return gastos_camara.importar_html(db, [texto])
    except (ValueError, gastos_camara.CamaraBloqueada) as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/gastos/resumen", response_model=GastosResumenImportOut,
             summary="Carga totales del período por diputado (formato de Congreso Visible); reemplaza los anteriores")
def importar_gastos_resumen(datos: dict, db: Session = Depends(get_db)):
    try:
        return gastos.importar_resumen(db, datos)
    except (ValueError, KeyError, TypeError) as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/gastos", summary="Borra los gastos cargados de un mes (AAAA-MM), opcionalmente de un tipo")
def borrar_gastos(periodo: str = Query(..., pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
                  tipo: Literal["operacionales", "pasajes_aereos"] | None = None, db: Session = Depends(get_db)):
    anno, mes = map(int, periodo.split("-"))
    q = db.query(GastoParlamentario).filter_by(anno=anno, mes=mes)
    if tipo:
        q = q.filter_by(tipo=tipo)
    n = q.delete()
    db.commit()
    return {"eliminadas": n}


@router.post("/patrimonio/{parl_id}", response_model=PatrimonioOut,
             summary="Carga a mano una declaración de InfoProbidad (el ID de la URL Declaracion?ID=...)")
async def cargar_patrimonio(parl_id: int, declaracion_id: int = Query(..., ge=1), db: Session = Depends(get_db)):
    p = db.get(Parliamentarian, parl_id)
    if not p:
        raise HTTPException(status_code=404, detail="Parlamentario no encontrado")
    try:
        d = await cargar_declaracion(db, p, declaracion_id)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"No se pudo leer la declaración en InfoProbidad: {e}")
    return patrimonio_out(d)


@router.post("/encuestas", response_model=SurveyOut, status_code=201)
def nueva_encuesta(body: SurveyIn, db: Session = Depends(get_db)):
    return crear_encuesta(db, body)


class SurveyState(BaseModel):
    active: bool


@router.patch("/encuestas/{survey_id}", response_model=SurveyOut, summary="Activar o cerrar una encuesta")
def estado_encuesta(survey_id: int, body: SurveyState, db: Session = Depends(get_db)):
    s = db.get(Survey, survey_id)
    if not s:
        raise HTTPException(status_code=404, detail="Encuesta no encontrada")
    s.active = body.active
    db.commit()
    db.refresh(s)
    return s


class Moderation(BaseModel):
    hidden: bool
    motivo: Optional[Literal["spam", "ofensivo", "acoso", "otro"]] = Field(
        None, description="Al ocultar: el motivo que verá su autor")


@router.patch("/comentarios/{comment_id}", summary="Ocultar o mostrar un comentario")
def moderar(comment_id: int, body: Moderation, db: Session = Depends(get_db)):
    c = db.get(Comment, comment_id)
    if not c:
        raise HTTPException(status_code=404, detail="Comentario no encontrado")
    c.hidden = body.hidden
    c.moderation_reason = (body.motivo or ("ofensivo" if c.en_revision else "otro")) if body.hidden else None
    c.en_revision = False  # aprobado (hidden=false) o rechazado (hidden=true): sale de revisión
    db.commit()
    return {"id": c.id, "hidden": c.hidden}


class ComentarioEnRevision(BaseModel):
    id: int
    parliamentarian_id: Optional[int] = None
    parlamentario: str = Field(description="Sobre qué es: el parlamentario, «Boletín …» o «Votación …»")
    autor: str
    autor_id: int
    text: str
    created_at: datetime
    ediciones: list[str] = []  # textos anteriores, del más antiguo al más nuevo


def _sobre(c: Comment) -> str:
    if c.parliamentarian:
        return c.parliamentarian.full_name
    return f"Boletín {c.boletin}" if c.boletin else f"Votación {c.votacion_id}"


@router.get("/comentarios/en-revision", response_model=list[ComentarioEnRevision],
            summary="Comentarios retenidos por el filtro (insultos): aprobar o rechazar con PATCH /admin/comentarios/{id}")
def en_revision(limit: int = Query(100, le=500), offset: int = 0, db: Session = Depends(get_db)):
    rows = (db.query(Comment).options(joinedload(Comment.user), joinedload(Comment.parliamentarian))
            .filter(Comment.en_revision.is_(True), Comment.deleted_at.is_(None))
            .order_by(Comment.created_at, Comment.id).offset(offset).limit(limit).all())
    ediciones: dict[int, list[str]] = {}
    for e in (db.query(CommentEdit).filter(CommentEdit.comment_id.in_([c.id for c in rows]))
              .order_by(CommentEdit.edited_at, CommentEdit.id)):
        ediciones.setdefault(e.comment_id, []).append(e.previous_text)
    return [ComentarioEnRevision(id=c.id, parliamentarian_id=c.parliamentarian_id, parlamentario=_sobre(c),
                                 autor=c.user.display_name, autor_id=c.user_id, text=c.text, created_at=c.created_at,
                                 ediciones=ediciones.get(c.id, [])) for c in rows]


@router.delete("/comentarios/{comment_id}", status_code=204, summary="Eliminar un comentario (moderación)")
def eliminar_comentario(comment_id: int, db: Session = Depends(get_db)):
    c = db.get(Comment, comment_id)
    if not c:
        raise HTTPException(status_code=404, detail="Comentario no encontrado")
    c.deleted_at = c.deleted_at or datetime.now(timezone.utc)
    db.query(CommentReport).filter_by(comment_id=c.id, status="pendiente").update({"status": "resuelto"})
    db.commit()
    return Response(status_code=204)


def _reporte_out(r: CommentReport, conteo: dict[int, int]) -> CommentReportOut:
    c = r.comment
    return CommentReportOut(id=r.id, comment_id=c.id, comentario=c.text, autor=c.user.display_name,
                            autor_id=c.user_id, comentario_oculto=bool(c.hidden or c.deleted_at),
                            reportes_del_comentario=conteo.get(c.id, 0), motivo=r.motivo, detalle=r.detalle,
                            status=r.status, created_at=r.created_at)


@router.get("/reportes", response_model=list[CommentReportOut],
            summary="Comentarios reportados (los más nuevos primero)")
def reportes(status: Optional[Literal["pendiente", "resuelto", "descartado"]] = "pendiente",
             limit: int = Query(100, le=500), offset: int = 0, db: Session = Depends(get_db)):
    query = db.query(CommentReport).options(joinedload(CommentReport.comment).joinedload(Comment.user))
    if status:
        query = query.filter(CommentReport.status == status)
    rows = query.order_by(CommentReport.created_at.desc(), CommentReport.id.desc()).offset(offset).limit(limit).all()
    ids = {r.comment_id for r in rows}
    conteo = dict(db.query(CommentReport.comment_id, func.count()).filter(CommentReport.comment_id.in_(ids))
                  .group_by(CommentReport.comment_id).all()) if ids else {}
    return [_reporte_out(r, conteo) for r in rows]


@router.patch("/reportes/{report_id}", response_model=CommentReportOut,
              summary="Resolver o descartar un reporte; se aplica a todos los reportes pendientes del comentario")
def decidir_reporte(report_id: int, body: ReportDecisionIn, db: Session = Depends(get_db)):
    r = db.get(CommentReport, report_id)
    if not r:
        raise HTTPException(status_code=404, detail="Reporte no encontrado")
    db.query(CommentReport).filter_by(comment_id=r.comment_id, status="pendiente").update({"status": body.status})
    r.status = body.status
    if body.ocultar_comentario is not None:
        r.comment.hidden = body.ocultar_comentario
        r.comment.moderation_reason = r.motivo if body.ocultar_comentario else None
    db.commit()
    db.refresh(r)
    total = db.query(CommentReport).filter_by(comment_id=r.comment_id).count()
    return _reporte_out(r, {r.comment_id: total})


@router.patch("/partidos/{party_id}/logo", response_model=PartyOut,
              summary="Fijar a mano el logo de un partido (si la búsqueda en Wikimedia no lo encontró o eligió mal)")
def logo_partido(party_id: int, body: PartyLogoIn, db: Session = Depends(get_db)):
    p = db.get(Party, party_id)
    if not p:
        raise HTTPException(status_code=404, detail="Partido no encontrado")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(p, k, v)
    db.commit()
    db.refresh(p)
    return p


# --- Resúmenes en lenguaje simple (escritos a mano) ------------------------------------

BoletinPath = Path(..., pattern=r"^\d{1,6}-\d{2}$", examples=["18702-05"])


@router.put("/proyectos/{boletin}/resumen", response_model=ResumenProyectoOut,
            summary="Crea o reemplaza la explicación en lenguaje simple de un proyecto")
def guardar_resumen(datos: ResumenProyectoIn, boletin: str = BoletinPath, db: Session = Depends(get_db)):
    valores = datos.model_dump()
    r = db.get(ProyectoResumen, boletin)
    if r is None:
        r = ProyectoResumen(boletin=boletin)
        db.add(r)
    for campo, valor in valores.items():
        setattr(r, campo, valor)
    r.actualizado_at = datetime.now()
    db.commit()
    db.refresh(r)
    return r


@router.delete("/proyectos/{boletin}/resumen", status_code=204, summary="Quita el resumen de un proyecto")
def borrar_resumen(boletin: str = BoletinPath, db: Session = Depends(get_db)):
    if not db.query(ProyectoResumen).filter_by(boletin=boletin).delete():
        raise HTTPException(404, "Este proyecto no tiene resumen")
    db.commit()
    return Response(status_code=204)


# --- Causas judiciales ---------------------------------------------------------------------

@router.put("/diputados/{diputado_id}/causas", response_model=CausasImportOut,
            summary="Reemplaza las causas de un diputado (Id de la Cámara) con el contenido de app/data/causas/<Id>.json")
def guardar_causas_diputado(datos: CausasDiputadoIn, diputado_id: int, db: Session = Depends(get_db)):
    if datos.diputado_id is not None and datos.diputado_id != diputado_id:
        raise HTTPException(422, "diputado_id del archivo no coincide con la ruta")
    parl = db.query(Parliamentarian).filter_by(chamber="diputado", external_id=diputado_id).first()
    if not parl:
        raise HTTPException(404, "Diputado no encontrado")
    return guardar_causas(db, parl, datos)


# --- Noticias de prensa oficial ------------------------------------------------------------

async def _noticias_en_segundo_plano(dias: int | None) -> None:
    db = SessionLocal()
    try:
        await sincronizar_noticias(db, dias=dias)
    finally:
        db.close()


@router.post("/noticias/sincronizar", status_code=202,
             summary="Lee la prensa oficial de la Cámara y guarda las notas que nombran a diputados (lo hace el job programado)")
async def sincronizar_noticias_admin(background: BackgroundTasks, dias: int | None = Query(None, ge=1, le=90)):
    background.add_task(_noticias_en_segundo_plano, dias)
    return {"message": "Lectura de noticias iniciada; revisa GET /parlamentarios/{id}/noticias en unos minutos"}
