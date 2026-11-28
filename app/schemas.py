from datetime import date, datetime
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class LoginSchema(BaseModel):
    username: str = Field(examples=["sample@mail.com"])
    password: str = Field(examples=["123456"])


class RefreshTokenSchema(BaseModel):
    refresh_token: str


class ChangePasswordSchema(BaseModel):
    new_password: str = Field(min_length=8, max_length=72)


class RestorePasswordSchema(BaseModel):
    username: str = Field(examples=["sample@mail.com"])


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


DistrictVote = Literal["diputado", "otro", "no_voto", "no_responde"]
VOTO_DESC = ("A quién votó en la última elección de diputados: 'diputado' (uno de los electos, ver "
             "voted_parliamentarian_id), 'otro' (un candidato que no salió), 'no_voto' o 'no_responde'")


class RegisterSchema(BaseModel):
    fiscal_id: str = Field(description="RUT, con o sin puntos", examples=["12.345.678-5"])
    names: str = Field(min_length=1, max_length=100)
    last_names: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", examples=["sample@mail.com"])
    password: str = Field(min_length=8, max_length=72)
    phone_number: Optional[str] = Field(None, examples=["+56912345678"])
    commune_id: Optional[int] = Field(None, description="Numero de /catalogos/comunas")
    district_vote: Optional[DistrictVote] = Field(None, description=VOTO_DESC)
    voted_parliamentarian_id: Optional[int] = Field(None, description="Id (de /parlamentarios) del diputado que votó")


class UserPreferencesSchema(BaseModel):
    """Al guardar, solo se cambian los campos enviados."""
    commune_id: Optional[int] = None
    district_vote: Optional[DistrictVote] = Field(None, description=VOTO_DESC)
    voted_parliamentarian_id: Optional[int] = None

    model_config = ConfigDict(from_attributes=True)


class UserSchema(BaseModel):
    id: int
    is_admin: bool = False
    fiscal_id: str
    names: str
    last_names: str
    email: Optional[str] = None
    phone_number: Optional[str] = None
    nationality: Optional[str] = None
    photo_url: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    preferences: Optional[UserPreferencesSchema] = None
    suspended_until: Optional[datetime] = Field(None, description="Suspendida hasta esta fecha: no puede publicar")
    suspension_reason: Optional[str] = None
    official_parliamentarian_id: Optional[int] = Field(None, description="Cuenta oficial verificada de este parlamentario")

    model_config = ConfigDict(from_attributes=True)


# --- Parlamentarios ------------------------------------------------------------

class PartyOut(BaseModel):
    id: int
    name: str
    alias: Optional[str] = None
    logo_url: Optional[str] = Field(None, description="PNG del logo (Wikimedia Commons)")
    logo_license: Optional[str] = None
    logo_author: Optional[str] = None
    logo_source_url: Optional[str] = Field(None, description="Página del archivo en Commons (autor y licencia)")
    bloque: Optional[Literal["oficialismo", "oposicion", "independiente"]] = Field(
        None, description="Frente al gobierno actual (app/data/bloques.json, con su criterio y fuentes); null: sin clasificar")

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _con_bloque(self):
        if self.bloque is None:
            from app.bloques import bloque_de
            self.bloque = bloque_de(self.alias)
        return self


class PartyWithCount(PartyOut):
    diputados: int = 0
    senadores: int = 0


class RatingSummary(BaseModel):
    promedio: Optional[float] = None
    cantidad: int = 0
    distribucion: dict[int, int] = {}


class ParliamentarianOut(BaseModel):
    id: int
    chamber: str
    external_id: int
    full_name: str
    first_name: str
    last_name: str
    second_last_name: Optional[str] = None
    gender: Optional[str] = None
    party: Optional[PartyOut] = None
    region: Optional[str] = None
    district: Optional[str] = None
    current: bool
    photo_url: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class AsistenciaResumen(BaseModel):
    """Asistencia a sesiones de Sala (solo diputados). porcentaje = asistencias / sesiones × 100."""
    sesiones: int = 0
    asistencias: int = 0
    inasistencias: int = 0
    justificadas: int = Field(0, description="Inasistencias con una justificación registrada por la Cámara")
    sin_justificar: int = 0
    porcentaje: Optional[float] = Field(None, description="% de asistencia; null si aún no hay sesiones cargadas")
    desde: Optional[date] = Field(None, description="Fecha de la primera sesión considerada")
    hasta: Optional[date] = Field(None, description="Fecha de la última sesión considerada")


