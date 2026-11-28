"""¿Te representan tus diputados?

- GET /distritos/{d}/representacion: proyecto por proyecto, lo que opinan los vecinos del distrito
  («¿Estás a favor?», solo desde MINIMO_RESULTADOS respuestas a favor o en contra) frente al voto de
  sus diputados en la votación de referencia; y, por diputado, en cuántos votó como la mayoría.
- GET /preguntas: los proyectos votados más recientes que la persona aún no responde, para las
  preguntas rápidas del Inicio.
"""
import asyncio
from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.distritos import diputados_del_distrito
from app.models import Postura, ProyectoLey, ProyectoResumen, User, UserPreferences
from app.proyectos import _votaciones_del_anno, boletin_de
from app.routes import opinion
from app.routes.parlamentarios import _optional_user
from app.schemas import ParliamentarianOut
from app.titulos import titulo_simple

router = APIRouter(tags=["Opinión ciudadana"])

PROYECTOS_COMPARADOS = 30

Mayoria = Literal["a_favor", "en_contra", "empate"]


class OpinionDistrito(BaseModel):
    a_favor: int
    en_contra: int
    porcentaje_a_favor: float
    mayoria: Mayoria


class VotoDiputados(BaseModel):
    a_favor: int = 0
    en_contra: int = 0
    otro: int = Field(0, description="Abstención, pareo u otra opción")
    no_voto: int = 0


class ProyectoDistrito(BaseModel):
    boletin: str
    titulo: str
    distrito: OpinionDistrito
    votacion_id: Optional[int] = None
    diputados: Optional[VotoDiputados] = None
    votaron_como_el_distrito: Optional[bool] = Field(
        None, description="La mayoría de los diputados votó como la mayoría del distrito (null: sin votación o empate)")


class RepresentacionDiputado(BaseModel):
    diputado: ParliamentarianOut
    comparados: int
    coinciden: int
    porcentaje: Optional[float] = None


class EnCamino(BaseModel):
    boletin: str
    titulo: str
    respuestas: int


class RepresentacionOut(BaseModel):
    distrito: int
    minimo: int
    proyectos: list[ProyectoDistrito]
    diputados: list[RepresentacionDiputado]
    en_camino: list[EnCamino] = Field(description="Proyectos con respuestas del distrito que aún no llegan al mínimo")
    aviso: str = "Opinión de vecinos que usan Vota Informado, no una encuesta representativa."


class Pregunta(BaseModel):
    boletin: str
    titulo: str
    fecha: Optional[str] = None
    resultado: Optional[str] = None


def titulos(db: Session, boletines: set[str]) -> dict[str, str]:
    """Frase en simple, título simple o nombre oficial de cada boletín."""
    if not boletines:
        return {}
    frases = {r.boletin: r.en_una_frase for r in db.query(ProyectoResumen).filter(ProyectoResumen.boletin.in_(boletines))}
    nombres = {p.boletin: p.nombre for p in db.query(ProyectoLey).filter(ProyectoLey.boletin.in_(boletines))}
    return {b: frases.get(b) or titulo_simple(b) or nombres.get(b) or f"Boletín {b}" for b in boletines}


async def _referencias(boletines: list[str]) -> dict[str, Optional[tuple[int, dict[int, str]]]]:
    async def seguro(b: str):
        try:
            return await opinion.voto_de_referencia(b)
        except HTTPException:
            return None
    return dict(zip(boletines, await asyncio.gather(*(seguro(b) for b in boletines))))


@router.get("/distritos/{distrito}/representacion", response_model=RepresentacionOut,
            summary="¿Los diputados votan como opina su distrito? (desde el mínimo de respuestas)")
