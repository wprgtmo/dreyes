# -*- coding: utf-8 -*-
from odoo import fields, models

from odoo.addons.dreyes_order_request import const


class SaleOrder(models.Model):
    _inherit = "sale.order"

    dreyes_order_request_state = fields.Selection(
        [
            ("pending", "Pendiente de verificación"),
            ("confirmed", "Confirmada"),
            ("rejected", "Rechazada"),
        ],
        string="Solicitud de pedido", readonly=True, copy=False, index=True, tracking=True,
        help="Pedido enviado desde la tienda con la forma de pago \"Solicitud de pedido\": "
             "ventas verifica la disponibilidad antes de confirmarlo.",
    )

    def _dreyes_allows_provider(self, provider):
        """Whether ``provider`` may be used to pay these orders (an empty recordset: no order).

        The purchase mode of a website only governs its new orders: a quotation of the shop.
        An order request is only a way to send such an order; anything else (a confirmed order,
        an invoice, a quotation made in the backend, a payment link) is paid online as usual.
        """
        is_request = provider.custom_mode == const.CUSTOM_MODE
        checkout = len(self) == 1 and self.state in ("draft", "sent") and self.website_id
        if not checkout:
            return not is_request
        return self.website_id._dreyes_allows_provider(provider)

    def _dreyes_pending_requests(self):
        return self.filtered(lambda so: so.dreyes_order_request_state == "pending")

    def action_confirm(self):
        res = super().action_confirm()
        self.filtered(
            lambda so: so.dreyes_order_request_state in ("pending", "rejected") and so.state == "sale"
        ).write({"dreyes_order_request_state": "confirmed"})
        return res

    def _action_cancel(self):
        requests = self._dreyes_pending_requests()
        res = super()._action_cancel()
        rejected = requests.filtered(lambda so: so.state == "cancel")
        rejected.write({"dreyes_order_request_state": "rejected"})
        rejected.transaction_ids.filtered(
            lambda tx: tx.state == "pending" and tx.provider_id.custom_mode == const.CUSTOM_MODE
        )._set_canceled()
        return res

    def action_draft(self):
        rejected = self.filtered(lambda so: so.dreyes_order_request_state == "rejected" and so.state == "cancel")
        res = super().action_draft()
        # Back to a quotation: the request has to be verified again.
        rejected.filtered(lambda so: so.state == "draft").write({"dreyes_order_request_state": "pending"})
        return res

    def _send_payment_succeeded_for_order_mail(self):
        """Override of `sale`: an order request was not paid, so no "payment pending" email."""
        others = self - self._dreyes_pending_requests()
        return super(SaleOrder, others)._send_payment_succeeded_for_order_mail()

    def _has_to_be_signed(self):
        """Override of `sale`: a pending request cannot be accepted from the portal."""
        return super()._has_to_be_signed() and self.dreyes_order_request_state != "pending"

    def _has_to_be_paid(self):
        """Override of `sale`: a pending request cannot be paid from the portal."""
        return super()._has_to_be_paid() and self.dreyes_order_request_state != "pending"
