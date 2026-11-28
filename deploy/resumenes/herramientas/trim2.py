import sys,re,json
V=json.load(open(sys.argv[1]))
for p in sys.argv[2:]:
    t=open(p).read(); b=p.split('/')[-1][:-4]
    head,_,body=t.partition('----')
    body=' '.join(body.split())
    def sec(pat,n):
        m=re.search(pat,body); return ' '.join(body[m.start():].split()[:n]) if m else ''
    idea=sec(r'IDEA MATRIZ|Idea matriz|OBJETIVO',150)
    cont=sec(r'CONTENIDO DEL PROYECTO|Contenido del proyecto',650)
    art=''
    if not cont:
        ms=[m.start() for m in re.finditer(r'PROYECTO DE LEY|P R O Y E C T O',body)]
        art=' '.join(body[ms[-1]:].split()[:650]) if ms else ''
    intro=' '.join(body.split()[:300])
    vs=sorted(V.get(b,[]))[-3:]
    print('#####',b,'|',head.strip().replace('\n',' | '),'| VOTOS:',vs)
    print('INTRO:',intro)
    if idea: print('IDEA:',idea)
    print('CONT:' if cont else 'ART:',cont or art); print()
