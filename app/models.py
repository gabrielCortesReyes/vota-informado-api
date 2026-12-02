"""Tablas propias de la app.

Los datos legislativos (proyectos, votaciones, sesiones) se leen en vivo de la Cámara.
En la base se guardan: usuarios, un padrón de parlamentarios y partidos (para poder
comentarlos, calificarlos y asociarles encuestas) y la participación de los usuarios.
"""
from sqlalchemy import (JSON, TIMESTAMP, BigInteger, Boolean, CheckConstraint, Column, Date, ForeignKey, Index, Integer,
                        String, Text,
                        UniqueConstraint, func)
from sqlalchemy.orm import relationship

from app.database import Base



# --- Usuarios -------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    fiscal_id = Column(String, nullable=False, unique=True)  # RUT normalizado: 12345678-5
    names = Column(String, nullable=False)
    last_names = Column(String, nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    is_admin = Column(Boolean, nullable=False, default=False)
    nationality = Column(String, nullable=True)
    email = Column(String, nullable=True)
    phone_number = Column(String, nullable=True)
    photo_url = Column(String(200), nullable=True)
    date_of_birth = Column(TIMESTAMP, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    modified_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())
    deleted_at = Column(TIMESTAMP, nullable=True)
    # Moderación: mientras dure no puede publicar (comentar, calificar, responder)
    suspended_until = Column(TIMESTAMP, nullable=True)
    suspension_reason = Column(String(300), nullable=True)
    # Cuenta oficial (verificada por un admin) de un parlamentario o su equipo
    official_parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=True)

    credentials = relationship("UserCredentials", back_populates="user", uselist=False)
    official_parliamentarian = relationship("Parliamentarian", foreign_keys=[official_parliamentarian_id])
    preferences = relationship("UserPreferences", back_populates="user", uselist=False)

    @property
    def display_name(self) -> str:
        """Nombre público en comentarios: 'Gabriel C.'"""
        first = (self.names or "").split()[0] if self.names else ""
        initial = (self.last_names or " ")[0]
        return f"{first} {initial}.".strip()


class UserCredentials(Base):
    __tablename__ = "user_credentials"

    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    username = Column(String, nullable=False, unique=True)
    hashed_password = Column(String, nullable=False)
    failed_attempts = Column(Integer, default=0)
    last_failed_attempt = Column(TIMESTAMP, nullable=True)
    has_change_password = Column(Boolean, default=False)  # True = debe cambiar su clave
    password_last_updated_at = Column(TIMESTAMP, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    modified_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())
    deleted_at = Column(TIMESTAMP, nullable=True)

    user = relationship("User", back_populates="credentials")


class UserPreferences(Base):
    __tablename__ = "user_preferences"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    commune_id = Column(Integer, nullable=True)  # "Numero" de /catalogos/comunas
    district = Column(Integer, nullable=True)  # distrito de esa comuna (1-28), para la opinión «del distrito»
    # A quién votó en la última elección de diputados de su distrito
    district_vote = Column(String(20), nullable=True)  # "diputado" | "otro" | "no_voto" | "no_responde"
    voted_parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=True)

    voted_parliamentarian = relationship("Parliamentarian")

    user = relationship("User", back_populates="preferences")


# --- Padrón de parlamentarios -----------------------------------------------------

class Party(Base):
    __tablename__ = "parties"

    id = Column(Integer, primary_key=True)
    external_id = Column(String(20), nullable=True, unique=True)  # Id del partido en la Cámara (sigla, p. ej. "PC")
    name = Column(String(150), nullable=False, unique=True)
    alias = Column(String(30), nullable=True)
    # Logo desde Wikidata (P154) / Wikimedia Commons, con su licencia y autor
    logo_url = Column(String(500), nullable=True)
    logo_license = Column(String(100), nullable=True)
    logo_author = Column(String(300), nullable=True)
    logo_source_url = Column(String(500), nullable=True)
    logo_checked_at = Column(TIMESTAMP, nullable=True)

    parliamentarians = relationship("Parliamentarian", back_populates="party")


class Parliamentarian(Base):
    __tablename__ = "parliamentarians"
    __table_args__ = (UniqueConstraint("chamber", "external_id"),)

    id = Column(Integer, primary_key=True)
    chamber = Column(String(10), nullable=False)          # "diputado" | "senador"
    external_id = Column(Integer, nullable=False)          # Id Cámara (diputados) o PARLID Senado
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    second_last_name = Column(String(100), nullable=True)
    gender = Column(String(20), nullable=True)
    birth_date = Column(String(30), nullable=True)
    party_id = Column(Integer, ForeignKey("parties.id"), nullable=True)
    region = Column(String(150), nullable=True)
    district = Column(String(150), nullable=True)          # distrito o circunscripción
    email = Column(String(150), nullable=True)
    phone = Column(String(50), nullable=True)
    current = Column(Boolean, nullable=False, default=True)  # en ejercicio
    description = Column(Text, nullable=True)              # resumen de Wikipedia
    wikipedia_url = Column(String(300), nullable=True)
    photo_url = Column(String(500), nullable=True)
    wikipedia_checked_at = Column(TIMESTAMP, nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())

    party = relationship("Party", back_populates="parliamentarians")

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.first_name, self.last_name, self.second_last_name) if p)


# --- Asistencia a la Sala (WSSala) -------------------------------------------------

class SalaSession(Base):
    """Sesión de Sala de la Cámara (Id = Id de la Cámara)."""
    __tablename__ = "sala_sessions"

    id = Column(Integer, primary_key=True, autoincrement=False)
    numero = Column(Integer, nullable=True)
    fecha_inicio = Column(TIMESTAMP, nullable=False, index=True)
    fecha_termino = Column(TIMESTAMP, nullable=True)
    tipo = Column(String(50), nullable=True)      # Ordinaria | Especial | Congreso Pleno
    estado = Column(String(50), nullable=True)    # Celebrada | Citada
    asistencia_cargada = Column(Boolean, nullable=False, default=False)
    updated_at = Column(TIMESTAMP, server_default=func.current_timestamp(), onupdate=func.current_timestamp())

    asistencias = relationship("SalaAttendance", back_populates="session", cascade="all, delete-orphan")


class SalaAttendance(Base):
    """Asistencia de un diputado a una sesión, con la justificación si no asistió."""
    __tablename__ = "sala_attendance"
    __table_args__ = (UniqueConstraint("session_id", "diputado_id"),
                      Index("ix_sala_attendance_diputado", "diputado_id", "asistio"))

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("sala_sessions.id", ondelete="CASCADE"), nullable=False)
    diputado_id = Column(Integer, nullable=False)  # Id de la Cámara = Parliamentarian.external_id
    asistio = Column(Boolean, nullable=False)
    tipo_asistencia = Column(String(50), nullable=True)   # "Asiste" | "No Asiste"
    justificacion_id = Column(Integer, nullable=True)
    justificacion = Column(String(200), nullable=True)    # p. ej. "Licencia médica (Art. 42)"
    rebaja_asistencia = Column(Boolean, nullable=True)
    rebaja_quorum = Column(Boolean, nullable=True)

    session = relationship("SalaSession", back_populates="asistencias")


# --- Patrimonio (InfoProbidad) ------------------------------------------------------

class PatrimonioDeclaracion(Base):
    """Declaración de intereses y patrimonio (Id = Id de InfoProbidad), con el JSON original y un resumen."""
    __tablename__ = "patrimonio_declaraciones"

    id = Column(Integer, primary_key=True, autoincrement=False)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id", ondelete="CASCADE"), nullable=False, index=True)
    fecha = Column(Date, nullable=True)          # Fecha_de_la_Declaracion
    tipo = Column(String(200), nullable=True)    # p. ej. "Actualización Periódica (Marzo)"
    datos = Column(JSON, nullable=False)         # JSON completo de InfoProbidad
    resumen = Column(JSON, nullable=False)       # app.patrimonio.normalizar(datos)
    cargada_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


# --- Proyectos de ley y sus materias (WSLegislativo) ----------------------------------

class Materia(Base):
    """Materia legislativa de la Cámara (Id = Id de la Cámara): funciona como categoría de los proyectos."""
    __tablename__ = "materias"

    id = Column(Integer, primary_key=True, autoincrement=False)
    nombre = Column(String(300), nullable=False)


class ProyectoLey(Base):
    """Moción o mensaje (Id = Id de la Cámara), con sus materias y autores tomados del detalle."""
    __tablename__ = "proyectos_ley"

    id = Column(Integer, primary_key=True, autoincrement=False)
    boletin = Column(String(20), nullable=False, unique=True)
    nombre = Column(Text, nullable=False)
    fecha_ingreso = Column(TIMESTAMP, nullable=True, index=True)
    tipo = Column(String(30), nullable=True)            # "Moción" | "Mensaje"
    camara_origen = Column(String(50), nullable=True)
    detalle_cargado_at = Column(TIMESTAMP, nullable=True)  # None = falta pedir materias y autores

    materias = relationship("Materia", secondary="proyecto_materias", order_by="Materia.nombre")
    autores = relationship("ProyectoAutor", cascade="all, delete-orphan", order_by="ProyectoAutor.orden")


class ProyectoMateria(Base):
    __tablename__ = "proyecto_materias"

    proyecto_id = Column(Integer, ForeignKey("proyectos_ley.id", ondelete="CASCADE"), primary_key=True)
    materia_id = Column(Integer, ForeignKey("materias.id", ondelete="CASCADE"), primary_key=True, index=True)


class ProyectoAutor(Base):
    """Diputado autor de una moción (diputado_id = Id de la Cámara = Parliamentarian.external_id)."""
    __tablename__ = "proyecto_autores"

    proyecto_id = Column(Integer, ForeignKey("proyectos_ley.id", ondelete="CASCADE"), primary_key=True)
    diputado_id = Column(Integer, primary_key=True, index=True)
    orden = Column(Integer, nullable=True)


class ProyectoResumen(Base):
    """Explicación en lenguaje simple de un proyecto, escrita a mano por un administrador (sin IA)."""
    __tablename__ = "proyecto_resumenes"

    boletin = Column(String(20), primary_key=True)
    en_una_frase = Column(Text, nullable=False)
    que_cambia = Column(JSON, nullable=False)             # lista de textos
    a_quien_afecta = Column(JSON, nullable=False)         # lista de textos
    cifras = Column(JSON, nullable=False)                 # [{"etiqueta", "valor"}]
    fuente_url = Column(Text, nullable=True)
    fuente_nombre = Column(String(200), nullable=True)
    actualizado_at = Column(TIMESTAMP, server_default=func.current_timestamp(),
                            onupdate=func.current_timestamp(), nullable=False)


class UserMateria(Base):
    """Materias que le interesan a un usuario."""
    __tablename__ = "user_materias"

    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    materia_id = Column(Integer, ForeignKey("materias.id", ondelete="CASCADE"), primary_key=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


# --- Participación ------------------------------------------------------------------

class Comment(Base):
    __tablename__ = "comments"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    # Sobre qué es el comentario: un parlamentario, un proyecto (boletín) o una votación de Sala
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=True, index=True)
    boletin = Column(String(20), nullable=True, index=True)
    votacion_id = Column(Integer, nullable=True, index=True)
    # Respuesta a otro comentario (un solo nivel). Sin FK: si se borra la cuenta del autor original,
    # las respuestas se marcan borradas en vez de bloquear el borrado.
    parent_id = Column(Integer, nullable=True, index=True)
    text = Column(Text, nullable=False)
    hidden = Column(Boolean, nullable=False, default=False)  # moderado por un admin
    moderation_reason = Column(String(30), nullable=True)  # por qué se ocultó (spam, ofensivo, acoso, otro); lo ve su autor
    # El filtro previo lo retuvo (insultos): oculto para los demás hasta que un admin lo apruebe
    en_revision = Column(Boolean, nullable=True, default=False)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())
    deleted_at = Column(TIMESTAMP, nullable=True)

    user = relationship("User")
    parliamentarian = relationship("Parliamentarian")