class ParliamentarianDetail(ParliamentarianOut):
    birth_date: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    description: Optional[str] = None
    wikipedia_url: Optional[str] = None
    licencia_descripcion: Optional[str] = None
    calificacion: RatingSummary = RatingSummary()
    calificacion_distrito: Optional[RatingSummary] = Field(
        None, description="Solo diputados: notas de quienes viven en su distrito (según la comuna de su cuenta)")
    comentarios: int = 0
    asistencia: Optional[AsistenciaResumen] = Field(None, description="Solo diputados; detalle en /parlamentarios/{id}/asistencia")
    causas: Optional["CausasConteo"] = Field(None, description="Causas publicadas por grupo; detalle en /parlamentarios/{id}/causas")


class InasistenciaOut(BaseModel):
    sesion_id: int
    numero: Optional[int] = None
    fecha: datetime
    tipo_sesion: Optional[str] = None
    justificada: bool
    justificacion: Optional[str] = Field(None, description="Nombre de la justificación según la Cámara; null si no la hay")
    justificacion_id: Optional[int] = None
    rebaja_asistencia: Optional[bool] = Field(None, description="Marca RebajaAsistencia de la Cámara para esa justificación")
    rebaja_quorum: Optional[bool] = Field(None, description="Marca RebajaQuorum de la Cámara para esa justificación")
    fuente_url: str = Field(description="Dato oficial: WSSala retornarSesionAsistencia de esa sesión")


class JustificacionConteo(BaseModel):
    justificacion: str
    cantidad: int


class AsistenciaDetalle(AsistenciaResumen):
    parlamentario_id: int
    actualizado: Optional[datetime] = None
    por_justificacion: list[JustificacionConteo] = []
    inasistencias_detalle: list[InasistenciaOut] = []
    fuente: str = "Cámara de Diputadas y Diputados, opendata.camara.cl (WSSala)"


class AsistenciaDiputado(AsistenciaResumen):
    parlamentario: ParliamentarianOut


# --- Comentarios y calificaciones ---------------------------------------------------

class CommentIn(BaseModel):
    text: str = Field(min_length=1, max_length=1000)


class CommentOut(BaseModel):
    id: int
    parliamentarian_id: Optional[int] = Field(None, description="Comentario sobre un parlamentario")
    boletin: Optional[str] = Field(None, description="Comentario sobre un proyecto de ley")
    votacion_id: Optional[int] = Field(None, description="Comentario sobre una votación de Sala")
    autor: str
    autor_id: int  # para bloquearlo: POST /usuarios/{autor_id}/bloquear
    es_mio: bool = False
    text: str
    created_at: datetime
    updated_at: Optional[datetime] = None
    del_distrito: bool = Field(False, description="El autor vive en el distrito del diputado (según su comuna)")
    en_revision: bool = Field(False, description="Retenido por el filtro: solo lo ve su autor hasta que se apruebe")
    parent_id: Optional[int] = Field(None, description="Si es una respuesta: el comentario al que responde")
    utiles: int = Field(0, description="Personas a las que les sirvió («me sirve»)")
    me_sirve: bool = Field(False, description="Si quien consulta marcó «me sirve»")
    respuestas: list["CommentOut"] = Field([], description="Respuestas visibles, las más antiguas primero")
    es_oficial: bool = Field(False, description="Lo escribió la cuenta oficial verificada de un parlamentario")
    oficial_de: Optional[str] = Field(None, description="Nombre del parlamentario de la cuenta oficial")
    oculto: bool = Field(False, description="Ocultado por la moderación (solo su autor lo ve)")
    motivo_oculto: Optional[str] = None


ReportReason = Literal["spam", "ofensivo", "acoso", "otro"]


class CommentReportIn(BaseModel):
    motivo: ReportReason
    detalle: Optional[str] = Field(None, max_length=500)


