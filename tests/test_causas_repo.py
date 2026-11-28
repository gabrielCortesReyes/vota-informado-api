"""Las causas publicadas de app/data/causas se cargan solas al iniciar, en la ficha vigente."""
import json

from app.causas import CARPETA_CAUSAS, cargar_causas_del_repo
from app.database import SessionLocal
from app.models import Causa, Parliamentarian


def test_archivos_del_repo_validos():
    from app.schemas import CausasDiputadoIn
    for f in CARPETA_CAUSAS.glob("*.json"):
        d = json.loads(f.read_text())
        d.pop("_por_verificar", None)
        assert f.stem == str(d["diputado_id"])
        CausasDiputadoIn.model_validate(d)


def test_carga_solo_publicadas_y_en_ficha_vigente(tmp_path, api):
    origen = json.loads((CARPETA_CAUSAS / "872.json").read_text())
    origen["diputado_id"] = 990301
    (tmp_path / "990301.json").write_text(json.dumps(origen))
    borrador = {**origen, "diputado_id": 990302, "causas": [{**origen["causas"][0], "publicado": False}]}
    (tmp_path / "990302.json").write_text(json.dumps(borrador))
    db = SessionLocal()
    vigente = Parliamentarian(chamber="diputado", external_id=990301, first_name="Repo", last_name="Vigente", current=True)
    db.add_all([vigente, Parliamentarian(chamber="diputado", external_id=990302, first_name="Repo", last_name="Borrador",
                                         current=True)])
    db.commit()
    try:
        assert cargar_causas_del_repo(db, tmp_path) == ["990301"]
        assert db.query(Causa).filter_by(parliamentarian_id=vigente.id).count() == 1
        assert cargar_causas_del_repo(db, tmp_path) == ["990301"]  # idempotente
        assert db.query(Causa).filter_by(parliamentarian_id=vigente.id).count() == 1
    finally:
        db.query(Causa).filter_by(parliamentarian_id=vigente.id).delete()
        db.query(Parliamentarian).filter(Parliamentarian.external_id.in_([990301, 990302])).delete()
        db.commit()
        db.close()
