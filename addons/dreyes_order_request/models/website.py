# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.dreyes_order_request import const

PURCHASE_MODES = [
    ("online", "Pago en línea"),
    ("order_request", "Solicitud de pedido"),
    ("both", "Ambas"),
]


class Website(models.Model):
    _inherit = "website"

    dreyes_purchase_mode = fields.Selection(
        PURCHASE_MODES, string="Modalidad de compra", required=True, default="online",
        help="Pago en línea: el cliente paga en el checkout con las formas de pago habituales.\n"
             "Solicitud de pedido: el cliente envía el pedido sin pagar y ventas verifica la "
             "disponibilidad antes de confirmarlo.\n"
             "Ambas: el cliente elige.",
    )

    def _dreyes_allows_provider(self, provider):
        """Whether the purchase mode of this website offers ``provider``."""
        self.ensure_one()
        if self.dreyes_purchase_mode == "both":
            return True
        is_request = provider.custom_mode == const.CUSTOM_MODE
        return is_request == (self.dreyes_purchase_mode == "order_request")

    @api.model_create_multi
    def create(self, vals_list):
        websites = super().create(vals_list)
        websites._dreyes_ensure_order_request_provider()
        return websites

    def write(self, vals):
        res = super().write(vals)
        if "dreyes_purchase_mode" in vals or "company_id" in vals:
            self._dreyes_ensure_order_request_provider()
        return res

    def _dreyes_ensure_order_request_provider(self):
        """A website that takes order requests needs its company's provider enabled and published.

        The provider is no longer tied to one website: the purchase mode of each website decides
        where it is offered.
        """
        Provider = self.env["payment.provider"].sudo()
        for website in self.filtered(lambda w: w.dreyes_purchase_mode in ("order_request", "both")):
            provider = Provider.search([
                ("custom_mode", "=", const.CUSTOM_MODE), ("company_id", "=", website.company_id.id),
            ], limit=1)
            if not provider:
                raise UserError(_(
                    "La compañía %(company)s no tiene la forma de pago \"Solicitud de pedido\".",
                    company=website.company_id.display_name,
                ))
            values = {}
            if provider.state == "disabled":
                values["state"] = "enabled"
            if not provider.is_published:
                values["is_published"] = True
            if provider.website_id and provider.website_id != website:
                values["website_id"] = False
            if values:
                provider.write(values)
