"""Causas judiciales, electorales y constitucionales de los parlamentarios (carga curada con fuentes)."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, selectinload

from app.causas import AVISO, ESTADOS, GRUPOS, grupo, verificacion_vencida
from app.database import get_db
from app.models import Causa, Parliamentarian
from app.schemas import CausaEventoOut, CausaFuenteOut, CausaOut, CausasConteo, CausasOut

router = APIRouter(tags=["Causas judiciales"])


def causa_out(c: Causa) -> CausaOut:
    g = grupo(c.estado)
    return CausaOut(
        id=c.id, clave=c.clave, ambito=c.ambito, titulo=c.titulo, resumen=c.resumen,
        delitos_o_materia=c.delitos_o_materia, rol_del_diputado=c.rol_del_diputado, estado=c.estado,
        estado_texto=ESTADOS[c.estado][1], grupo=g, grupo_texto=GRUPOS[g], sentencia_firme=c.sentencia_firme,
        tribunal=c.tribunal, rol_causa=c.rol_causa, fecha_inicio=c.fecha_inicio, fecha_estado=c.fecha_estado,
        hechos_anteriores_al_cargo=c.hechos_anteriores_al_cargo, verificado_at=c.verificado_at,
        verificacion_vencida=verificacion_vencida(c.verificado_at),
        sin_confirmacion_oficial=not any(f.tipo == "oficial" for f in c.fuentes),
        fuentes=[CausaFuenteOut.model_validate(f) for f in c.fuentes],
        eventos=[CausaEventoOut(fecha=e.fecha, estado=e.estado, estado_texto=ESTADOS[e.estado][1],
                                descripcion=e.descripcion, fuente=e.fuente_orden) for e in c.eventos],
    )


def causas_publicadas(db: Session, parl_id: int) -> list[Causa]:
    return (db.query(Causa).options(selectinload(Causa.fuentes), selectinload(Causa.eventos))
            .filter(Causa.parliamentarian_id == parl_id, Causa.publicado.is_(True))
            .order_by(Causa.fecha_estado.desc().nullslast(), Causa.id.desc()).all())


def conteo(db: Session, parl_id: int) -> CausasConteo:
    n = CausasConteo()
    for (estado,) in db.query(Causa.estado).filter(Causa.parliamentarian_id == parl_id, Causa.publicado.is_(True)):
        g = grupo(estado)
        setattr(n, g, getattr(n, g) + 1)
    return n


@router.get("/parlamentarios/{parl_id}/causas", response_model=CausasOut,
            summary="Causas judiciales, electorales y constitucionales, con estado procesal y fuentes")
def ver_causas(parl_id: int, db: Session = Depends(get_db)):
    if not db.get(Parliamentarian, parl_id):
        raise HTTPException(status_code=404, detail="Parlamentario no encontrado")
    items = [causa_out(c) for c in causas_publicadas(db, parl_id)]
    n = CausasConteo()
    for i in items:
        setattr(n, i.grupo, getattr(n, i.grupo) + 1)
    return CausasOut(parliamentarian_id=parl_id, aviso=AVISO, conteo=n, items=items)