class BlockedUserOut(BaseModel):
    id: int
    nombre: str
    bloqueado_at: datetime


class DeleteAccountIn(BaseModel):
    password: str = Field(description="Contraseña actual, para confirmar")


class CommentReportOut(BaseModel):
    id: int
    comment_id: int
    comentario: str
    autor: str
    autor_id: int
    comentario_oculto: bool
    reportes_del_comentario: int
    motivo: ReportReason
    detalle: Optional[str] = None
    status: str
    created_at: datetime


class ReportDecisionIn(BaseModel):
    status: Literal["resuelto", "descartado"]
    ocultar_comentario: Optional[bool] = Field(None, description="true oculta el comentario; false lo vuelve a mostrar")


class RatingIn(BaseModel):
    score: int = Field(ge=1, le=5)


class RatingOut(BaseModel):
    parliamentarian_id: int
    score: int
    resumen: RatingSummary
    resumen_distrito: Optional[RatingSummary] = None


# --- Encuestas ---------------------------------------------------------------------

QuestionKind = Literal["si_no", "escala", "opcion", "texto"]


class QuestionIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    kind: QuestionKind
    options: Optional[list[str]] = None
    required: bool = True


class SurveyIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: Optional[str] = None
    per_parliamentarian: bool = True
    active: bool = True
    questions: list[QuestionIn] = Field(min_length=1)


class QuestionOut(QuestionIn):
    id: int
    position: int

    model_config = ConfigDict(from_attributes=True)


class SurveyOut(BaseModel):
    id: int
    title: str
    description: Optional[str] = None
    per_parliamentarian: bool
    active: bool
    questions: list[QuestionOut]

    model_config = ConfigDict(from_attributes=True)


class AnswerIn(BaseModel):
    question_id: int
    value: str = Field(min_length=1, max_length=1000, description="si/no, 1-5, una opción o texto")


class SurveyResponseIn(BaseModel):
    parliamentarian_id: Optional[int] = None
    answers: list[AnswerIn] = Field(min_length=1)


class PartyLogoIn(BaseModel):
    logo_url: Optional[str] = None
    logo_license: Optional[str] = None
    logo_author: Optional[str] = None
    logo_source_url: Optional[str] = None


class MiDistritoOut(BaseModel):
    commune_id: Optional[int] = None
    distrito: Optional[int] = None
    district_vote: Optional[DistrictVote] = None
    voted_parliamentarian_id: Optional[int] = None
    diputados: list[ParliamentarianOut] = []


# --- Patrimonio (InfoProbidad) ----------------------------------------------------------

class PatrimonioItem(BaseModel):
    titulo: str = Field(..., description="Comuna del inmueble, marca del vehículo, razón social, emisor o acreedor")
    detalle: Optional[str] = None
    monto: Optional[float] = Field(None, description="CLP: avalúo fiscal, valor libro, valor corriente o monto adeudado")
    porcentaje: Optional[float] = Field(None, description="% de propiedad, si se declara")
    fecha_adquisicion: Optional[date] = None


class PatrimonioTotales(BaseModel):
    inmuebles: float = 0
    vehiculos: float = 0
    sociedades: float = 0
    valores: float = 0
    otros_bienes: float = 0
    pasivos: float = 0
    activos: float = 0
    patrimonio_neto: float = Field(0, description="activos − pasivos, con los valores declarados (no comerciales)")


class PatrimonioOut(BaseModel):
    parliamentarian_id: int
    declaracion_id: int
    fecha: Optional[date] = None
    tipo: Optional[str] = None
    fuente_url: str
    licencia: str
    advertencia: str = ("Montos declarados por el propio diputado: avalúo fiscal de inmuebles y vehículos, valor libro "
                        "de sociedades y valor corriente de instrumentos. En bienes compartidos se suma solo su porcentaje. "
                        "El valor comercial suele ser mayor.")
    renta_bruta_mensual: Optional[float] = None
    totales: PatrimonioTotales
    inmuebles: list[PatrimonioItem] = []
    vehiculos: list[PatrimonioItem] = []
    sociedades: list[PatrimonioItem] = []
    valores: list[PatrimonioItem] = []
    otros_bienes: list[PatrimonioItem] = []
    pasivos: list[PatrimonioItem] = []
    datos: Optional[dict] = Field(None, description="JSON original de InfoProbidad (solo con ?incluir_fuente=true)")


