# Dreyes Order Request

Forma de pago **"Solicitud de pedido"** para el eCommerce: el cliente termina el checkout sin pagar y la orden queda como cotización enviada, sin entrega y sin reservar stock, hasta que ventas verifique la disponibilidad.

- Proveedor de pago `custom` con `custom_mode = 'order_request'`, el mismo mecanismo que la transferencia bancaria, el Pago contra entrega y el Pago en tienda.
- Al instalarse queda **habilitado pero no publicado**: se publica (o se limita a un sitio web) desde *Facturación / Sitio web → Configuración → Proveedores de pago*.
- La orden lleva el estado de la solicitud (`Pendiente de verificación`, `Confirmada`, `Rechazada`), visible en la orden, en la lista de cotizaciones y con los filtros "Solicitudes pendientes" y "Solicitudes de pedido".
- Confirmar la cotización crea la entrega y marca la solicitud como confirmada; cancelarla la marca como rechazada y cancela su transacción. Una solicitud rechazada que vuelve a cotización queda otra vez pendiente.
- Mientras está pendiente, el cliente no puede aceptarla ni pagarla desde el portal, y no se admite ningún pago de la orden con otra forma de pago.
- No se envía el correo nativo de "pago pendiente": el cliente no pagó nada.
