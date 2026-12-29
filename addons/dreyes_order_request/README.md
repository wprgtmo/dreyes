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
- Confirmar la cotización crea la entrega y marca la solicitud como confirmada; cancelarla la marca como rechazada y cancela su transacción. Una solicitud rechazada que vuelve a cotización queda otra vez pendiente.
- Mientras está pendiente, el cliente no puede aceptarla ni pagarla desde el portal, y no se admite ningún pago de la orden con otra forma de pago.
- No se envía el correo nativo de "pago pendiente": el cliente no pagó nada.
- El stock sigue el ajuste "Permitir pedir sin stock" de cada producto (`website_sale_stock`): la solicitud de pedido no lo cambia.
