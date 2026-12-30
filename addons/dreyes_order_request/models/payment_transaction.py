# -*- coding: utf-8 -*-
from odoo import _, api, models
from odoo.exceptions import ValidationError

from odoo.addons.dreyes_order_request import const


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    @api.model_create_multi
    def create(self, vals_list):
        """Apply the purchase mode of the website, whatever the route that creates the transaction.

        Also refuse any other payment of an order request until sales confirms it.

        Paying (or signing) the sent quotation would confirm it and create the delivery
        without the availability check; this also covers the portal routes called directly.
        """
        txs = super().create(vals_list)
        for tx in txs:
            if not tx.sale_order_ids._dreyes_allows_provider(tx.provider_id):
                raise ValidationError(_("Esta forma de pago no está disponible para este pago."))
            if tx.provider_id.custom_mode != const.CUSTOM_MODE and tx.sale_order_ids._dreyes_pending_requests():
                raise ValidationError(_(
                    "Este pedido está pendiente de verificación: no se puede pagar hasta que ventas lo confirme."
                ))
        return txs

    def _post_process(self):
        """Override of `payment`: an order request is never confirmed here.

        The transaction stays pending and `sale` leaves the order as a sent quotation, with
        no delivery and no reserved stock, until sales checks the availability (unlike cash on
        delivery or pay on site, which confirm the order right away).
        """
        request_txs = self.filtered(
            lambda tx: tx.provider_id.custom_mode == const.CUSTOM_MODE and tx.state == "pending"
        )
        new_requests = request_txs.sale_order_ids.filtered(
            lambda so: so.state in ("draft", "sent") and not so.dreyes_order_request_state
        )
        new_requests.write({"dreyes_order_request_state": "pending"})
        new_requests._dreyes_snapshot_request()
        super()._post_process()
        # Only orders that just became requests: reprocessing the transaction notifies nobody.
        new_requests.sudo()._dreyes_notify_new_request()
