# Causas judiciales: archivos para revisar y subir

Un archivo por diputado: `<Id Cámara>.json` (el `diputado_id` de la Cámara, no el id de la base).
Formato: esquema `CausasDiputadoIn` en `app/schemas.py`. Reglas en `docs/causas_judiciales_propuesta.md`.

Todos los casos se escriben con `"publicado": false`. Para publicar uno:

1. Hacer lo que dice `_por_verificar` (ese campo no se guarda).
2. Confirmar en la fuente oficial el estado, la fecha y, si es terminal, si está firme (`sentencia_firme`).
3. Poner `"publicado": true` y `"revisado_por": "<tu nombre>"`, y actualizar `verificado_at`.
4. Subir, reemplazando todas las causas de ese diputado:

       curl -X PUT "$API/admin/diputados/<Id>/causas" -H "Authorization: Bearer $TOKEN" \
            -H "Content-Type: application/json" --data @deploy/causas/<Id>.json

La API rechaza publicar sin fuente oficial, sin revisor, o un estado terminal sin `sentencia_firme`.
Un caso no reverificado en 90 días aparece en la app como «estado verificado al …».
