# -*- coding: utf-8 -*-
import importlib.util
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tools.misc import file_path
from odoo.tests import HttpCase, JsonRpcException, TransactionCase, tagged

from odoo.addons.sale.models.sale_order import SaleOrder


@tagged("post_install", "-at_install")
class TestOrderRequest(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env.ref("dreyes_order_request.payment_provider_order_request")
        cls.method = cls.env.ref("dreyes_order_request.payment_method_order_request")
        cls.installed_provider = (cls.provider.state, cls.provider.is_published)
        cls.website = cls.env["website"].create({
            "name": "Order request shop", "company_id": cls.env.company.id, "dreyes_purchase_mode": "both",
        })
        cls.partner = cls.env["res.partner"].create({"name": "Order request buyer", "email": "buyer@example.com"})
        cls.product = cls.env["product.product"].create({
            "name": "Order request product", "type": "consu", "is_storable": True, "list_price": 10.0,
        })
        warehouse = cls.env["stock.warehouse"].search([("company_id", "=", cls.env.company.id)], limit=1)
        cls.env["stock.quant"]._update_available_quantity(cls.product, warehouse.lot_stock_id, 10)

    def _order(self):
        return self.env["sale.order"].create({
            "partner_id": self.partner.id, "website_id": self.website.id,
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
        self.assertEqual(self.installed_provider, ("enabled", False))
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
        website.dreyes_purchase_mode = "order_request"
        self.assertTrue(provider.is_published)
        card = self.env["payment.provider"].create({
            "name": "Card test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
            "is_published": True,
        })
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
        def pay(provider, method):
            return self.make_jsonrpc_request(f"/shop/payment/transaction/{order.id}", {
                "access_token": order._portal_ensure_token(),
                "provider_id": provider.id, "payment_method_id": method.id, "token_id": None,
                "amount": order.amount_total, "flow": "redirect", "tokenization_requested": False,
                "landing_route": "/shop/payment/validate", "is_validation": False,
            })

        # The website only takes order requests: another provider is refused, even sent by hand.
        with self.assertRaises(JsonRpcException):
            pay(card, card.payment_method_ids[:1] or method)
        self.assertFalse(order.transaction_ids)
        response = pay(provider, method)
        tx = order.transaction_ids
        self.assertEqual(len(tx), 1)
        self.assertEqual(response["reference"], tx.reference)
        self.url_open("/payment/custom/process", data={"reference": tx.reference})
        self.assertEqual(tx.state, "pending")
        tx._post_process()
        self.assertEqual(order.state, "sent")
        self.assertEqual(order.dreyes_order_request_state, "pending")
        self.assertFalse(order.picking_ids)


@tagged("post_install", "-at_install")
class TestPurchaseMode(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.request_provider = cls.env.ref("dreyes_order_request.payment_provider_order_request")
        cls.request_provider.write({"state": "disabled", "is_published": False})
        cls.request_method = cls.env.ref("dreyes_order_request.payment_method_order_request")
        cls.website = cls.env["website"].create({"name": "Purchase mode test", "company_id": cls.env.company.id})
        cls.card = cls.env["payment.provider"].create({
            "name": "Card test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
            "is_published": True, "company_id": cls.env.company.id,
        })
        cls.partner = cls.env["res.partner"].create({"name": "Purchase mode buyer"})
        cls.product = cls.env["product.product"].create({"name": "Mode service", "type": "service", "list_price": 5})

    def _order(self, website=None):
        return self.env["sale.order"].create({
            "partner_id": self.partner.id, "website_id": (website or self.website).id if website is not False else False,
            "order_line": [Command.create({"product_id": self.product.id})],
        })

    def _offered(self, order=None, **kwargs):
        return self.env["payment.provider"]._get_compatible_providers(
            self.env.company.id, self.partner.id, 100.0, website_id=self.website.id,
            sale_order_id=order.id if order else None, **kwargs)

    def _transaction(self, provider, order=None):
        method = self.request_method if provider == self.request_provider else (
            provider.payment_method_ids[:1] or self.request_method)
        return self.env["payment.transaction"].create({
            "provider_id": provider.id,
            "payment_method_id": method.id,
            "reference": self.env["payment.transaction"]._compute_reference(
                provider.code, prefix=order.name if order else "INV"),
            "amount": 5.0,
            "currency_id": self.env.company.currency_id.id,
            "partner_id": self.partner.id,
            "sale_order_ids": [Command.set(order.ids if order else [])],
        })

    def test_new_websites_pay_online(self):
        self.assertEqual(self.website.dreyes_purchase_mode, "online")
        self.assertNotIn(self.request_provider, self._offered(self._order()))

    def test_choosing_order_requests_enables_and_publishes_the_provider(self):
        other_site = self.env["website"].create({"name": "Other site", "company_id": self.env.company.id})
        self.request_provider.website_id = other_site
        self.website.dreyes_purchase_mode = "order_request"
        self.assertEqual(self.request_provider.state, "enabled")
        self.assertTrue(self.request_provider.is_published)
        self.assertFalse(self.request_provider.website_id)

    def test_moving_a_website_to_another_company_sets_up_its_provider(self):
        self.website.dreyes_purchase_mode = "order_request"
        company = self.env["res.company"].create({"name": "Purchase mode company"})
        provider = self.env["payment.provider"].sudo().search([
            ("custom_mode", "=", "order_request"), ("company_id", "=", company.id)])
        self.assertTrue(provider)
        self.assertFalse(provider.is_published)
        self.website.company_id = company
        self.assertTrue(provider.is_published)
        self.assertEqual(provider.state, "enabled")

    def test_each_mode_offers_its_providers_to_shop_quotations(self):
        order = self._order()
        self.website.dreyes_purchase_mode = "order_request"
        offered = self._offered(order)
        self.assertIn(self.request_provider, offered)
        self.assertNotIn(self.card, offered)

        self.website.dreyes_purchase_mode = "both"
        offered = self._offered(order)
        self.assertIn(self.request_provider, offered)
        self.assertIn(self.card, offered)

        self.website.dreyes_purchase_mode = "online"
        report = {}
        offered = self._offered(order, report=report)
        self.assertNotIn(self.request_provider, offered)
        self.assertIn(self.card, offered)
        self.assertFalse(report["providers"][self.request_provider]["available"])

    def test_other_payments_are_always_online(self):
        """Confirmed orders, invoices and links, backend quotations: online, never a request."""
        for mode in ("order_request", "both"):
            self.website.dreyes_purchase_mode = mode
            confirmed = self._order()
            confirmed.action_confirm()
            for offered in (self._offered(confirmed), self._offered(), self._offered(self._order(website=False))):
                self.assertNotIn(self.request_provider, offered, mode)
                self.assertIn(self.card, offered, mode)

    def test_the_mode_is_enforced_on_the_transaction(self):
        quotation = self._order()
        # Online website: an order request built by hand is refused.
        with self.assertRaises(ValidationError):
            self._transaction(self.request_provider, quotation)
        self.website.dreyes_purchase_mode = "order_request"
        # Order requests only: the shop quotation cannot be paid online.
        with self.assertRaises(ValidationError):
            self._transaction(self.card, quotation)
        # Never an order request for a payment without an order (an invoice, a link)...
        with self.assertRaises(ValidationError):
            self._transaction(self.request_provider)
        # ...which is paid online, like a confirmed order.
        self._transaction(self.card)
        confirmed = self._order()
        confirmed.action_confirm()
        with self.assertRaises(ValidationError):
            self._transaction(self.request_provider, confirmed)
        self._transaction(self.card, confirmed)
        self._transaction(self.request_provider, quotation)

    def test_upgrade_keeps_order_requests_where_they_were_published(self):
        spec = importlib.util.spec_from_file_location(
            "dreyes_order_request_purchase_mode_migration",
            file_path("dreyes_order_request/migrations/19.0.1.1.0/post-migrate.py"))
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        other = self.env["website"].create({"name": "Other company site", "company_id": self.env.company.id})
        pinned = self.env["website"].create({"name": "Pinned site", "company_id": self.env.company.id})
        # Not published: nothing changes.
        migration.migrate(self.env.cr, "19.0.1.0.0")
        self.assertEqual((self.website | other | pinned).mapped("dreyes_purchase_mode"), ["online"] * 3)
        # Published for one website: only that one.
        self.request_provider.write({"state": "enabled", "is_published": True, "website_id": pinned.id})
        migration.migrate(self.env.cr, "19.0.1.0.0")
        self.assertEqual(pinned.dreyes_purchase_mode, "both")
        self.assertEqual(other.dreyes_purchase_mode, "online")
        # Published for every website of the company.
        self.request_provider.website_id = False
        migration.migrate(self.env.cr, "19.0.1.0.0")
        self.assertEqual((self.website | other).mapped("dreyes_purchase_mode"), ["both", "both"])
