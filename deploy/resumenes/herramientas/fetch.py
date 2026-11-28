import sys,re,base64,subprocess,urllib.request,os
out=sys.argv[1]
B="https://opendata.camara.cl/camaradiputados/WServices/WSLegislativo.asmx/"
for b in sys.argv[2:]:
    p=os.path.join(out,b)
    if os.path.exists(p+'.txt'): continue
    try:
        info=subprocess.run(["curl","-s","-m","120",B+"retornarProyectoLey?prmNumeroBoletin="+b],capture_output=True,text=True).stdout
        doc=subprocess.run(["curl","-s","-m","120",B+"retornarDocumentoIngresoProyectoLey?prmNumeroBoletin="+b],capture_output=True,text=True).stdout
        m=re.search(r'<Archivo>(.*?)</Archivo>',doc,re.S)
        open(p+'.pdf','wb').write(base64.b64decode(m.group(1)) if m else b'')
        txt=subprocess.run(['pdftotext','-layout',p+'.pdf','-'],capture_output=True,text=True).stdout if m else ''
        head='\n'.join(re.sub(r'\s+',' ',x) for x in re.findall(r'<(Nombre|FechaIngreso|TipoIniciativa[^>]*|CamaraOrigen[^>]*)>([^<]*)<',info)[:4] for x in [x[1]])
        open(p+'.txt','w').write(head+'\n----\n'+txt)
        print(b,len(txt))
    except Exception as e: print(b,'ERR',e)
