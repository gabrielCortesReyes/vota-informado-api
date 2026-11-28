"""votos.json: {votacion_id: resultado corregido} desde retornarVotacionesXAnno."""
import re,sys,json
d={}
for f in sys.argv[2:]:
    for v in re.findall(r'<Votacion>(.*?)</Votacion>',open(f).read(),re.S):
        i=re.search(r'<Id>(\d+)</Id>',v); r=re.search(r'<Resultado[^>]*>([^<]*)<',v)
        if i and r: d[i.group(1)]=r.group(1)
json.dump(d,open(sys.argv[1],'w'))
