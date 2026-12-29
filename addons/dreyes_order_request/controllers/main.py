# -*- coding: utf-8 -*-
from odoo.http import request

from odoo.addons.website_sale.controllers.main import WebsiteSale


class OrderRequestWebsiteSale(WebsiteSale):
    def _get_shop_payment_values(self, order, **kwargs):
        values = super()._get_shop_payment_values(order, **kwargs)
        if request.website.dreyes_purchase_mode in ("order_request", "both"):
            values["submit_button_label"] = request.env._("Confirmar orden")
        return values

