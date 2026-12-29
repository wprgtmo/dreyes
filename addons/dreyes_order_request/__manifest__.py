# -*- coding: utf-8 -*-
{
    "name": "Dreyes Order Request",
    "summary": "Forma de pago \"Solicitud de pedido\": el pedido se verifica antes del despacho.",
    "version": "19.0.1.2.0",
    "author": "Wilfredo",
    "website": "https://dreyeslatinmarket.com",
    "category": "DReyes/Sales",
    "application": False,
    "installable": True,
    "auto_install": False,
    "license": "LGPL-3",
    "depends": ["website_sale", "payment_custom", "sale_stock"],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "data": [
        "data/payment_method_data.xml",
        "data/payment_provider_data.xml",
        "data/order_request_mail_data.xml",
        "views/sale_order_views.xml",
        "views/res_config_settings_views.xml",
        "views/templates.xml",
    ],
}
