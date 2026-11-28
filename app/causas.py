"""Causas judiciales, electorales y constitucionales de los parlamentarios.

Carga curada: cada caso se escribe como JSON (app/data/causas/<external_id>.json), lo revisa una persona y se
sube con PUT /admin/diputados/{diputado_id}/causas. Reglas (docs/causas_judiciales_propuesta.md):

- Acusación no es condena: cada estado pertenece a un grupo y la app los muestra separados.
- Para publicar un caso hace falta al menos una fuente oficial y el nombre de quien lo revisó.
- Los estados terminales dicen si la resolución está firme.
- Un caso no reverificado en 90 días se marca como tal.
"""
from datetime import date, timedelta

AMBITOS = ("penal", "electoral", "constitucional", "administrativo", "etica")
ROLES = ("investigado", "querellado", "formalizado", "acusado", "requerido", "sancionado")

# estado → (grupo, texto para mostrar)
ESTADOS = {
    "denuncia_o_querella": ("en_curso", "Denuncia o querella presentada"),
    "investigacion": ("en_curso", "En investigación"),
    "desafuero_solicitado": ("en_curso", "Desafuero solicitado"),
    "desafuero_aprobado": ("en_curso", "Desafuero aprobado"),
    "formalizado": ("en_curso", "Formalizado"),
    "acusado": ("en_curso", "Acusado"),
    "en_juicio": ("en_curso", "En juicio"),
    "procedimiento_sancionatorio": ("en_curso", "Procedimiento sancionatorio en curso"),
    "recurso_pendiente": ("en_curso", "Recurso pendiente"),
    "desafuero_rechazado": ("sin_condena", "Desafuero rechazado"),
    "sobreseido": ("sin_condena", "Sobreseído"),
    "absuelto": ("sin_condena", "Absuelto"),
    "archivado": ("sin_condena", "Archivado"),
    "no_perseverar": ("sin_condena", "Fiscalía decidió no perseverar"),
    "requerimiento_rechazado": ("sin_condena", "Requerimiento rechazado"),
    "suspension_condicional": ("salida_alternativa", "Suspensión condicional del procedimiento"),
    "acuerdo_reparatorio": ("salida_alternativa", "Acuerdo reparatorio"),
    "condenado": ("condena", "Condenado"),
    "sancion_administrativa": ("condena", "Sancionado"),
    "cesado_en_el_cargo": ("condena", "Cesado en el cargo"),
}
GRUPOS = {
    "en_curso": "En curso",
    "sin_condena": "Terminó sin condena",
    "salida_alternativa": "Salida alternativa (no es condena)",
    "condena": "Condena o sanción",
}
# estados en que la causa terminó (o terminó en esa instancia) y hay que decir si la resolución está firme
TERMINALES = {e for e, (g, _) in ESTADOS.items() if g != "en_curso"}
DIAS_VERIFICACION = 90

AVISO = ("Información tomada de las fuentes citadas en cada caso. Una denuncia, investigación, formalización o "
         "acusación no significa culpabilidad: toda persona se presume inocente mientras no exista una sentencia "
         "condenatoria firme. Si un dato está desactualizado o es incorrecto, repórtalo y lo revisaremos.")


def grupo(estado: str) -> str:
    return ESTADOS[estado][0]


def verificacion_vencida(verificado_at: date, hoy: date | None = None) -> bool:
    return (hoy or date.today()) - verificado_at > timedelta(days=DIAS_VERIFICACION)


def guardar_causas(db, parl, datos) -> dict:
    """Reemplaza todas las causas de un parlamentario por las de `datos` (schemas.CausasDiputadoIn)."""
    from app.models import Causa, CausaEvento, CausaFuente

    db.query(Causa).filter(Causa.parliamentarian_id == parl.id).delete()
    db.flush()
    for c in datos.causas:
        valores = c.model_dump(exclude={"fuentes", "eventos"})
        causa = Causa(parliamentarian_id=parl.id, **valores)
        causa.fuentes = [CausaFuente(orden=i, **f.model_dump()) for i, f in enumerate(c.fuentes)]
        causa.eventos = [CausaEvento(fecha=e.fecha, estado=e.estado, descripcion=e.descripcion, fuente_orden=e.fuente)
                         for e in c.eventos]
        db.add(causa)
    db.commit()
    return {"parliamentarian_id": parl.id, "guardadas": len(datos.causas),
            "publicadas": sum(1 for c in datos.causas if c.publicado)}


CARPETA_CAUSAS = __import__("pathlib").Path(__file__).parent / "data" / "causas"


def cargar_causas_del_repo(db, carpeta=CARPETA_CAUSAS) -> list[str]:
    """Al iniciar la API: guarda las causas de app/data/causas/<external_id>.json que tengan al menos un caso
    publicado, en la ficha vigente de ese diputado. Los archivos son la fuente: reemplazan lo que haya."""
    import json
    import logging

    from app.models import Parliamentarian
    from app.schemas import CausasDiputadoIn

    log = logging.getLogger(__name__)
    cargados = []
    for f in sorted(carpeta.glob("*.json")):
        try:
            d = json.loads(f.read_text())
            d.pop("_por_verificar", None)
            if not any(c.get("publicado") for c in d.get("causas", [])):
                continue
            datos = CausasDiputadoIn.model_validate(d)
            parl = (db.query(Parliamentarian)
                    .filter_by(chamber="diputado", external_id=datos.diputado_id, current=True).first())
            if not parl:
                log.warning("Causas de %s: no hay ficha vigente con Id %s", f.name, datos.diputado_id)
                continue
            guardar_causas(db, parl, datos)
            cargados.append(f.stem)
        except Exception:
            db.rollback()
            log.exception("No se pudieron cargar las causas de %s", f.name)
    return cargados
