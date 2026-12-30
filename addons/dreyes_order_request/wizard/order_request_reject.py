# -*- coding: utf-8 -*-
from odoo import fields, models


class OrderRequestReject(models.TransientModel):
    _name = "dreyes.order.request.reject"
    _description = "Rechazar solicitud de pedido"

    order_id = fields.Many2one("sale.order", string="Orden", required=True, readonly=True, ondelete="cascade")
    reason = fields.Text(string="Motivo", required=True,
                         help="Se le envía al cliente en el aviso de rechazo.")

    def action_reject(self):
        self.ensure_one()
        self.order_id._dreyes_reject_request(self.reason)
        return {"type": "ir.actions.act_window_close"}
