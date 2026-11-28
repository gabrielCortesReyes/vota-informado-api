# Herramientas para escribir resúmenes

Los resúmenes se escriben a mano leyendo el texto de ingreso de cada proyecto. Estos scripts solo ayudan a bajar y recortar los textos y a armar el JSON final.

1. `votados_en_sala.txt`: boletines votados en Sala en 2025 y 2026, del más reciente al más antiguo.
2. `fetch.py DIR boletín...`: baja de opendata.camara.cl el PDF de ingreso y lo pasa a texto. Si no hay PDF, el texto se puede bajar del Senado (`link_mensaje_mocion` de tramitacion.senado.cl/wspublico/tramitacion.php) y convertirlo con `textutil`.
3. `trim2.py votos.json archivos.txt`: muestra la idea matriz, el contenido y el articulado de cada texto.
4. `votos.py votos.json votXXXX.xml...`: arma el mapa de resultados corregidos desde retornarVotacionesXAnno.
5. `venv/bin/python gen.py votos.json lote.json app/data/resumenes`: agrega la votación en general, la fuente y valida contra ResumenProyectoIn.

Avance al 28-11-2026: los 318 proyectos votados en Sala de la lista están resumidos (18314-07 se leyó con OCR porque solo existe escaneado), más 18576-06 y 18702-05. Los JSON van en app/data/resumenes y se publican con el job diario.
