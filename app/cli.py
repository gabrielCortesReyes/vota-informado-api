"""Comandos de administración.

  python -m app.cli sincronizar [--sin-wikipedia]   Carga partidos, diputados, senadores y Wikipedia
  python -m app.cli asistencia [AAAA-MM-DD]        Carga la asistencia a la Sala (desde el inicio del período)
  python -m app.cli patrimonio [--forzar]          Carga las declaraciones de patrimonio (InfoProbidad)
  python -m app.cli proyectos [AAAA] [--limite N]  Carga proyectos de ley con sus materias y autores
  python -m app.cli comisiones [AAAA]              Carga comisiones, integrantes y sesiones del año
  python -m app.cli gastos archivo.csv [fuente]    Carga gastos de transparencia desde un CSV (ver app/gastos.py)
  python -m app.cli gastos-camara [--diputado ID ...] [--anno AAAA] [--mes M ...]
                                                   Lee los gastos operacionales de las fichas de camara.cl
  python -m app.cli gastos-html ficha.html [...]   Carga fichas de gastos guardadas desde el navegador
  python -m app.cli gastos-resumen [archivo.json]   Carga totales por diputado (Congreso Visible; por defecto
                                                   app/data/gastos_congresovisible.json)
  python -m app.cli resumenes [--actualizar]       Carga los resúmenes de app/data/resumenes (solo los que faltan;
                                                   con --actualizar reemplaza también los que cambiaron)
  python -m app.cli noticias [--dias N] [--prensa N] [--sin-ia]
                                                   Prensa oficial de la Cámara y prensa general (Claude) de N
                                                   diputados, con su resumen (ver app/noticias.py)
  python -m app.cli admin correo@ejemplo.cl         Da rol de administrador a un usuario
"""
import asyncio
import sys

from app.database import SessionLocal, init_db
from app.models import UserCredentials
from app.asistencia import sincronizar_asistencia
from app.patrimonio import sincronizar_patrimonio
from app.proyectos import sincronizar_proyectos
from app.sync import sincronizar_todo
from app.comisiones import sincronizar_comisiones
from app import gastos, gastos_camara
from app.resumenes import importar_resumenes
from app.noticias import sincronizar_noticias


def main(args: list[str]) -> None:
    init_db()
    db = SessionLocal()
    try:
        if args[:1] == ["sincronizar"]:
            print(asyncio.run(sincronizar_todo(db, wikipedia="--sin-wikipedia" not in args)))
        elif args[:1] == ["asistencia"]:
            print(asyncio.run(sincronizar_asistencia(db, desde=args[1] if len(args) > 1 else None)))
        elif args[:1] == ["patrimonio"]:
            print(asyncio.run(sincronizar_patrimonio(db, forzar="--forzar" in args)))
        elif args[:1] == ["proyectos"]:
            anno = next((int(a) for a in args[1:2] if a.isdigit()), None)
            limite = int(args[args.index("--limite") + 1]) if "--limite" in args else 500
            print(asyncio.run(sincronizar_proyectos(db, desde_anno=anno, limite=limite)))
        elif args[:1] == ["comisiones"]:
            anno = next((int(a) for a in args[1:2] if a.isdigit()), None)
            print(asyncio.run(sincronizar_comisiones(db, anno=anno)))
        elif args[:1] == ["gastos"] and len(args) >= 2:
            with open(args[1], "rb") as f:
                crudo = f.read()
            try:
                texto = crudo.decode("utf-8")
            except UnicodeDecodeError:
                texto = crudo.decode("latin-1")
            print(gastos.importar(db, gastos.leer_csv(texto), fuente=args[2] if len(args) > 2 else args[1]))
        elif args[:1] == ["gastos-camara"]:
            def valores(opcion):
                return [int(a) for i, a in enumerate(args) if i > 0 and args[i - 1] == opcion and a.isdigit()]
            print(asyncio.run(gastos_camara.sincronizar_gastos_camara(
                db, diputado_ids=valores("--diputado") or None, anno=(valores("--anno") or [None])[0],
                meses=valores("--mes") or None)))
        elif args[:1] == ["gastos-html"] and len(args) >= 2:
            paginas = []
            for ruta in args[1:]:
                with open(ruta, "rb") as f:
                    crudo = f.read()
                try:
                    paginas.append(crudo.decode("utf-8"))
                except UnicodeDecodeError:
                    paginas.append(crudo.decode("latin-1"))
            print(gastos_camara.importar_html(db, paginas))
        elif args[:1] == ["gastos-resumen"]:
            import json
            from pathlib import Path
            ruta = Path(args[1]) if len(args) > 1 else Path(__file__).parent / "data" / "gastos_congresovisible.json"
            print(gastos.importar_resumen(db, json.loads(ruta.read_text(encoding="utf-8"))))
        elif args[:1] == ["resumenes"]:
            print(importar_resumenes(db, actualizar="--actualizar" in args))
        elif args[:1] == ["noticias"]:
            dias = int(args[args.index("--dias") + 1]) if "--dias" in args else None
            prensa = int(args[args.index("--prensa") + 1]) if "--prensa" in args else None
            resultado = asyncio.run(sincronizar_noticias(db, dias=dias, usar_ia=False if "--sin-ia" in args else None,
                                                         prensa=prensa))
            print(resultado)
            if resultado["bloqueado"]:
                sys.exit(1)  # que el job de Cloud Run quede como fallido y se note
        elif args[:1] == ["admin"] and len(args) == 2:
            cred = db.query(UserCredentials).filter(UserCredentials.username == args[1].lower()).first()
            if not cred:
                sys.exit(f"No existe el usuario {args[1]}")
            cred.user.is_admin = True
            db.commit()
            print(f"{args[1]} ahora es administrador")
        else:
            print(__doc__)
    finally:
        db.close()


if __name__ == "__main__":
    main(sys.argv[1:])
