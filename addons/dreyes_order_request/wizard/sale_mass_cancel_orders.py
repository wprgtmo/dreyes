# -*- coding: utf-8 -*-
from odoo import _, models
from odoo.exceptions import UserError


class SaleMassCancelOrders(models.TransientModel):
    _inherit = "sale.mass.cancel.orders"

    def action_mass_cancel(self):
        """Override of `sale`: a pending request is rejected one by one, with a reason."""
        requests = self.sale_order_ids._dreyes_pending_requests()
        if requests:
            raise UserError(_(
                "Rechace las solicitudes de pedido una por una, indicando el motivo: %s",
                ", ".join(requests.mapped("name")),
            ))
        return super().action_mass_cancel()
