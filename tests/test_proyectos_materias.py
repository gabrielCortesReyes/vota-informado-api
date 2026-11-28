"""(Corre después de test_participacion, que carga el padrón.) Materias de proyectos: carga, categorías,
intereses del usuario y materias por diputado."""
import asyncio

import httpx

from app import proyectos
from app.camara import client as camara
from app.database import SessionLocal
from app.models import Parliamentarian, ProyectoLey
from app.models import UserMateria
from app.security import limiter
from conftest import NS, camara_falsa

MOCIONES = f"""<ProyectosLeyColeccion {NS}>
  <ProyectoLey><Id>501</Id><NumeroBoletin>18001-04</NumeroBoletin><Nombre>Mejora la educación</Nombre>
    <FechaIngreso>2026-04-01T00:00:00</FechaIngreso><TipoIniciativa Valor="2">Moción</TipoIniciativa>
    <CamaraOrigen Valor="1">Cámara de Diputados</CamaraOrigen></ProyectoLey>
  <ProyectoLey><Id>502</Id><NumeroBoletin>18002-11</NumeroBoletin><Nombre>Salud y escuelas</Nombre>
    <FechaIngreso>2026-05-01T00:00:00</FechaIngreso><TipoIniciativa Valor="2">Moción</TipoIniciativa></ProyectoLey>
  <ProyectoLey><Id>503</Id><NumeroBoletin>18003-07</NumeroBoletin><Nombre>Sin materia</Nombre>
    <FechaIngreso>2026-06-01T00:00:00</FechaIngreso><TipoIniciativa Valor="2">Moción</TipoIniciativa></ProyectoLey>
</ProyectosLeyColeccion>"""

MATERIAS = f"""<MateriasColeccion {NS}><Materia><Id>10</Id><Nombre>EDUCACION</Nombre></Materia>
  <Materia><Id>20</Id><Nombre>SALUD</Nombre></Materia><Materia><Id>30</Id><Nombre>PESCA</Nombre></Materia></MateriasColeccion>"""


def _autor(dip, orden=1):
    return f"<ParlamentarioAutor><Orden>{orden}</Orden><Diputado><Id>{dip}</Id></Diputado></ParlamentarioAutor>"


DETALLES = {
    "18001-04": f"<Autores>{_autor(1009)}</Autores><Materias><Materia><Id>10</Id><Nombre>EDUCACION</Nombre></Materia></Materias>",
    "18002-11": (f"<Autores>{_autor(1009)}{_autor(1010, 2)}</Autores><Materias><Materia><Id>10</Id><Nombre>EDUCACION</Nombre>"
                 "</Materia><Materia><Id>20</Id><Nombre>SALUD</Nombre></Materia></Materias>"),
    "18003-07": f"<Autores>{_autor(1010)}</Autores><Materias/>",
    # ingresado en 2019, votado este año
    "9999-07": ("<Nombre>Proyecto antiguo</Nombre><FechaIngreso>2019-01-01T00:00:00</FechaIngreso>"
                "<Materias><Materia><Id>30</Id><Nombre>PESCA</Nombre></Materia></Materias>"),
}
IDS = {"18001-04": 501, "18002-11": 502, "18003-07": 503, "9999-07": 400}
VOTACIONES = f"""<VotacionesColeccion {NS}>
  <Votacion><Id>70001</Id><Descripcion>Boletín N° 18002-11</Descripcion></Votacion>
  <Votacion><Id>70002</Id><Descripcion>Boletín N° 9999-07</Descripcion></Votacion>
  <Votacion><Id>70003</Id><Descripcion>Proyecto de Resolución N° 5</Descripcion></Votacion>
  <Votacion><Id>70004</Id><Descripcion>Boletín N° 18003-07</Descripcion></Votacion>
</VotacionesColeccion>"""


def _red(request: httpx.Request) -> httpx.Response:
    op = request.url.path.rsplit("/", 1)[-1]
    if op == "retornarMocionesXAnno":
        body = MOCIONES if request.url.params["prmAnno"] == "2026" else f"<ProyectosLeyColeccion {NS}/>"
    elif op == "retornarMaterias":
        body = MATERIAS
    elif op == "retornarProyectoLey":
        b = request.url.params["prmNumeroBoletin"]
        body = f"<ProyectoLey {NS}><Id>{IDS[b]}</Id><NumeroBoletin>{b}</NumeroBoletin>{DETALLES[b]}</ProyectoLey>"
    elif op == "retornarVotacionesXAnno":
        body = VOTACIONES
    else:
        return camara_falsa(request)
    return httpx.Response(200, content=body.encode())


def _sincronizar(**kw):
    anterior = camara._client
    camara._client = httpx.AsyncClient(transport=httpx.MockTransport(_red))
    camara.limpiar_cache()
    db = SessionLocal()
    try:
        return asyncio.run(proyectos.sincronizar_proyectos(db, desde_anno=2026, **kw))
    finally:
        db.close()
        camara._client = anterior
        camara.limpiar_cache()


