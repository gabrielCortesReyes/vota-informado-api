# Causas judiciales: archivos para revisar y subir

Un archivo por diputado: `<external_id>.json`, con el `external_id` de su ficha **vigente** (`GET /parlamentarios?q=<apellido>`, el registro con `current: true`). Ojo: la base también tiene registros antiguos del mismo diputado con otro Id (de autores de proyectos, nombre en mayúsculas); si se usa ese Id la causa queda en un registro que la app no muestra. `subir.py` lo revisa antes de subir.
Formato: esquema `CausasDiputadoIn` en `app/schemas.py`. Reglas en `docs/causas_judiciales_propuesta.md`.

Todos los casos se escriben con `"publicado": false`. Para publicar uno:

1. Hacer lo que dice `_por_verificar` (ese campo no se guarda).
2. Confirmar en la fuente oficial el estado, la fecha y, si es terminal, si está firme (`sentencia_firme`).
3. Poner `"publicado": true` y `"revisado_por": "<tu nombre>"`, y actualizar `verificado_at`.
4. Hacer push a main. Al desplegarse, la API carga sola cada archivo que tenga al menos un caso publicado
   (`cargar_causas_del_repo` en `app/causas.py`) y reemplaza las causas de ese diputado. Un archivo con Id que no
   sea de una ficha vigente se omite y queda en el log.

También se puede subir sin desplegar, con un token de administrador:

       curl -X PUT "$API/admin/diputados/<Id>/causas" -H "Authorization: Bearer $TOKEN" \
            -H "Content-Type: application/json" --data @app/data/causas/<Id>.json

La API rechaza publicar sin fuente oficial, sin revisor, o un estado terminal sin `sentencia_firme`.
Un caso no reverificado en 90 días aparece en la app como «estado verificado al …».