async def representacion(distrito: int = Path(..., ge=1, le=28), db: Session = Depends(get_db)):
    minimo = opinion.MINIMO_RESULTADOS
    filas = (db.query(Postura.boletin, Postura.valor, func.count())
             .join(User, User.id == Postura.user_id)
             .join(UserPreferences, UserPreferences.user_id == Postura.user_id)
             .filter(UserPreferences.district == distrito, User.enabled.is_(True), User.deleted_at.is_(None),
                     Postura.valor.in_(["a_favor", "en_contra"]))
             .group_by(Postura.boletin, Postura.valor).all())
    conteo: dict[str, dict[str, int]] = {}
    for b, valor, n in filas:
        conteo.setdefault(b, {"a_favor": 0, "en_contra": 0})[valor] = n
    suficientes = sorted((b for b, c in conteo.items() if c["a_favor"] + c["en_contra"] >= minimo),
                         key=lambda b: -(conteo[b]["a_favor"] + conteo[b]["en_contra"]))[:PROYECTOS_COMPARADOS]
    en_camino = sorted((b for b in conteo if b not in suficientes),
                       key=lambda b: -(conteo[b]["a_favor"] + conteo[b]["en_contra"]))[:3]
    nombres = titulos(db, set(suficientes) | set(en_camino))
    refs = await _referencias(suficientes)
    diputados = diputados_del_distrito(db, distrito)

    proyectos: list[ProyectoDistrito] = []
    por_diputado = {d.id: [0, 0] for d in diputados}  # comparados, coinciden
    for b in suficientes:
        si, no = conteo[b]["a_favor"], conteo[b]["en_contra"]
        mayoria: Mayoria = "a_favor" if si > no else "en_contra" if no > si else "empate"
        p = ProyectoDistrito(boletin=b, titulo=nombres[b], distrito=OpinionDistrito(
            a_favor=si, en_contra=no, porcentaje_a_favor=round(100 * si / (si + no), 1), mayoria=mayoria))
        ref = refs.get(b)
        if ref:
            votacion_id, opciones = ref
            votos = VotoDiputados()
            for d in diputados:
                voto = opciones.get(d.external_id)
                if voto == "a_favor":
                    votos.a_favor += 1
                elif voto == "en_contra":
                    votos.en_contra += 1
                elif voto == "otro":
                    votos.otro += 1
                else:
                    votos.no_voto += 1
                if mayoria != "empate" and voto in ("a_favor", "en_contra"):
                    por_diputado[d.id][0] += 1
                    por_diputado[d.id][1] += voto == mayoria
            p.votacion_id, p.diputados = votacion_id, votos
            if mayoria != "empate" and votos.a_favor != votos.en_contra:
                p.votaron_como_el_distrito = (votos.a_favor > votos.en_contra) == (mayoria == "a_favor")
        proyectos.append(p)

    salida = []
    for d in diputados:
        comparados, coinciden = por_diputado[d.id]
        salida.append(RepresentacionDiputado(
            diputado=ParliamentarianOut.model_validate(d), comparados=comparados, coinciden=coinciden,
            porcentaje=round(100 * coinciden / comparados, 1) if comparados else None))
    salida.sort(key=lambda x: (x.porcentaje is None, -(x.porcentaje or 0)))
    return RepresentacionOut(
        distrito=distrito, minimo=minimo, proyectos=proyectos, diputados=salida,
        en_camino=[EnCamino(boletin=b, titulo=nombres[b], respuestas=conteo[b]["a_favor"] + conteo[b]["en_contra"])
                   for b in en_camino])


@router.get("/preguntas", response_model=list[Pregunta],
            summary="Proyectos votados hace poco que la persona aún no responde («¿Estás a favor?»)")
async def preguntas(limite: int = Query(5, ge=1, le=20), db: Session = Depends(get_db),
                    viewer: Optional[User] = Depends(_optional_user)):
    hoy = date.today()
    votaciones = []
    for anno in (hoy.year, hoy.year - 1):
        try:
            votaciones += await _votaciones_del_anno(anno)
        except HTTPException:
            continue
    votaciones.sort(key=lambda v: str(v.get("Fecha") or ""), reverse=True)
    respondidos = {b for (b,) in db.query(Postura.boletin).filter(Postura.user_id == viewer.id)} if viewer else set()
    elegidos: list[tuple[str, dict]] = []
    vistos: set[str] = set()
    for v in votaciones:
        b = boletin_de(v.get("Descripcion"))
        if not b or b in vistos or b in respondidos:
            continue
        vistos.add(b)
        elegidos.append((b, v))
        if len(elegidos) >= limite:
            break
    nombres = titulos(db, {b for b, _ in elegidos})
    return [Pregunta(boletin=b, titulo=nombres[b], fecha=str(v.get("Fecha") or "")[:10] or None,
                     resultado=(v.get("Resultado") or {}).get("Nombre") if isinstance(v.get("Resultado"), dict) else None)
            for b, v in elegidos]
