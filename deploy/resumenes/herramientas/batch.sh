#!/bin/bash
# uso: batch.sh N desde hasta
S=/private/tmp/claude-501/-Users-gcortesreyes-Documents-Proyects-Personal-Democracia-Inteligente/5b883026-8ee8-4d5d-88b8-6c0e3bd46811/scratchpad
cd $S; n=$1
cut -d' ' -f1 votados.txt | grep -v -e 18576-06 -e 18702-05 | sed -n $2,$3p > lista$n.txt
cat lista$n.txt | xargs python3 -I scripts/fetch.py $S/txt | awk '$2<300' > faltan$n.txt
cd sen
for b in $(cut -d' ' -f1 ../faltan$n.txt); do n2=${b%-*}; u=$(curl -s -m 60 "https://tramitacion.senado.cl/wspublico/tramitacion.php?boletin=$n2" | python3 -I -c "import sys,re,html;t=sys.stdin.read();m=re.search(r'<link_mensaje_mocion>(.*?)</link_mensaje_mocion>',t);print(html.unescape(m.group(1)) if m else '')"); [ -z "$u" ] && { echo "$b sin link"; continue; }; curl -s -L -m 90 -o $b.bin "$u"; ext=docx; file $b.bin | grep -q Composite && ext=doc; file $b.bin | grep -q PDF && ext=pdf; cp $b.bin $b.$ext; if [ $ext = pdf ]; then pdftotext -layout $b.pdf $b.body; else textutil -convert txt -stdout $b.$ext > $b.body 2>/dev/null; fi; { sed -n '1,/^----$/p' ../txt/$b.txt; cat $b.body; } > $b.txt; echo "$b $ext $(wc -w < $b.body)"; done
cd ..; P=""; for b in $(cat lista$n.txt); do [ -f sen/$b.txt ] && P="$P sen/$b.txt" || P="$P txt/$b.txt"; done
echo $P | tr ' ' '\n' | head -15 | xargs python3 -I scripts/trim4.py votos.json > ta$n.txt
echo $P | tr ' ' '\n' | tail -n +16 | xargs python3 -I scripts/trim4.py votos.json > tb$n.txt
wc -c ta$n.txt tb$n.txt