class PatrimonioRankingItem(BaseModel):
    parlamentario: ParliamentarianOut
    declaracion_id: int
    fecha: Optional[date] = None
    totales: PatrimonioTotales


# --- Resumen simple de un proyecto ----------------------------------------------------

Punto = Annotated[str, Field(min_length=3, max_length=300)]


class CifraClave(BaseModel):
    etiqueta: str = Field(..., min_length=1, max_length=80, examples=["Gasto total"])
    valor: str = Field(..., min_length=1, max_length=80, examples=["$ 85 billones"])


class ResumenProyectoIn(BaseModel):
    en_una_frase: str = Field(..., min_length=10, max_length=300,
                              examples=["Define cuánto dinero puede gastar el Estado en 2027 y en qué."])
    que_cambia: list[Punto] = Field(..., min_length=1, max_length=6)
    a_quien_afecta: list[Punto] = Field(default_factory=list, max_length=6)
    cifras: list[CifraClave] = Field(default_factory=list, max_length=6)
    fuente_url: Optional[str] = Field(None, max_length=500)
    fuente_nombre: Optional[str] = Field(None, max_length=200)


class ResumenProyectoOut(ResumenProyectoIn):
    boletin: str
    actualizado_at: datetime

    model_config = {"from_attributes": True}


# --- Comisiones ---------------------------------------------------------------------

class ComisionOut(BaseModel):
    id: int
    nombre: str
    alias: Optional[str] = None
    tipo: Optional[str] = None
    fecha_inicio: Optional[datetime] = None
    fecha_termino: Optional[datetime] = None
    correo: Optional[str] = None
    telefono: Optional[str] = None
    presidente: Optional[ParliamentarianOut] = None
    integrantes: int = 0
    sesiones_anno: int = Field(0, description="Sesiones en el año consultado")
    ultima_sesion: Optional[datetime] = None
    fuente_url: Optional[str] = None


class ComisionIntegranteOut(BaseModel):
    parlamentario: ParliamentarianOut
    es_presidente: bool = False
    desde: Optional[datetime] = None


class ComisionSesionOut(BaseModel):
    id: int
    numero: Optional[int] = None
    tipo: Optional[str] = None
    estado: Optional[str] = None
    fecha_inicio: Optional[datetime] = None
    fecha_termino: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ComisionDetalle(ComisionOut):
    miembros: list[ComisionIntegranteOut] = []
    sesiones: list[ComisionSesionOut] = Field([], description="Las más recientes primero")
    nota: str = "La Cámara no publica la asistencia ni los temas de las sesiones de comisión."


class ComisionDeParlamentario(BaseModel):
    id: int
    nombre: str
    alias: Optional[str] = None
    tipo: Optional[str] = None
    es_presidente: bool = False
    desde: Optional[datetime] = None


# --- Rankings de participación ------------------------------------------------------

class RankingNotaItem(BaseModel):
    posicion: int
    parlamentario: ParliamentarianOut
    promedio: float
    cantidad: int
    nota_ajustada: float = Field(description="Promedio bayesiano: acerca al promedio general a quien tiene pocas notas; el ranking se ordena por esta")


class RankingComentariosItem(BaseModel):
    posicion: int
    parlamentario: ParliamentarianOut
    personas: int = Field(description="Personas distintas que comentaron (criterio del ranking)")
    comentarios: int


class RankingNotaOut(BaseModel):
    minimo_calificaciones: int = Field(1, description="Compatibilidad: entra todo diputado con al menos una")
    promedio_general: Optional[float] = None
    items: list[RankingNotaItem]


class RankingComentariosOut(BaseModel):
    items: list[RankingComentariosItem]


# --- Gastos (transparencia) -----------------------------------------------------------

GastoTipo = Literal["operacionales", "pasajes_aereos"]


