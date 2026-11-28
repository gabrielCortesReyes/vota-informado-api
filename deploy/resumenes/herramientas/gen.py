"""Uso: venv/bin/python gen.py votos.json lote.json destino_dir. Agrega fuente y última votación, valida y escribe."""
import json,sys,re,subprocess,os
sys.path.insert(0,os.getcwd())
from app.schemas import ResumenProyectoIn
V=json.load(open(sys.argv[1])); lote=json.load(open(sys.argv[2])); dest=sys.argv[3]
B="https://opendata.camara.cl/camaradiputados/WServices/WSLegislativo.asmx/retornarProyectoLey?prmNumeroBoletin="
M={1:'ene',2:'feb',3:'mar',4:'abr',5:'may',6:'jun',7:'jul',8:'ago',9:'sep',10:'oct',11:'nov',12:'dic'}
for b,r in lote.items():
    x=subprocess.run(["curl","-s","-m","60",B+b],capture_output=True,text=True).stdout
    pid=re.search(r'<Id>(\d+)</Id>',x).group(1)
    tipo=re.search(r'<TipoIniciativa[^>]*>([^<]*)<',x).group(1)
    anno=re.search(r'<FechaIngreso>(\d{4})',x).group(1)
    r.setdefault("cifras",[])
    vx=subprocess.run(["curl","-s","-m","60",B.replace("retornarProyectoLey","retornarVotacionesXProyectoLey")+b],capture_output=True,text=True).stdout
    vs=[]
    for v in re.findall(r'<VotacionProyectoLey>(.*?)</VotacionProyectoLey>',vx,re.S):
        g=lambda k:(re.search(rf'<{k}[^>]*>([^<]*)<',v) or [None,''])[1]
        vs.append((g('Fecha')[:10],int(g('Id')),g('TotalSi'),g('TotalNo'),g('TotalAbstencion'),V.get(g('Id')) or g('Resultado'),g('TipoVotacionProyectoLey')))
    gen=[v for v in vs if v[6]=='General']
    if (gen or vs) and len(r["cifras"])<6 and not any('Votación' in c['etiqueta'] or 'en la Cámara' in c['etiqueta'] for c in r['cifras']):
        f,_,si,no,ab,res,tv=max(gen or vs); y,m,d=f.split('-')
        r["cifras"].append({"etiqueta":f"{res} {'en general ' if gen else ''}en la Cámara ({int(d)} {M[int(m)]} {y})"+(f", {ab} abstenci" + ('ón' if ab=='1' else 'ones') if ab not in ('0','') else ''),"valor":f"{si} a {no}"})
    r["fuente_url"]=f"https://www.camara.cl/legislacion/ProyectosDeLey/tramitacion.aspx?prmID={pid}&prmBOLETIN={b}"
    r["fuente_nombre"]=f"{'Mensaje del Ejecutivo' if tipo=='Mensaje' else 'Moción parlamentaria'}, texto original de {anno}"
    ResumenProyectoIn(**r)
    json.dump(r,open(os.path.join(dest,b+'.json'),'w'),ensure_ascii=False,indent=2); print('ok',b)