class Postura(Base):
    """¿Estás a favor de este proyecto? Una por usuario y boletín; volver a responder la reemplaza."""
    __tablename__ = "posturas"
    __table_args__ = (UniqueConstraint("user_id", "boletin"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    boletin = Column(String(20), nullable=False, index=True)
    valor = Column(String(10), nullable=False)  # a_favor | en_contra | no_se
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())


class Sancion(Base):
    """Aviso, suspensión o baja de una cuenta, con una apelación posible."""
    __tablename__ = "sanciones"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    tipo = Column(String(12), nullable=False)  # aviso | suspension | baja
    motivo = Column(String(300), nullable=False)
    hasta = Column(TIMESTAMP, nullable=True)  # suspensión
    apelacion = Column(Text, nullable=True)
    apelacion_estado = Column(String(12), nullable=True)  # pendiente | aceptada | rechazada
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    user = relationship("User")


class SolicitudOficial(Base):
    """Un parlamentario o su equipo pide que su cuenta sea oficial; un admin la verifica a mano."""
    __tablename__ = "solicitudes_oficiales"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=False)
    mensaje = Column(String(1000), nullable=True)
    estado = Column(String(12), nullable=False, default="pendiente")  # pendiente | aprobada | rechazada
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    user = relationship("User")
    parliamentarian = relationship("Parliamentarian")


