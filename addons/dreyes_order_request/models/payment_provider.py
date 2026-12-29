# -*- coding: utf-8 -*-
from odoo import _, api, fields, models

from odoo.addons.dreyes_order_request import const
from odoo.addons.payment import utils as payment_utils


class PaymentProvider(models.Model):
    _inherit = "payment.provider"

    custom_mode = fields.Selection(selection_add=[(const.CUSTOM_MODE, "Solicitud de pedido")])

    def _get_default_payment_method_codes(self):
        """Override of `payment` to return the default payment method codes."""
        self.ensure_one()
        if self.custom_mode != const.CUSTOM_MODE:
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    @api.model
    def _get_compatible_providers(self, *args, sale_order_id=None, report=None, **kwargs):
        """Override of `payment` to offer only the providers allowed by the purchase mode.

        See `sale.order._dreyes_allows_provider`: the same rule is enforced on the transaction.
        """
        providers = super()._get_compatible_providers(
            *args, sale_order_id=sale_order_id, report=report, **kwargs
        )
        order = self.env["sale.order"].browse(sale_order_id).exists()
        allowed = providers.filtered(order._dreyes_allows_provider)
        payment_utils.add_to_report(
            report, providers - allowed, available=False,
            reason=_("no disponible para este pago según la modalidad de compra del sitio web"),
        )
        return allowed