class GastoIn(BaseModel):
    diputado_id: Optional[int] = Field(None, description="Id de la Cámara (prmId en camara.cl)")
    diputado: Optional[str] = Field(None, description="Nombre, si no viene el Id (p. ej. «Vergara, Diego»)")
    anno: int = Field(ge=2000, le=2100)
    mes: int = Field(ge=1, le=12)
    tipo: GastoTipo = "operacionales"
    categoria: str = Field(min_length=1, max_length=200)
    monto: int = Field(ge=0)


class GastosImportIn(BaseModel):
    gastos: list[GastoIn]
    fuente: Optional[str] = Field(None, max_length=300, description="De dónde salen (URL o N° de solicitud)")


class GastosImportOut(BaseModel):
    filas: int
    meses: int = Field(description="Pares diputado/mes reemplazados")
    sin_identificar: list[str] = []


class GastoCategoria(BaseModel):
    categoria: str
    monto: int


class GastoMes(BaseModel):
    anno: int
    mes: int
    tipo: str
    total: int
    categorias: list[GastoCategoria]


class GastoResumenOut(BaseModel):
    total: int
    meses: int
    promedio_mensual: int
    incluye: Optional[str] = None
    url_ficha: Optional[str] = None
    fuente: str
    atribucion: Optional[str] = None
    licencia: Optional[str] = None
    licencia_url: Optional[str] = None
    metodologia_url: Optional[str] = None
    datos_al: Optional[datetime] = None


class GastosParlamentarioOut(BaseModel):
    parlamentario_id: int
    total: int
    meses: list[GastoMes]
    por_categoria: list[GastoCategoria]
    desde: Optional[str] = None
    hasta: Optional[str] = None
    actualizado: Optional[datetime] = None
    fuente_url: Optional[str] = None
    resumen: Optional[GastoResumenOut] = Field(None, description="Total del período de otra fuente (sin desglose)")
    nota: str = ("La Cámara publica los gastos operacionales con dos meses de desfase. "
                 "Fuente: Transparencia Activa, camara.cl.")


class GastoRankingItem(BaseModel):
    posicion: int
    parlamentario: ParliamentarianOut
    total: int
    meses: int
    promedio_mensual: int
    # agregados después (la app publicada los ignora): de dónde sale el total
    origen: Literal["detalle", "resumen"] = Field("detalle", description="detalle: suma de los meses cargados; "
                                                  "resumen: total del período de otra fuente")
    url_ficha: Optional[str] = None
    incluye: Optional[str] = None
    atribucion: Optional[str] = None
    licencia: Optional[str] = None
    licencia_url: Optional[str] = None


class GastosResumenImportOut(BaseModel):
    cargados: int
    sin_identificar: list[str] = []


# --- Causas judiciales ----------------------------------------------------------------

from app.causas import AMBITOS, ESTADOS, ROLES, TERMINALES, grupo as _grupo_estado  # noqa: E402

Ambito = Literal[AMBITOS]
EstadoCausa = Literal[tuple(ESTADOS)]
RolDiputado = Literal[ROLES]
GrupoCausa = Literal["en_curso", "sin_condena", "salida_alternativa", "condena"]
UrlFuente = Annotated[str, Field(min_length=10, max_length=500, pattern=r"^https?://")]


class CausaFuenteIn(BaseModel):
    url: UrlFuente
    archivo_url: Optional[UrlFuente] = None
    emisor: str = Field(..., min_length=2, max_length=150, examples=["Fiscalía de Chile"])
    tipo: Literal["oficial", "prensa"]
    titulo: Optional[str] = Field(None, max_length=300)
    fecha_publicacion: Optional[date] = None
    respalda: Optional[str] = Field(None, max_length=300, examples=["Formalización del 12-03-2025"])


class CausaEventoIn(BaseModel):
    fecha: date
    estado: EstadoCausa
    descripcion: str = Field(..., min_length=5, max_length=500)
    fuente: Optional[int] = Field(None, ge=0, description="Posición (desde 0) de la fuente en `fuentes`")


