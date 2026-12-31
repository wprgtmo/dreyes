# -*- coding: utf-8 -*-
import importlib.util
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import file_path
from odoo.tools.safe_eval import safe_eval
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
class TestOrderRequestNotices(TestOrderRequest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        group = cls.env.ref("sales_team.group_sale_salesman")
        cls.seller, cls.leader, cls.member = (Users.create({
            "name": name, "login": f"order_request_{name}", "email": f"{name}@example.com",
            "group_ids": [Command.link(group.id)],
        }) for name in ("seller", "leader", "member"))
        cls.team = cls.env["crm.team"].create({
            "name": "Order request team", "user_id": cls.leader.id, "member_ids": [Command.set(cls.member.ids)],
        })
        cls.website.salesteam_id = cls.team

    def _order(self, **values):
        order = super()._order()
        order.write({"team_id": self.team.id, "user_id": self.seller.id, **values})
        return order

    def _messages(self, order, subtype_xmlid):
        return order.message_ids.filtered(lambda m: m.subtype_id == self.env.ref(subtype_xmlid))

    def _activities(self, order):
        activity_type = self.env.ref("dreyes_order_request.mail_activity_type_verify_availability")
        return order.activity_ids.filtered(lambda a: a.activity_type_id == activity_type)

    def test_a_new_request_notifies_the_customer_the_team_and_the_salesperson(self):
        order = self._order()
        public = self.env.ref("base.public_user")
        tx = self._transaction(order)
        tx._set_pending()
        # The landing page post-processes the transaction as the public user.
        tx.with_user(public).sudo()._post_process()

        customer = self._messages(order, "dreyes_order_request.mt_order_request_customer_notice")
        self.assertEqual(len(customer), 1)
        self.assertEqual(customer.partner_ids, self.partner)
        self.assertIn(order.name, customer.subject)
        self.assertIn(self.product.display_name, customer.body)
        self.assertEqual(customer.author_id, order.company_id.partner_id)

        note = self._messages(order, "mail.mt_note").filtered(lambda m: "Nueva solicitud" in (m.subject or ""))
        self.assertEqual(len(note), 1)
        self.assertEqual(note.partner_ids, (self.seller | self.leader | self.member).partner_id)
        self.assertNotIn(self.partner, note.partner_ids)

        activity = self._activities(order)
        self.assertEqual(len(activity), 1)
        self.assertEqual(activity.user_id, self.seller)

    def test_reprocessing_the_transaction_does_not_repeat_the_notices(self):
        order = self._order()
        tx = self._request(order)
        count = len(order.message_ids)
        tx._post_process()
        self.assertEqual(len(order.message_ids), count)
        self.assertEqual(len(self._activities(order)), 1)

    def test_without_salesperson_the_team_leader_verifies(self):
        order = self._order(user_id=False)
        self._request(order)
        self.assertEqual(self._activities(order).user_id, self.leader)

    def test_the_verification_activity_closes_when_sales_decides(self):
        confirmed, rejected = self._order(), self._order()
        self._request(confirmed)
        self._request(rejected)
        confirmed.action_confirm()
        rejected._action_cancel()
        self.assertFalse(self._activities(confirmed))
        self.assertFalse(self._activities(rejected))

    def test_no_assignment_email_from_the_public_user(self):
        order = self._order()
        tx = self._transaction(order)
        tx._set_pending()
        tx.with_user(self.env.ref("base.public_user")).sudo()._post_process()
        self.assertTrue(self._activities(order))
        self.assertFalse(order.message_ids.filtered(lambda m: "assigned to you" in (m.subject or "")))
        self.assertFalse(self.env["mail.message"].search([
            ("model", "=", "sale.order"), ("res_id", "=", order.id),
            ("author_id", "=", self.env.ref("base.public_partner").id)]))

    def test_a_reopened_request_is_verified_again(self):
        order = self._order()
        self._request(order)
        order._action_cancel()
        self.assertFalse(self._activities(order))
        count = len(order.message_ids.filtered(lambda m: m.message_type == "comment"))
        order.action_draft()
        self.assertEqual(order.dreyes_order_request_state, "pending")
        self.assertEqual(self._activities(order).user_id, self.seller)
        # No new email to the customer or the team.
        self.assertEqual(len(order.message_ids.filtered(lambda m: m.message_type == "comment")), count)

    def test_a_failing_notice_does_not_block_the_request(self):
        order = self._order()
        with patch.object(type(order), "_dreyes_post_request_notice", side_effect=ValueError("broken template")), \
                self.assertLogs("odoo.addons.dreyes_order_request.models.sale_order", level="ERROR"):
            tx = self._request(order)
        self.assertEqual(tx.state, "pending")
        self.assertEqual(order.dreyes_order_request_state, "pending")
        self.assertFalse(self._activities(order))

    def test_the_website_salesperson_verifies_when_the_team_has_no_leader(self):
        website_seller = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "website seller", "login": "order_request_website_seller", "email": "ws@example.com",
            "group_ids": [Command.link(self.env.ref("sales_team.group_sale_salesman").id)],
        })
        self.website.salesperson_id = website_seller
        self.team.user_id = False
        order = self._order(user_id=False)
        self._request(order)
        self.assertEqual(self._activities(order).user_id, website_seller)

    def test_a_request_nobody_can_verify_is_logged(self):
        self.team.write({"user_id": False, "member_ids": [Command.clear()]})
        self.website.salesperson_id = False
        order = self._order(user_id=False)
        with self.assertLogs("odoo.addons.dreyes_order_request.models.sale_order", level="WARNING") as logs:
            self._request(order)
        self.assertIn(order.name, logs.output[0])
        self.assertFalse(self._activities(order))

    def test_other_payments_send_no_request_notice(self):
        wire = self.env["payment.provider"].create({
            "name": "Wire transfer test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
        })
        order = self._order()
        tx = self._transaction(order, provider=wire, method=wire.payment_method_ids[:1] or self.method)
        tx._set_pending()
        tx._post_process()
        self.assertFalse(self._messages(order, "dreyes_order_request.mt_order_request_customer_notice"))
        self.assertFalse(self._activities(order))


