"""Vota Informado API.

- Datos parlamentarios: se consultan en vivo a los web services de la Cámara
  (opendata.camara.cl) y se entregan en JSON, con caché en memoria.
- En la base: usuarios, padrón de diputados/senadores y partidos (Cámara, Senado y Wikipedia),
  comentarios, calificaciones y encuestas.
"""
import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.camara import client
from app.database import SessionLocal, init_db
from app import bloques
from app.routes import (admin, asistencia, auth, catalogos, causas, comisiones, compartir, diputados, encuestas, gastos, legislativo, materias,
                        moderacion, noticias, opinion, parlamentarios, patrimonio, ranking, representacion, sala, sanciones, seguir, usuario)
from app.security import admin_user, limiter
from app.temas import asignar_temas

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def _completar_distritos() -> None:
    """En segundo plano: la Cámara puede tardar o no responder, y eso no debe frenar el arranque."""
    db = SessionLocal()
    try:
        n = await usuario.completar_distritos(db)
        if n:
            logging.getLogger(__name__).info("Distrito completado en %s preferencias", n)
    except Exception:
        logging.getLogger(__name__).exception("No se pudo completar el distrito de las preferencias")
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()  # crea las tablas que falten
    db = SessionLocal()
    try:
        encuestas.asegurar_encuesta_por_defecto(db)
        try:
            n = asignar_temas(db)  # temas de los proyectos ya guardados (solo base de datos, rápido)
            if n:
                logging.getLogger(__name__).info("Tema asignado a %s proyectos", n)
        except Exception:
            db.rollback()
            logging.getLogger(__name__).exception("No se pudieron asignar los temas de los proyectos")
        try:
            from app.causas import cargar_causas_del_repo
            cargadas = cargar_causas_del_repo(db)  # causas publicadas de app/data/causas
            if cargadas:
                logging.getLogger(__name__).info("Causas cargadas: %s", ", ".join(cargadas))
        except Exception:
            db.rollback()
            logging.getLogger(__name__).exception("No se pudieron cargar las causas")
    finally:
        db.close()
    tarea = asyncio.create_task(_completar_distritos())
    yield
    tarea.cancel()
    await client.cerrar()


app = FastAPI(
    title="Vota Informado API",
    version="3.1.0",
    description=(
        "Información de la Cámara de Diputadas y Diputados de Chile en JSON: proyectos de ley, "
        "votaciones, diputados, sesiones, asistencia y catálogos. Fuente: "
        "[opendata.camara.cl](https://opendata.camara.cl/). Además: cuentas de usuario, padrón de diputados y "
        "senadores con descripción de Wikipedia, comentarios, calificaciones y encuestas."
    ),
    lifespan=lifespan,
)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

for r in (materias, legislativo, diputados, sala, asistencia, catalogos, parlamentarios, comisiones, ranking, gastos, moderacion,
          patrimonio, causas, noticias, encuestas, auth, usuario, admin, compartir, opinion, sanciones, seguir, representacion):
    app.include_router(r.router)
app.include_router(sanciones.admin_router)
app.include_router(bloques.router)


@app.get("/", tags=["General"])
async def root():
    return {"api": "Vota Informado", "version": app.version, "docs": "/docs", "fuente": "https://opendata.camara.cl/"}


@app.get("/health", tags=["General"])
async def health():
    return {"status": "ok"}


@app.post("/cache/clear", tags=["General"], summary="Vacía la caché de respuestas de la Cámara (solo administradores)")
async def clear_cache(_=Depends(admin_user)):
    return {"eliminadas": client.limpiar_cache()}
