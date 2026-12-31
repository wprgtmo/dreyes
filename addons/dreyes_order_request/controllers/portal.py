# -*- coding: utf-8 -*-
from odoo.fields import Domain
from odoo.http import request

from odoo.addons.sale.controllers.portal import CustomerPortal


class OrderRequestCustomerPortal(CustomerPortal):
    """Order requests are listed with the customer's orders, not as quotations to accept."""

    def _prepare_quotations_domain(self, partner):
        # Same requests as those added to the orders below; a confirmed request that goes back
        # to a quotation is a regular quotation again.
        return Domain(super()._prepare_quotations_domain(partner)) & Domain(
            "dreyes_order_request_state", "not in", ("pending", "rejected"))

    def _prepare_orders_domain(self, partner):
        requests = Domain("partner_id", "child_of", [partner.commercial_partner_id.id]) & Domain(
            "dreyes_order_request_state", "in", ("pending", "rejected"))
        return Domain(super()._prepare_orders_domain(partner)) | requests

    def portal_order_page(self, order_id, *args, payment_amount=None, **kwargs):
        """No payment form for a pending or rejected request, even with a payment amount in the URL.

        A pending request is neither accepted nor paid until sales confirms it; the payment of
        any other provider is also refused when the transaction is created.
        """
        order_sudo = request.env["sale.order"].sudo().browse(order_id).exists()
        if order_sudo.dreyes_order_request_state in ("pending", "rejected"):
            payment_amount = None
        return super().portal_order_page(order_id, *args, payment_amount=payment_amount, **kwargs)