def test_materias(api):
    r = _sincronizar(limite=2)  # de a poco: quedan pendientes para la próxima corrida
    assert r["proyectos"] == 3 and r["detalles"] == 2 and r["pendientes"] == 1 and r["materias"] == 3
    assert r["votados"] == 1  # el de 2019 que se votó este año
    r = _sincronizar()
    assert r["detalles"] == 1 and r["pendientes"] == 0
    db = SessionLocal()
    assert db.get(ProyectoLey, 502).tipo == "Moción" and len(db.get(ProyectoLey, 502).autores) == 2
    ana = db.query(Parliamentarian).filter_by(chamber="diputado", external_id=1009).one().id
    luis = db.query(Parliamentarian).filter_by(chamber="diputado", external_id=1010).one().id
    db.close()

    # categorías = temas por la comisión de ingreso (sufijo del boletín): la Cámara ya casi no asigna materias
    cats = api.get("/materias/categorias").json()
    assert cats == [{"id": 9_000_007, "nombre": "Constitución y justicia", "proyectos": 2},
                    {"id": 9_000_004, "nombre": "Educación", "proyectos": 1},
                    {"id": 9_000_011, "nombre": "Salud", "proyectos": 1}]

    # materias de cada votación (por el boletín); sin materia o sin boletín no aparecen
    anterior = camara._client
    camara._client = httpx.AsyncClient(transport=httpx.MockTransport(_red))
    camara.limpiar_cache()
    try:
        mv = api.get("/votaciones/materias").json()
    finally:
        camara._client = anterior
        camara.limpiar_cache()
    assert mv == {"70001": [{"id": 9_000_011, "nombre": "Salud"}],
                  "70002": [{"id": 9_000_007, "nombre": "Constitución y justicia"}],
                  "70004": [{"id": 9_000_007, "nombre": "Constitución y justicia"}]}
    l = api.get("/materias/10/proyectos").json()
    assert [p["NumeroBoletin"] for p in l] == ["18002-11", "18001-04"]
    assert l[0]["Materias"] == [{"Id": 9_000_011, "Nombre": "Salud"}]
    assert [p["NumeroBoletin"] for p in api.get("/materias/9000007/proyectos").json()] == ["18003-07", "9999-07"]
    assert l[0]["TipoIniciativa"] == {"Nombre": "Moción"}
    assert api.get("/materias/999/proyectos").status_code == 404

    m = api.get(f"/parlamentarios/{ana}/materias").json()
    assert m["mociones"] == 2 and m["con_materia"] == 2
    assert m["materias"] == [{"id": 9_000_004, "nombre": "Educación", "proyectos": 1},
                             {"id": 9_000_011, "nombre": "Salud", "proyectos": 1}]
    m = api.get(f"/parlamentarios/{luis}/materias").json()
    assert m["mociones"] == 2 and m["con_materia"] == 2 and [x["id"] for x in m["materias"]] == [9_000_007, 9_000_011]
    assert api.get(f"/parlamentarios/{luis}/materias", params={"desde": "2026-06-01"}).json()["mociones"] == 1
    assert [p["Id"] for p in api.get(f"/parlamentarios/{luis}/mociones").json()] == [503, 502]
    assert [p["Id"] for p in api.get(f"/parlamentarios/{luis}/mociones", params={"materia": 20}).json()] == [502]

    limiter.reset()
    r = api.post("/auth/register", json={"fiscal_id": "22222222-2", "names": "Materias", "last_names": "Prueba",
                                         "email": "materias@mail.com", "password": "clave-segura-1"})
    assert r.status_code == 201, r.text
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert api.get("/user/me/materias", headers=h).json() == []
    assert api.get("/user/me/materias/proyectos", headers=h).json() == []
    assert api.put("/user/me/materias", headers=h, json={"materia_ids": [20, 999]}).status_code == 422
    r = api.put("/user/me/materias", headers=h, json={"materia_ids": [20, 30]})
    assert [x["nombre"] for x in r.json()] == ["PESCA", "SALUD"]
    assert [p["Id"] for p in api.get("/user/me/materias/proyectos", headers=h).json()] == [502, 400]
    assert api.put("/user/me/materias", headers=h, json={"materia_ids": [10]}).json()[0]["id"] == 10
    # al eliminar la cuenta se borran sus materias
    assert api.request("DELETE", "/user/me", headers=h, json={"password": "clave-segura-1"}).status_code == 204
    db = SessionLocal()
    assert db.query(UserMateria).count() == 0
    db.close()
    assert api.get("/user/me/materias").status_code in (401, 403)


def test_tema_por_boletin():
    from app.temas import tema_id
    assert tema_id("18576-06") == 9_000_006 and tema_id("18224-18") == 9_000_018
    assert tema_id("18100-36") == 9_000_018  # 36 y 18: familia e infancia
    assert tema_id("18100-20") is None and tema_id("sin boletín") is None


def test_titulo_simple(api):
    from app.titulos import con_titulos, titulo_simple, titulos
    assert len(titulos()) > 1000
    assert titulo_simple("18900-15") == "Multas más altas por manejar sin licencia"
    assert titulo_simple("0-0") is None and titulo_simple(None) is None
    lista = con_titulos([{"NumeroBoletin": "18900-15", "Nombre": "Modifica la ley N° 18.290"}, {"NumeroBoletin": "1-1"}])
    assert lista[0]["TituloSimple"].startswith("Multas") and lista[0]["Nombre"].startswith("Modifica")
    assert "TituloSimple" not in lista[1]
