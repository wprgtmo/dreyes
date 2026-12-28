# -*- coding: utf-8 -*-
from odoo import fields, models

from odoo.addons.dreyes_order_request import const


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    custom_mode = fields.Selection(selection_add=[(const.CUSTOM_MODE, "Solicitud de pedido")])

    def _get_default_payment_method_codes(self):
        """Override of `payment` to return the default payment method codes."""
        self.ensure_one()
        if self.custom_mode != const.CUSTOM_MODE:
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES
