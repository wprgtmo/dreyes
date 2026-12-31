# Dreyes Order Request

Forma de pago **"Solicitud de pedido"** para el eCommerce: el cliente termina el checkout sin pagar y la orden queda como cotización enviada, sin entrega y sin reservar stock, hasta que ventas verifique la disponibilidad.

- Proveedor de pago `custom` con `custom_mode = 'order_request'`, el mismo mecanismo que la transferencia bancaria, el Pago contra entrega y el Pago en tienda.
- **Modalidad de compra por sitio web** (*Sitio web → Configuración → Modalidad de compra*): *Pago en línea* (por defecto), *Solicitud de pedido* o *Ambas*. Elegir *Solicitud de pedido* o *Ambas* (o cambiar la compañía de un sitio con esa modalidad) habilita y publica la forma de pago de la compañía del sitio.
- La modalidad sólo rige los pedidos nuevos de la tienda (cotizaciones del sitio web). La regla se aplica al crear cualquier transacción, sea cual sea la ruta, y la lista de formas de pago muestra lo mismo:
  - la solicitud de pedido sólo se admite para esas cotizaciones, en sitios con *Solicitud de pedido* o *Ambas*; nunca para órdenes confirmadas, facturas, enlaces de pago sin orden ni cotizaciones creadas en el backend;
  - con *Solicitud de pedido*, una cotización de la tienda no se puede pagar en línea;
  - las órdenes confirmadas, las facturas y las cotizaciones del backend se pagan en línea con normalidad.
- Al actualizar a 19.0.1.1.0, los sitios donde la forma de pago ya estaba publicada pasan a *Ambas*.
- Textos del checkout: botón "Confirmar orden" en lugar de "Pagar ahora" (con *Solicitud de pedido* y con *Ambas*) y página de confirmación "Recibimos su solicitud de pedido".
- Al instalarse, la forma de pago queda habilitada pero sin publicar (una copia por compañía).
- La orden lleva el estado de la solicitud (`Pendiente de verificación`, `Confirmada`, `Rechazada`), visible en la orden, en la lista de cotizaciones y con los filtros "Solicitudes pendientes" y "Solicitudes de pedido".
- **Verificación en el backend** (*Ventas → Órdenes → Solicitudes de pedido*, con el filtro "Solicitudes pendientes" activo):
  - la orden pendiente muestra un aviso y, por línea, la cantidad libre en su almacén ("Disponible"), en rojo cuando no alcanza; el vendedor puede ajustar cantidades o quitar líneas;
  - **Confirmar** crea la entrega, marca la solicitud como confirmada y le envía al cliente la orden final, indicando los cambios frente a lo que pidió (se guarda lo pedido al recibir la solicitud);
  - **Rechazar solicitud** (también el botón Cancelar de la orden) abre un asistente que exige el motivo: cancela la orden y su transacción y le envía al cliente el aviso con el motivo, que queda visible en la orden. La cancelación masiva desde la lista no admite solicitudes pendientes; el código que cancela órdenes las sigue cancelando (quedan rechazadas, sin aviso).
  - Al actualizar a 19.0.1.3.0, las solicitudes pendientes toman sus líneas actuales como lo solicitado; sin ese registro, el correo de confirmación no indica cambios.
  - Una solicitud rechazada que vuelve a cotización queda otra vez pendiente.
- **Portal del cliente:**
  - las solicitudes aparecen en *Sus pedidos* (`/my/orders`), no en las cotizaciones, con su estado: "Pendiente de verificación", "Confirmado" o "Rechazado";
  - la página de la orden muestra el estado y, si fue rechazada, el motivo;
  - mientras está pendiente, el cliente no puede aceptarla ni pagarla: no se muestran los botones ni el formulario de pago (ni con un importe en la URL), y las rutas lo rechazan aunque se llamen directamente;
  - con `dreyes_client`, el panel `/my/home` muestra el estado de las órdenes recientes.
- No se envía el correo nativo de "pago pendiente": el cliente no pagó nada.
- **Avisos de una solicitud nueva** (una sola vez, aunque la transacción se reprocese):
  - al cliente, un correo de acuse de recibo con el detalle de la orden (plantilla editable "Solicitud de pedido: acuse de recibo al cliente");
  - al vendedor, al responsable y a los miembros del equipo de ventas de la orden (o del sitio), una nota en la orden que les llega por correo (plantilla "Solicitud de pedido: aviso al equipo de ventas");
  - una actividad "Verificar disponibilidad" para el vendedor de la orden, si no el responsable del equipo, si no el vendedor del sitio (sin el correo automático de "actividad asignada"); se cierra al confirmar la orden, se elimina al rechazarla y vuelve si la solicitud rechazada regresa a cotización. Si no hay a quién asignarla, queda una advertencia en el log;
  - un aviso que falla (por ejemplo, una plantilla con errores) queda en el log y no impide registrar la solicitud.
- El stock sigue el ajuste "Permitir pedir sin stock" de cada producto (`website_sale_stock`): la solicitud de pedido no lo cambia.
