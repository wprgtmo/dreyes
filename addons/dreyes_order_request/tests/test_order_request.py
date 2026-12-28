# -*- coding: utf-8 -*-
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.sale.models.sale_order import SaleOrder


@tagged("post_install", "-at_install")
class TestOrderRequest(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env.ref("dreyes_order_request.payment_provider_order_request")
        cls.method = cls.env.ref("dreyes_order_request.payment_method_order_request")
        cls.partner = cls.env["res.partner"].create({"name": "Order request buyer", "email": "buyer@example.com"})
        cls.product = cls.env["product.product"].create({
            "name": "Order request product", "type": "consu", "is_storable": True, "list_price": 10.0,
        })
        warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.env["stock.quant"]._update_available_quantity(cls.product, warehouse.lot_stock_id, 10)

    def _order(self):
        return self.env["sale.order"].create({
            "partner_id": self.partner.id,
            "order_line": [Command.create({"product_id": self.product.id, "product_uom_qty": 3})],
        })

    def _transaction(self, order, provider=None, method=None):
        provider = provider or self.provider
        return self.env["payment.transaction"].create({
            "provider_id": provider.id,
            "payment_method_id": (method or self.method).id,
            "reference": self.env["payment.transaction"]._compute_reference(provider.code, prefix=order.name),
            "amount": order.amount_total,
            "currency_id": order.currency_id.id,
            "partner_id": order.partner_id.id,
            "sale_order_ids": [Command.set(order.ids)],
        })

    def _request(self, order):
        tx = self._transaction(order)
        tx._set_pending()
        tx._post_process()
        return tx

    def test_provider_is_installed_enabled_but_not_published(self):
        self.assertEqual((self.provider.code, self.provider.custom_mode), ("custom", "order_request"))
        self.assertEqual(self.provider.state, "enabled")
        self.assertFalse(self.provider.is_published)
        self.assertIn(self.method, self.provider.payment_method_ids)
        self.assertEqual(self.provider._get_default_payment_method_codes(), {"order_request"})

    def test_order_request_leaves_a_sent_quotation_without_delivery(self):
        order = self._order()
        tx = self._request(order)
        self.assertEqual(tx.state, "pending")
        self.assertEqual(order.state, "sent")
        self.assertEqual(order.dreyes_order_request_state, "pending")
        self.assertFalse(order.picking_ids)
        self.assertTrue(order.reference)
        # Nothing is reserved: the whole stock is still free.
        self.assertEqual(self.product.free_qty, 10)

    def test_confirming_the_request_creates_the_delivery(self):
        order = self._order()
        self._request(order)
        order.action_confirm()
        self.assertEqual(order.state, "sale")
        self.assertEqual(order.dreyes_order_request_state, "confirmed")
        self.assertTrue(order.picking_ids)

    def test_cancelling_the_request_rejects_it_and_cancels_its_transaction(self):
        order = self._order()
        tx = self._request(order)
        order._action_cancel()
        self.assertEqual(order.state, "cancel")
        self.assertEqual(order.dreyes_order_request_state, "rejected")
        self.assertEqual(tx.state, "cancel")

    def test_request_state_follows_the_order_after_a_rejection(self):
        order = self._order()
        self._request(order)
        order._action_cancel()
        order.action_draft()
        self.assertEqual(order.dreyes_order_request_state, "pending")
        order._action_cancel()
        order.action_draft()
        order.action_confirm()
        self.assertEqual(order.state, "sale")
        self.assertEqual(order.dreyes_order_request_state, "confirmed")

    def test_no_payment_pending_email_for_an_order_request(self):
        order = self._order()
        with patch.object(SaleOrder, "_send_order_notification_mail", autospec=True) as send:
            self._request(order)
        self.assertFalse(send.called)

    def test_a_pending_request_cannot_be_accepted_or_paid_from_the_portal(self):
        order = self._order()
        self._request(order)
        order.write({"require_signature": True, "require_payment": True})
        self.assertFalse(order._has_to_be_signed())
        self.assertFalse(order._has_to_be_paid())
        wire = self.env["payment.provider"].create({
            "name": "Card test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
        })
        with self.assertRaises(ValidationError):
            self._transaction(order, provider=wire, method=wire.payment_method_ids[:1] or self.method)
        # Once sales confirms it, the order can be paid (e.g. collected on delivery).
        order.action_confirm()
        self._transaction(order, provider=wire, method=wire.payment_method_ids[:1] or self.method)

    def test_other_payment_providers_are_not_order_requests(self):
        wire = self.env["payment.provider"].create({
            "name": "Wire transfer test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
        })
        order = self._order()
        tx = self._transaction(order, provider=wire, method=wire.payment_method_ids[:1] or self.method)
        with patch.object(SaleOrder, "_send_order_notification_mail", autospec=True) as send:
            tx._set_pending()
            tx._post_process()
        self.assertFalse(order.dreyes_order_request_state)
        self.assertTrue(send.called)
        # A plain quotation confirmed from the backend is not an order request either.
        other = self._order()
        other.action_confirm()
        self.assertFalse(other.dreyes_order_request_state)


@tagged("post_install", "-at_install")
class TestOrderRequestCheckout(HttpCase):
    def test_checkout_with_order_request_sends_the_quotation_without_payment(self):
        provider = self.env.ref("dreyes_order_request.payment_provider_order_request")
        method = self.env.ref("dreyes_order_request.payment_method_order_request")
        website = self.env["website"].get_current_website()
        provider.write({"is_published": True, "website_id": website.id})
        service = self.env["product.product"].create({"name": "Checkout service", "type": "service",
                                                      "list_price": 25.0, "sale_ok": True})
        partner = self.env["res.partner"].create({
            "name": "Checkout buyer", "email": "checkout@example.com", "street": "1 Main St", "city": "Austin",
            "zip": "78701", "country_id": self.env.ref("base.us").id, "state_id": self.env.ref("base.state_us_43").id,
        })
        order = self.env["sale.order"].create({
            "partner_id": partner.id, "website_id": website.id,
            "order_line": [Command.create({"product_id": service.id, "product_uom_qty": 2})],
        })
        response = self.make_jsonrpc_request(f"/shop/payment/transaction/{order.id}", {
            "access_token": order._portal_ensure_token(),
            "provider_id": provider.id, "payment_method_id": method.id, "token_id": None,
            "amount": order.amount_total, "flow": "redirect", "tokenization_requested": False,
            "landing_route": "/shop/payment/validate", "is_validation": False,
        })
        tx = order.transaction_ids
        self.assertEqual(len(tx), 1)
        self.assertEqual(response["reference"], tx.reference)
        self.url_open("/payment/custom/process", data={"reference": tx.reference})
        self.assertEqual(tx.state, "pending")
        tx._post_process()
        self.assertEqual(order.state, "sent")
        self.assertEqual(order.dreyes_order_request_state, "pending")
        self.assertFalse(order.picking_ids)
