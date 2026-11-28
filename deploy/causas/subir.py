"""Sube a producción las causas de deploy/causas/*.json (las que tengan al menos un caso publicado).

Uso (pide tu correo y clave de administrador; no se guardan):
    python deploy/causas/subir.py
    python deploy/causas/subir.py 1570 1560      # solo esos diputados (Id Cámara)
"""
import getpass
import glob
import json
import os
import sys
import urllib.request

API = os.getenv("API", "https://vota-informado-4yuapmu3za-uc.a.run.app")
CARPETA = os.path.dirname(os.path.abspath(__file__))


def pedir(metodo, ruta, cuerpo, token=None):
    req = urllib.request.Request(API + ruta, method=metodo, data=json.dumps(cuerpo).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def main():
    ids = set(sys.argv[1:])
    archivos = [f for f in sorted(glob.glob(os.path.join(CARPETA, "*.json")))
                if not ids or os.path.basename(f)[:-5] in ids]
    datos = []
    for f in archivos:
        d = json.load(open(f))
        if any(c.get("publicado") for c in d["causas"]):
            d.pop("_por_verificar", None)
            datos.append(d)
    if not datos:
        sys.exit("No hay casos publicados para subir.")
    print("Se subirán:", ", ".join(f"{d['nombre']} ({sum(c['publicado'] for c in d['causas'])} publicados)" for d in datos))
    estado, j = pedir("POST", "/auth/login", {"username": input("Correo admin: "), "password": getpass.getpass("Clave: ")})
    if estado != 200:
        sys.exit(f"No se pudo ingresar: {estado} {j}")
    token = j["access_token"]
    for d in datos:
        estado, r = pedir("PUT", f"/admin/diputados/{d['diputado_id']}/causas", d, token)
        print(f"{d['nombre']}: {estado}", "" if estado == 200 else r)


if __name__ == "__main__":
    main()