class Seguimiento(Base):
    """Un proyecto que la persona sigue; visto_at = la última vez que revisó sus novedades."""
    __tablename__ = "seguimientos"
    __table_args__ = (UniqueConstraint("user_id", "boletin"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    boletin = Column(String(20), nullable=False, index=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    visto_at = Column(TIMESTAMP, nullable=True)


class CommentUseful(Base):
    """«Me sirve»: una por usuario y comentario."""
    __tablename__ = "comment_useful"
    __table_args__ = (UniqueConstraint("comment_id", "user_id"),)

    id = Column(Integer, primary_key=True)
    comment_id = Column(Integer, ForeignKey("comments.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


class CommentEdit(Base):
    """Texto anterior de un comentario editado (para moderar lo que se reportó antes de editarse)."""
    __tablename__ = "comment_edits"

    id = Column(Integer, primary_key=True)
    comment_id = Column(Integer, ForeignKey("comments.id"), nullable=False, index=True)
    previous_text = Column(Text, nullable=False)
    edited_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


class Rating(Base):
    __tablename__ = "ratings"
    __table_args__ = (
        UniqueConstraint("user_id", "parliamentarian_id"),
        CheckConstraint("score BETWEEN 1 AND 5", name="ck_rating_score"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=False, index=True)
    score = Column(Integer, nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())


class Survey(Base):
    __tablename__ = "surveys"

    id = Column(Integer, primary_key=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    per_parliamentarian = Column(Boolean, nullable=False, default=True)  # se responde por cada parlamentario
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    questions = relationship("SurveyQuestion", back_populates="survey", order_by="SurveyQuestion.position",
                             cascade="all, delete-orphan")


class SurveyQuestion(Base):
    __tablename__ = "survey_questions"

    id = Column(Integer, primary_key=True)
    survey_id = Column(Integer, ForeignKey("surveys.id"), nullable=False)
    position = Column(Integer, nullable=False, default=0)
    text = Column(String(300), nullable=False)
    kind = Column(String(20), nullable=False)  # si_no | escala | opcion | texto
    options = Column(JSON, nullable=True)      # solo para "opcion"
    required = Column(Boolean, nullable=False, default=True)

    survey = relationship("Survey", back_populates="questions")


class SurveyAnswer(Base):
    __tablename__ = "survey_answers"
    __table_args__ = (UniqueConstraint("question_id", "user_id", "parliamentarian_id"),)

    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("survey_questions.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id"), nullable=True, index=True)
    value = Column(String(1000), nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())


# --- Moderación (App Store 1.2: reportar contenido y bloquear usuarios) ---------------

class CommentReport(Base):
    """Denuncia de un comentario; una por usuario y comentario."""
    __tablename__ = "comment_reports"
    __table_args__ = (UniqueConstraint("comment_id", "reporter_id"),)

    id = Column(Integer, primary_key=True)
    comment_id = Column(Integer, ForeignKey("comments.id"), nullable=False, index=True)
    reporter_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    motivo = Column(String(20), nullable=False)  # spam | ofensivo | acoso | otro
    detalle = Column(String(500), nullable=True)
    status = Column(String(20), nullable=False, default="pendiente")  # pendiente | resuelto | descartado
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    comment = relationship("Comment")
    reporter = relationship("User")


class UserBlock(Base):
    """Un usuario deja de ver los comentarios de otro."""
    __tablename__ = "user_blocks"
    __table_args__ = (UniqueConstraint("blocker_id", "blocked_id"),)

    id = Column(Integer, primary_key=True)
    blocker_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    blocked_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    blocked = relationship("User", foreign_keys=[blocked_id])


# --- Comisiones (WSComision) --------------------------------------------------------

class Comision(Base):
    """Comisión de la Cámara (Id = Id de la Cámara). presidente_id = Id del diputado en las votaciones."""
    __tablename__ = "comisiones"

    id = Column(Integer, primary_key=True, autoincrement=False)
    nombre = Column(Text, nullable=False)              # las investigadoras superan los 400 caracteres
    alias = Column(String(150), nullable=True)
    tipo = Column(String(80), nullable=True)          # Permanente | Especial Investigadora | ...
    numero = Column(Integer, nullable=True)
    fecha_inicio = Column(TIMESTAMP, nullable=True)
    fecha_termino = Column(TIMESTAMP, nullable=True)
    correo = Column(String(150), nullable=True)
    telefono = Column(String(50), nullable=True)
    presidente_id = Column(Integer, nullable=True)    # Parliamentarian.external_id
    vigente = Column(Boolean, nullable=False, default=True)
    updated_at = Column(TIMESTAMP, server_default=func.current_timestamp(), onupdate=func.current_timestamp())

    integrantes = relationship("ComisionIntegrante", back_populates="comision", cascade="all, delete-orphan")


class ComisionIntegrante(Base):
    """Diputado integrante de una comisión (diputado_id = Parliamentarian.external_id)."""
    __tablename__ = "comision_integrantes"
    __table_args__ = (UniqueConstraint("comision_id", "diputado_id"),)

    id = Column(Integer, primary_key=True)
    comision_id = Column(Integer, ForeignKey("comisiones.id", ondelete="CASCADE"), nullable=False, index=True)
    diputado_id = Column(Integer, nullable=False, index=True)
    fecha_inicio = Column(TIMESTAMP, nullable=True)
    fecha_termino = Column(TIMESTAMP, nullable=True)

    comision = relationship("Comision", back_populates="integrantes")


class ComisionSesion(Base):
    """Sesión de una comisión (Id = Id de la Cámara). La Cámara no publica su asistencia ni sus temas."""
    __tablename__ = "comision_sesiones"

    id = Column(Integer, primary_key=True, autoincrement=False)
    comision_id = Column(Integer, ForeignKey("comisiones.id", ondelete="CASCADE"), nullable=False, index=True)
    numero = Column(Integer, nullable=True)
    tipo = Column(String(50), nullable=True)
    estado = Column(String(50), nullable=True)
    fecha_inicio = Column(TIMESTAMP, nullable=True, index=True)
    fecha_termino = Column(TIMESTAMP, nullable=True)


# --- Gastos (Transparencia Activa de la Cámara) -------------------------------------

class GastoParlamentario(Base):
    """Monto mensual de un diputado en una categoría de gasto, cargado desde los datos de transparencia.

    tipo: "operacionales" (gastos operacionales: traslación, telefonía, arriendo...) o "pasajes_aereos".
    """
    __tablename__ = "gastos_parlamentarios"
    __table_args__ = (UniqueConstraint("diputado_id", "anno", "mes", "tipo", "categoria"),
                      Index("ix_gastos_periodo", "anno", "mes"))

    id = Column(Integer, primary_key=True)
    diputado_id = Column(Integer, nullable=False, index=True)  # Parliamentarian.external_id
    anno = Column(Integer, nullable=False)
    mes = Column(Integer, nullable=False)
    tipo = Column(String(30), nullable=False, default="operacionales")
    categoria = Column(String(200), nullable=False)
    monto = Column(BigInteger, nullable=False)                  # pesos
    fuente = Column(String(300), nullable=True)
    cargado_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


class GastoResumen(Base):
    """Gasto total de un diputado en el período, de una fuente que solo publica el total (p. ej. Congreso Visible:
    dieta + gastos operacionales + personal de apoyo + asesorías externas; sin pasajes)."""
    __tablename__ = "gastos_resumen"

    diputado_id = Column(Integer, primary_key=True, autoincrement=False)  # Parliamentarian.external_id
    total = Column(BigInteger, nullable=False)                             # pesos
    meses = Column(Integer, nullable=False)
    incluye = Column(String(300), nullable=True)
    url_ficha = Column(String(300), nullable=True)
    fuente = Column(String(200), nullable=False)
    atribucion = Column(String(200), nullable=True)
    licencia = Column(String(50), nullable=True)
    licencia_url = Column(String(300), nullable=True)
    metodologia_url = Column(String(300), nullable=True)
    datos_al = Column(TIMESTAMP, nullable=True)
    cargado_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)


# --- Causas judiciales y sanciones (carga curada; ver docs/causas_judiciales_propuesta.md) -------

class Causa(Base):
    """Asunto judicial, electoral o constitucional de un parlamentario, con su estado procesal y sus fuentes.

    Se carga a mano tras revisar cada caso: solo se muestra con publicado=True."""
    __tablename__ = "causas"
    __table_args__ = (UniqueConstraint("parliamentarian_id", "clave"),)

    id = Column(Integer, primary_key=True)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id", ondelete="CASCADE"), nullable=False, index=True)
    clave = Column(String(80), nullable=False)               # identificador estable en el JSON, p. ej. "caso-x-2024"
    ambito = Column(String(20), nullable=False)               # penal | electoral | constitucional | administrativo | etica
    titulo = Column(String(200), nullable=False)
    resumen = Column(Text, nullable=False)
    delitos_o_materia = Column(String(300), nullable=True)
    rol_del_diputado = Column(String(20), nullable=False)
    estado = Column(String(40), nullable=False)
    sentencia_firme = Column(Boolean, nullable=True)
    tribunal = Column(String(200), nullable=True)
    rol_causa = Column(String(100), nullable=True)            # ROL / RIT / RUC
    fecha_inicio = Column(Date, nullable=True)
    fecha_estado = Column(Date, nullable=True)
    hechos_anteriores_al_cargo = Column(Boolean, nullable=False, default=False)
    verificado_at = Column(Date, nullable=False)
    publicado = Column(Boolean, nullable=False, default=False)
    revisado_por = Column(String(100), nullable=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)
    updated_at = Column(TIMESTAMP, nullable=True, onupdate=func.current_timestamp())

    fuentes = relationship("CausaFuente", back_populates="causa", cascade="all, delete-orphan",
                           order_by="CausaFuente.orden")
    eventos = relationship("CausaEvento", back_populates="causa", cascade="all, delete-orphan",
                           order_by="CausaEvento.fecha")


class CausaFuente(Base):
    __tablename__ = "causa_fuentes"

    id = Column(Integer, primary_key=True)
    causa_id = Column(Integer, ForeignKey("causas.id", ondelete="CASCADE"), nullable=False, index=True)
    orden = Column(Integer, nullable=False, default=0)
    url = Column(String(500), nullable=False)
    archivo_url = Column(String(500), nullable=True)          # copia en web.archive.org
    emisor = Column(String(150), nullable=False)
    tipo = Column(String(10), nullable=False)                 # oficial | prensa
    titulo = Column(String(300), nullable=True)
    fecha_publicacion = Column(Date, nullable=True)
    respalda = Column(String(300), nullable=True)             # qué afirma esta fuente

    causa = relationship("Causa", back_populates="fuentes")


class CausaEvento(Base):
    __tablename__ = "causa_eventos"

    id = Column(Integer, primary_key=True)
    causa_id = Column(Integer, ForeignKey("causas.id", ondelete="CASCADE"), nullable=False, index=True)
    fecha = Column(Date, nullable=False)
    estado = Column(String(40), nullable=False)
    descripcion = Column(String(500), nullable=False)
    fuente_orden = Column(Integer, nullable=True)             # índice de la fuente en Causa.fuentes

    causa = relationship("Causa", back_populates="eventos")


# --- Noticias de prensa oficial (app/noticias.py) ----------------------------------------

class Noticia(Base):
    """Nota sobre diputados con su resumen: prensa institucional (Centro de Prensa de la Cámara, camara.cl/cms)
    o prensa general encontrada con la búsqueda web de Claude (fuente="prensa", se rotula como no oficial)."""
    __tablename__ = "noticias"
    __table_args__ = (UniqueConstraint("fuente", "externo_id"),)

    id = Column(Integer, primary_key=True)
    fuente = Column(String(20), nullable=False)                # "camara" (oficial) | "prensa" (medios, no oficial)
    externo_id = Column(String(50), nullable=False)            # id del post en el WordPress de la fuente
    url = Column(String(500), nullable=False)
    titulo = Column(String(300), nullable=False)
    emisor = Column(String(150), nullable=True)                # medio, en notas de prensa
    extracto = Column(Text, nullable=True)                     # bajada que publica la propia fuente
    resumen = Column(Text, nullable=True)                      # resumen en lenguaje simple
    resumen_ia = Column(Boolean, nullable=False, default=False)  # True: lo escribió Claude; False: es el extracto oficial
    publicada_at = Column(TIMESTAMP, nullable=False, index=True)
    created_at = Column(TIMESTAMP, server_default=func.current_timestamp(), nullable=False)

    menciones = relationship("NoticiaParlamentario", back_populates="noticia", cascade="all, delete-orphan")


class NoticiaParlamentario(Base):
    """Diputado nombrado en una noticia, con lo que la nota dice que hizo."""
    __tablename__ = "noticia_parlamentarios"

    noticia_id = Column(Integer, ForeignKey("noticias.id", ondelete="CASCADE"), primary_key=True)
    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id", ondelete="CASCADE"), primary_key=True, index=True)
    rol = Column(Text, nullable=True)

    noticia = relationship("Noticia", back_populates="menciones")


class NoticiaBusqueda(Base):
    """Última búsqueda de prensa general por diputado: cada corrida busca a los que llevan más tiempo sin buscar."""
    __tablename__ = "noticia_busquedas"

    parliamentarian_id = Column(Integer, ForeignKey("parliamentarians.id", ondelete="CASCADE"), primary_key=True)
    buscado_at = Column(TIMESTAMP, nullable=False)
    encontradas = Column(Integer, nullable=False, default=0)