@tagged("post_install", "-at_install")
class TestOrderRequestVerification(TestOrderRequest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.other_product = cls.env["product.product"].create({
            "name": "Second request product", "type": "consu", "is_storable": True, "list_price": 4.0,
        })
        cls.third_product = cls.env["product.product"].create({
            "name": "Added by sales", "type": "consu", "is_storable": True, "list_price": 2.0,
        })

    def _customer_notices(self, order):
        subtype = self.env.ref("dreyes_order_request.mt_order_request_customer_notice")
        return order.message_ids.filtered(lambda m: m.subtype_id == subtype)

    def test_the_menu_lists_the_pending_requests(self):
        pending, confirmed = self._order(), self._order()
        self._request(pending)
        self._request(confirmed)
        confirmed.action_confirm()
        plain = self._order()
        action = self.env.ref("dreyes_order_request.action_order_requests")
        self.assertEqual(action.context, "{'search_default_dreyes_order_request_pending': 1}")
        domain = safe_eval(action.domain) + [("dreyes_order_request_state", "=", "pending")]
        found = self.env["sale.order"].search(domain)
        self.assertIn(pending, found)
        self.assertNotIn(confirmed, found)
        self.assertNotIn(plain, found)

    def test_availability_is_shown_and_shortages_highlighted(self):
        order = self._order()  # 3 units, 10 in stock
        order.order_line = [Command.create({"product_id": self.product.id, "product_uom_qty": 8}),
                            Command.create({"product_id": self.other_product.id, "product_uom_qty": 1})]
        self._request(order)
        first, second, missing = order.order_line
        self.assertTrue(all(order.order_line.mapped("dreyes_show_availability")))
        self.assertEqual(first.free_qty_today, 10)
        self.assertFalse(first.dreyes_short_of_stock)
        # The second line of the same product only has what the first one leaves.
        self.assertEqual(second.free_qty_today, 7)
        self.assertTrue(second.dreyes_short_of_stock)
        self.assertTrue(missing.dreyes_short_of_stock)
        # Not shown on a plain quotation.
        self.assertFalse(self._order().order_line.dreyes_show_availability)

    def test_confirming_without_changes_sends_the_final_order(self):
        order = self._order()
        self._request(order)
        self.assertEqual(order.dreyes_requested_lines[0]["qty"], 3)
        order.action_confirm()
        self.assertTrue(order.picking_ids)
        self.assertEqual(order._dreyes_request_changes(), [])
        notice = self._customer_notices(order).filtered(lambda m: "Confirmamos" in (m.subject or ""))
        self.assertEqual(len(notice), 1)
        self.assertEqual(notice.partner_ids, self.partner)
        self.assertEqual(notice.author_id, self.env.user.partner_id)
        self.assertNotIn("Ajustamos", notice.body)
        self.assertIn(self.product.display_name, notice.body)

    def test_confirming_with_changes_tells_the_customer_what_changed(self):
        order = self._order()
        order.order_line = [Command.create({"product_id": self.other_product.id, "product_uom_qty": 2})]
        self._request(order)
        first, second = order.order_line
        first.product_uom_qty = 2
        second.unlink()
        order.order_line = [Command.create({"product_id": self.third_product.id, "product_uom_qty": 5})]
        changes = {c["product"]: (c["requested"], c["final"]) for c in order._dreyes_request_changes()}
        self.assertEqual(changes, {
            self.product.display_name: (3, 2),
            self.other_product.display_name: (2, 0),
            self.third_product.display_name: (0, 5),
        })
        order.action_confirm()
        notice = self._customer_notices(order).filtered(lambda m: "Confirmamos" in (m.subject or ""))
        self.assertIn("Ajustamos", notice.body)
        self.assertIn(self.other_product.display_name, notice.body)

    def test_rejecting_requires_a_reason_cancels_and_tells_the_customer(self):
        order = self._order()
        self._request(order)
        action = order.with_context(dreyes_reject_wizard=True).action_cancel()
        self.assertEqual(action["res_model"], "dreyes.order.request.reject")
        self.assertEqual(order.state, "sent")
        Wizard = self.env["dreyes.order.request.reject"].with_context(action["context"])
        with self.assertRaises(UserError):
            Wizard.create({"reason": "   "}).action_reject()
        self.assertEqual(order.state, "sent")
        Wizard.create({"reason": "Sin existencias de <b>harina</b>"}).action_reject()
        self.assertEqual(order.state, "cancel")
        self.assertEqual(order.dreyes_order_request_state, "rejected")
        self.assertEqual(order.dreyes_order_request_reason, "Sin existencias de <b>harina</b>")
        notice = self._customer_notices(order).filtered(lambda m: "No pudimos" in (m.subject or ""))
        self.assertEqual(notice.partner_ids, self.partner)
        self.assertIn("Sin existencias de &lt;b&gt;harina&lt;/b&gt;", notice.body)
        with self.assertRaises(UserError):
            order._dreyes_reject_request("again")
        # Reopened: verified again, the old reason is gone.
        order.action_draft()
        self.assertFalse(order.dreyes_order_request_reason)

    def test_mass_cancel_refuses_pending_requests(self):
        request, plain = self._order(), self._order()
        self._request(request)
        wizard = self.env["sale.mass.cancel.orders"].create({"sale_order_ids": [Command.set((request | plain).ids)]})
        with self.assertRaises(UserError):
            wizard.action_mass_cancel()
        self.assertEqual(request.state, "sent")
        self.env["sale.mass.cancel.orders"].create({"sale_order_ids": [Command.set(plain.ids)]}).action_mass_cancel()
        self.assertEqual(plain.state, "cancel")

    def test_code_that_cancels_a_request_still_cancels_it(self):
        order = self._order()
        self._request(order)
        order.action_cancel()
        self.assertEqual(order.state, "cancel")
        self.assertEqual(order.dreyes_order_request_state, "rejected")

    def test_no_snapshot_means_no_reported_changes(self):
        order = self._order()
        self._request(order)
        order.dreyes_requested_lines = False
        self.assertEqual(order._dreyes_request_changes(), [])
        order.action_confirm()
        notice = self._customer_notices(order).filtered(lambda m: "Confirmamos" in (m.subject or ""))
        self.assertNotIn("Ajustamos", notice.body)

    def test_upgrade_snapshots_the_pending_requests(self):
        spec = importlib.util.spec_from_file_location(
            "dreyes_order_request_snapshot_migration",
            file_path("dreyes_order_request/migrations/19.0.1.3.0/post-migrate.py"))
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        order = self._order()
        self._request(order)
        order.dreyes_requested_lines = False
        migration.migrate(self.env.cr, "19.0.1.2.0")
        self.assertEqual(order.dreyes_requested_lines[0]["qty"], 3)
        self.assertEqual(order._dreyes_request_changes(), [])

    def test_each_column_shows_its_unit(self):
        dozen = self.env.ref("uom.product_uom_dozen")
        order = self._order()
        order.order_line.product_uom_id = dozen
        order.order_line.product_uom_qty = 2
        self._request(order)
        order.order_line.write({"product_uom_id": self.env.ref("uom.product_uom_unit").id, "product_uom_qty": 20})
        change, = order._dreyes_request_changes()
        self.assertEqual((change["requested"], change["requested_uom"]), (2, dozen.name))
        self.assertEqual((change["final"], change["final_uom"]), (20, self.env.ref("uom.product_uom_unit").name))

    def test_plain_quotations_cancel_as_usual(self):
        order = self._order()
        order.action_cancel()
        self.assertEqual(order.state, "cancel")
        self.assertFalse(order.dreyes_order_request_state)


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


@tagged("post_install", "-at_install")
class TestOrderRequestPortal(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.provider = cls.env.ref("dreyes_order_request.payment_provider_order_request")
        cls.method = cls.env.ref("dreyes_order_request.payment_method_order_request")
        cls.website = cls.env["website"].get_current_website()
        cls.website.dreyes_purchase_mode = "both"
        cls.card = cls.env["payment.provider"].create({
            "name": "Card test", "code": "custom", "custom_mode": "wire_transfer", "state": "test",
            "is_published": True,
            "payment_method_ids": [Command.set([cls.env.ref("payment_custom.payment_method_wire_transfer").id])],
        })
        cls.env.ref("payment_custom.payment_method_wire_transfer").active = True
        cls.user = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portal requester", "login": "portal_requester", "password": "portal_requester",
            "email": "requester@example.com", "group_ids": [Command.set([cls.env.ref("base.group_portal").id])],
        })
        cls.service = cls.env["product.product"].create({"name": "Portal service", "type": "service",
                                                         "list_price": 10.0, "sale_ok": True})

    def _request(self):
        order = self.env["sale.order"].create({
            "partner_id": self.user.partner_id.id, "website_id": self.website.id,
            "require_signature": True, "require_payment": True,
            "order_line": [Command.create({"product_id": self.service.id})],
        })
        tx = self.env["payment.transaction"].create({
            "provider_id": self.provider.id, "payment_method_id": self.method.id,
            "reference": self.env["payment.transaction"]._compute_reference("custom", prefix=order.name),
            "amount": order.amount_total, "currency_id": order.currency_id.id,
            "partner_id": order.partner_id.id, "sale_order_ids": [Command.set(order.ids)],
        })
        tx._set_pending()
        tx._post_process()
        self.assertEqual(order.dreyes_order_request_state, "pending")
        return order

    def test_the_customer_sees_the_state_of_each_request(self):
        pending, rejected, confirmed = self._request(), self._request(), self._request()
        rejected._dreyes_reject_request("Sin existencias")
        confirmed.action_confirm()
        self.authenticate("portal_requester", "portal_requester")

        orders = self.url_open("/my/orders").text
        for order in (pending, rejected, confirmed):
            self.assertIn(order.name, orders)
        self.assertIn("Pendiente de verificación", orders)
        self.assertIn("Rechazado", orders)
        self.assertIn("Confirmado", orders)
        quotes = self.url_open("/my/quotes").text
        self.assertNotIn(pending.name, quotes)

        page = self.url_open(f"/my/orders/{pending.id}?payment_amount={pending.amount_total}").text
        self.assertIn("Solicitud de pedido pendiente de verificación", page)
        self.assertNotIn("o_payment_form", page)
        self.assertNotIn('data-bs-target="#modalaccept"', page)
        # Control: a quotation sent from the backend can be accepted and paid.
        quotation = self.env["sale.order"].create({
            "partner_id": self.user.partner_id.id, "require_signature": True, "require_payment": True,
            "order_line": [Command.create({"product_id": self.service.id})],
        })
        quotation.action_quotation_sent()
        page = self.url_open(f"/my/orders/{quotation.id}").text
        self.assertIn('data-bs-target="#modalaccept"', page)
        page = self.url_open(f"/my/orders/{quotation.id}?payment_amount={quotation.amount_total}").text
        self.assertIn("o_payment_form", page)
        page = self.url_open(f"/my/orders/{rejected.id}").text
        self.assertIn("No pudimos confirmar su solicitud de pedido", page)
        self.assertIn("Sin existencias", page)
        self.assertNotIn("This quotation has been cancelled", page)

    def test_a_pending_request_cannot_be_accepted_or_paid_through_the_routes(self):
        order = self._request()
        self.authenticate("portal_requester", "portal_requester")
        token = order._portal_ensure_token()
        result = self.make_jsonrpc_request(f"/my/orders/{order.id}/accept", {
            "access_token": token, "name": "Portal requester", "signature": "R0lGODlhAQABAAAAACw=",
        })
        self.assertIn("error", result)
        self.assertFalse(order.signed_by)
        with self.assertRaises(JsonRpcException):
            self.make_jsonrpc_request(f"/my/orders/{order.id}/transaction", {
                "access_token": token, "provider_id": self.card.id,
                "payment_method_id": self.card.payment_method_ids.id, "token_id": None,
                "amount": order.amount_total, "flow": "redirect", "tokenization_requested": False,
                "landing_route": order.get_portal_url(), "is_validation": False,
            })
        self.assertEqual(order.state, "sent")
        self.assertEqual(order.transaction_ids.provider_id, self.provider)

    def test_a_confirmed_request_cancelled_later_is_shown_as_cancelled(self):
        order = self._request()
        order.action_confirm()
        order._action_cancel()
        self.assertEqual(order.dreyes_order_request_state, "confirmed")
        self.authenticate("portal_requester", "portal_requester")
        page = self.url_open(order.get_portal_url()).text
        self.assertIn("This quotation has been cancelled", page)
        self.assertNotIn("Solicitud de pedido confirmada", page)

    def test_a_confirmed_request_back_to_quotation_is_listed_as_a_quotation(self):
        order = self._request()
        order.action_confirm()
        order._action_cancel()
        order.action_draft()
        order.action_quotation_sent()
        self.assertEqual((order.state, order.dreyes_order_request_state), ("sent", "confirmed"))
        self.authenticate("portal_requester", "portal_requester")
        self.assertIn(order.name, self.url_open("/my/quotes").text)
        page = self.url_open(order.get_portal_url()).text
        self.assertNotIn("Solicitud de pedido confirmada", page)

    def test_the_dashboard_shows_the_pending_request(self):
        if not self.env["ir.module.module"].search_count([("name", "=", "dreyes_client"), ("state", "=", "installed")]):
            self.skipTest("dreyes_client is not installed")
        order = self._request()
        self.authenticate("portal_requester", "portal_requester")
        home = self.url_open("/my/home").text
        self.assertIn(order.name, home)
        self.assertIn("Pendiente de verificación", home)
