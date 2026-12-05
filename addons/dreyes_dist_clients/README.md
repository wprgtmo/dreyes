# Distribuidores en el CRM nativo

La gestión principal de los clientes de Distribución está en el **pipeline normal del CRM**, no en una aplicación ni bandeja paralelas. `dreyes_dist_clients` extiende Odoo 19; `dreyes_client` conserva el portal `/my/home`.

## Pipeline

Seleccionar **D’REYES DISTRIBUTION LLC** y abrir **CRM → Ventas → Mi pipeline**. Se muestran las cuatro etapas:

1. Sin perfil.
2. En revisión.
3. Pendiente de aprobación.
4. Aprobado.

Cada expediente tiene exactamente una tarjeta vinculada a su cliente principal y compañía. Los estados existentes se conservan al migrar. Las columnas pertenecen al equipo de distribución de esa compañía; los pipelines de otras compañías conservan sus etapas comerciales.

Desde la tarjeta nativa, la pestaña **Distribución** permite gestionar datos del cliente, dirección, segmento, lista de precios, documentación fiscal, correcciones y auditoría. Las actividades y el seguimiento siguen disponibles en CRM. La pestaña auxiliar en la ficha del contacto se mantiene para consultar el mismo expediente; no duplica información.

Arrastrar una tarjeta o cambiar su etapa ejecuta las acciones existentes de revisión y aprobación. No permite saltarse pasos, datos fiscales ni segmento/lista activos. Devolverla a revisión o Sin perfil suspende la compra. La aprobación histórica autorizada tiene su botón específico y conserva sus controles; no se aplica automáticamente a nuevas altas.

La aprobación es un estado del cliente, no una venta ganada. Las opciones comerciales Ganado/Perdido se ocultan en las tarjetas de distribución. Para suspender un distribuidor se usan las acciones del expediente; no se eliminan, duplican ni archivan estas tarjetas.

## Panel lateral de búsqueda

El pipeline de Distribución incluye un searchpanel nativo en kanban y lista con filtros combinables y contadores por etapa, segmento, lista de precios, compra habilitada/bloqueada, responsable y estado/provincia. Las cuatro etapas aparecen incluso con cero registros. Los filtros rápidos **Sin segmento de mercado** y **Sin lista de precios** permiten revisar clientes pendientes de clasificación.

El panel se limita al pipeline de la compañía activa y mantiene los permisos de los revisores. Los contadores usan proyecciones indexadas, actualizadas automáticamente por el ORM cuando cambia el expediente, su segmento/lista o la dirección del cliente; no se modifica el estado ni la aprobación al filtrar.

## Customers y altas

La entrada normal **CRM → Ventas → Customers/Clientes** muestra sólo los clientes principales con expediente de distribución de la compañía activa. No cuenta contactos secundarios ni direcciones de entrega. En otras compañías mantiene el comportamiento nativo.

- **Nuevo desde el pipeline:** crea el cliente comercial, el expediente Sin perfil y su tarjeta. Puede elegir un contacto existente que todavía no tenga expediente; si ya lo tiene, se debe abrir su tarjeta existente. El alta rápida se sustituye por el formulario nativo completo para poder seleccionar el sitio.
- **Nuevo desde Customers:** crea el cliente principal y su expediente y tarjeta. Se selecciona el sitio automáticamente si sólo existe uno; si hay varios, se debe elegir en Distribución antes de guardar.
- **Registro por el portal:** el expediente se crea mediante el flujo de registro/login existente y aparece automáticamente en el mismo pipeline. Enviar o corregir datos y reemplazar permisos actualiza la etapa.
- Las altas desde el backend no crean usuarios ni envían invitaciones o correos. Las notificaciones habituales de revisión y aprobación se conservan.

Los segmentos y el análisis permanecen en **CRM → Configuración → Distribución**. Las bandejas paralelas de clientes y solicitudes se ocultan; se conservan sus acciones para enlaces antiguos.

## Seguridad y sincronización

Sólo **Revisor de distribución** puede consultar o tramitar tarjetas de distribución. El grupo recibe acceso a esas tarjetas y a la edición de contactos, sin permiso de eliminación y sin acceso a oportunidades comerciales ordinarias. Los vendedores sin este grupo no ven los expedientes ni sus datos fiscales. Las reglas de compañía continúan vigentes.

El expediente es el origen del estado, documentación y habilitación de compra. Sus cambios actualizan la tarjeta; los cambios de etapa en CRM pasan por las validaciones del expediente. La sincronización técnica usa un servicio privado, sin indicadores de contexto que permitan omitir controles desde RPC. Hay una restricción única por expediente; las altas concurrentes por cliente/compañía reutilizan el expediente.

La identidad de la tarjeta y del expediente no se cambia desde el pipeline. Las etapas de distribución se provisionan administrativamente y no se mezclan con etapas globales ni de otra compañía. La sincronización del portal no concede permisos de CRM al cliente externo.

## Actualización

Versión `19.0.1.6.0`. Actualizar el módulo existente sin desinstalarlo. La actualización provisiona el equipo y cuatro etapas por compañía con sitio de distribución y crea las tarjetas que falten, sin cambiar los estados existentes ni volver a aprobar clientes. La operación se puede repetir sin duplicados. Se conservan modelos, XML IDs antiguos, documentos, listas, auditorías y el portal.

Las pruebas cubren el pipeline y Customers normales, altas portal/backend, selección de sitio, duplicados, permisos, compañías, documentos y sincronización de estados.