class CausaIn(BaseModel):
    clave: str = Field(..., pattern=r"^[a-z0-9][a-z0-9-]{1,79}$", examples=["caso-x-2024"])
    ambito: Ambito
    titulo: str = Field(..., min_length=10, max_length=200)
    resumen: str = Field(..., min_length=20, max_length=800)
    delitos_o_materia: Optional[str] = Field(None, max_length=300)
    rol_del_diputado: RolDiputado
    estado: EstadoCausa
    sentencia_firme: Optional[bool] = Field(None, description="Obligatorio para publicar un estado terminal")
    tribunal: Optional[str] = Field(None, max_length=200)
    rol_causa: Optional[str] = Field(None, max_length=100, description="ROL, RIT o RUC")
    fecha_inicio: Optional[date] = None
    fecha_estado: Optional[date] = None
    hechos_anteriores_al_cargo: bool = False
    verificado_at: date
    publicado: bool = False
    revisado_por: Optional[str] = Field(None, max_length=100)
    fuentes: list[CausaFuenteIn] = Field(..., min_length=1, max_length=15)
    eventos: list[CausaEventoIn] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def _reglas(self):
        if self.publicado and self.estado in TERMINALES and self.sentencia_firme is None:
            raise ValueError("para publicar un estado terminal hace falta sentencia_firme")
        if self.estado not in TERMINALES and self.sentencia_firme is not None:
            raise ValueError("sentencia_firme solo aplica a estados terminales")
        oficiales = any(f.tipo == "oficial" for f in self.fuentes)
        if _grupo_estado(self.estado) == "condena" and not oficiales:
            raise ValueError("una condena o sanción necesita al menos una fuente oficial")
        medios = {f.emisor.strip().lower() for f in self.fuentes if f.tipo == "prensa"}
        if self.publicado and not oficiales and len(medios) < 2:
            raise ValueError("para publicar hace falta una fuente oficial o dos medios de prensa distintos")
        if self.publicado and not self.revisado_por:
            raise ValueError("para publicar hace falta revisado_por")
        for e in self.eventos:
            if e.fuente is not None and e.fuente >= len(self.fuentes):
                raise ValueError(f"el evento del {e.fecha} cita una fuente que no existe")
        if self.fecha_inicio and self.fecha_estado and self.fecha_estado < self.fecha_inicio:
            raise ValueError("fecha_estado es anterior a fecha_inicio")
        return self


class CausasDiputadoIn(BaseModel):
    """Contenido de app/data/causas/<external_id>.json: reemplaza todas las causas del diputado."""
    diputado_id: Optional[int] = Field(None, description="Id de la Cámara; si viene, debe coincidir con la ruta")
    nombre: Optional[str] = Field(None, description="Solo para leer el archivo; no se guarda")
    causas: list[CausaIn] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _claves_unicas(self):
        claves = [c.clave for c in self.causas]
        if len(claves) != len(set(claves)):
            raise ValueError("hay claves repetidas")
        return self


class CausaFuenteOut(CausaFuenteIn):
    model_config = {"from_attributes": True}


class CausaEventoOut(BaseModel):
    fecha: date
    estado: EstadoCausa
    estado_texto: str
    descripcion: str
    fuente: Optional[int] = None


class CausaOut(BaseModel):
    id: int
    clave: str
    ambito: Ambito
    titulo: str
    resumen: str
    delitos_o_materia: Optional[str] = None
    rol_del_diputado: RolDiputado
    estado: EstadoCausa
    estado_texto: str
    grupo: GrupoCausa
    grupo_texto: str
    sentencia_firme: Optional[bool] = None
    tribunal: Optional[str] = None
    rol_causa: Optional[str] = None
    fecha_inicio: Optional[date] = None
    fecha_estado: Optional[date] = None
    hechos_anteriores_al_cargo: bool
    verificado_at: date
    verificacion_vencida: bool = Field(..., description="Sin reverificar hace más de 90 días: mostrar «estado verificado al …»")
    sin_confirmacion_oficial: bool
    fuentes: list[CausaFuenteOut]
    eventos: list[CausaEventoOut]


class CausasConteo(BaseModel):
    en_curso: int = 0
    sin_condena: int = 0
    salida_alternativa: int = 0
    condena: int = 0


class CausasOut(BaseModel):
    parliamentarian_id: int
    aviso: str
    conteo: CausasConteo
    items: list[CausaOut]


class CausasImportOut(BaseModel):
    parliamentarian_id: int
    guardadas: int
    publicadas: int


ParliamentarianDetail.model_rebuild()
