# -*- coding: utf-8 -*-
import base64
import json
import io
from types import SimpleNamespace
from unittest.mock import patch

from lxml import html
from PIL import Image
from werkzeug.datastructures import FileStorage

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged

from ..controllers.main import DreyesDistProfile
from ..hooks import migrate_existing_profiles


@tagged("post_install", "-at_install")
class TestDistributionProfile(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Distributors are priced with pricelists: run with the feature enabled, as in production.
        cls.env.ref("base.group_user").implied_ids = [(4, cls.env.ref("product.group_product_pricelist").id)]
        cls.company = cls.env["res.company"].create({"name": "Distribution Test"})
        cls.website = cls.env["website"].create({
            "name": "Distribution Test", "domain": "distribution-test.example.com",
            "company_id": cls.company.id, "signup_form_type": "extended",
        })
        cls.pricelist = cls.env["product.pricelist"].create({
            "name": "Wholesale Test", "company_id": cls.company.id,
        })
        cls.segment = cls.env["dreyes.market.segment"].create({
            "name": "Independent", "company_id": cls.company.id, "pricelist_id": cls.pricelist.id,
        })
        cls.partner = cls.env["res.partner"].create({
            "name": "Buyer Test", "first_name": "Ana", "last_name": "Buyer",
            "email": "buyer@example.com", "street": "1 Main St", "city": "Austin",
            "state_id": cls.env.ref("base.state_us_43").id, "zip": "78701",
            "country_id": cls.env.ref("base.us").id, "phone": "+1 5125550100",
        })
        cls.portal_user = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Buyer Test", "login": "buyer-dist-test@example.com", "partner_id": cls.partner.id,
            "company_id": cls.company.id, "company_ids": [(6, 0, [cls.company.id])],
            "group_ids": [(6, 0, [cls.env.ref("base.group_portal").id])],
        })
        cls.reviewer = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Distribution Reviewer", "login": "reviewer-dist-test@example.com",
            "email": "reviewer@example.com", "company_id": cls.company.id,
            "company_ids": [(6, 0, [cls.company.id])],
            "group_ids": [(6, 0, [cls.env.ref("dreyes_dist.group_distribution_reviewer").id])],
        })
        cls.profile = cls.env["dreyes.distributor.profile"].create({
            "partner_id": cls.partner.id, "company_id": cls.company.id, "website_id": cls.website.id,
            "legal_business_name": "Buyer LLC", "ein": "123456789", "tax_permit_number": "12345678901",
            "segment_id": cls.segment.id, "state": "under_review",
        })
        attachment = cls.env["ir.attachment"].create({
            "name": "permit.pdf", "datas": base64.b64encode(b"test permit"),
            "mimetype": "application/pdf", "res_model": cls.profile._name, "res_id": cls.profile.id,
        })
        permit = cls.env["dreyes.distributor.permit"].create({
            "profile_id": cls.profile.id, "attachment_id": attachment.id, "filename": attachment.name,
            "mimetype": attachment.mimetype,
        })
        cls.profile.current_permit_id = permit

    def _save_portal_address(self, logo=None, profile_state="no_profile", **post):
        controller = DreyesDistProfile()
        self.profile.state = profile_state
        mock_request = SimpleNamespace(
            env=self.env, httprequest=SimpleNamespace(files={"company_logo": logo} if logo else {}),
        )
        with (
            patch("odoo.http.request", mock_request),
            patch("odoo.addons.dreyes_dist.controllers.main.request", mock_request),
            patch.object(controller, "_read_upload", return_value=False),
        ):
            controller._save(self.profile, post)

    def test_portal_uploads_and_keeps_company_logo(self):
        image = io.BytesIO()
        Image.new("RGB", (16, 16), "red").save(image, format="PNG")
        image.seek(0)
        logo = FileStorage(stream=image, filename="company.png", content_type="image/png")
        self._save_portal_address(logo=logo, phone="5125550100")
        saved_logo = self.profile.company_logo
        self.assertTrue(saved_logo)
        with Image.open(io.BytesIO(base64.b64decode(saved_logo))) as saved:
            self.assertEqual(saved.size, (16, 16))
        self.assertEqual(self.partner.phone, "5125550100")
        self._save_portal_address()
        self.assertEqual(self.profile.company_logo, saved_logo)

    def test_portal_rejects_invalid_company_logo_before_saving(self):
        logo = FileStorage(stream=io.BytesIO(b"not an image"), filename="company.png")
        original_street = self.partner.street
        with self.assertRaisesRegex(UserError, "imagen válida"):
            self._save_portal_address(logo=logo, street="Must not be saved")
        self.assertEqual(self.partner.street, original_street)
        self.assertFalse(self.profile.company_logo)

    def test_saving_profile_under_review_notifies_reviewers_in_the_chatter(self):
        self._save_portal_address(profile_state="under_review", street="Updated address")
        message = self.profile.message_ids[:1]
        self.assertEqual(message.subtype_id, self.env.ref("mail.mt_note"))
        self.assertEqual(message.subject, "Perfil modificado durante la revisión")
        self.assertIn("actualizó su expediente", message.body)
        self.assertIn(self.reviewer.partner_id, message.notified_partner_ids)
        self.assertNotIn(self.partner, message.notified_partner_ids)
        self.assertEqual(self.partner.street, "Updated address")

    def test_reviewer_notifications_include_inherited_group_members(self):
        group = self.env["res.groups"].create({
            "name": "Inherited Distribution Reviewers",
            "implied_ids": [(4, self.env.ref("dreyes_dist.group_distribution_reviewer").id)],
        })
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Inherited reviewer", "login": "inherited-reviewer@example.com",
            "email": "inherited-reviewer@example.com", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])], "group_ids": [(6, 0, group.ids)],
        })
        self.assertIn(user.partner_id, self.profile._reviewer_partners())
        user.active = False
        self.assertNotIn(user.partner_id, self.profile._reviewer_partners())

    def test_portal_country_is_always_usa(self):
        self._save_portal_address(
            country_id=str(self.env.ref("base.mx").id),
            state_id=str(self.env.ref("base.state_us_43").id),
        )
        self.assertEqual(self.partner.country_id, self.env.ref("base.us"))
        self.assertEqual(self.partner.state_id, self.env.ref("base.state_us_43"))

    def test_portal_rejects_non_usa_state_before_saving(self):
        state = self.env["res.country.state"].search([("country_id.code", "=", "MX")], limit=1)
        self.assertTrue(state)
        original_street = self.partner.street
        with self.assertRaisesRegex(UserError, "estado de USA"):
            self._save_portal_address(state_id=str(state.id), street="Must not be saved")
        self.assertEqual(self.partner.street, original_street)

    def test_portal_blank_state_still_saves_usa(self):
        self._save_portal_address(state_id="")
        self.assertEqual(self.partner.country_id, self.env.ref("base.us"))
        self.assertFalse(self.partner.state_id)

    def test_review_and_approval_activate_segment_pricelist(self):
        profile = self.profile.with_user(self.reviewer)
        profile.action_mark_reviewed()
        self.assertEqual(profile.state, "pending_approval")
        profile.action_approve()
        self.assertEqual(profile.state, "approved")
        self.assertTrue(profile.can_purchase)
        self.assertEqual(self.partner.with_company(self.company).property_product_pricelist, self.pricelist)

    def test_segment_change_requires_new_approval(self):
        self.profile.with_user(self.reviewer).action_mark_reviewed()
        self.profile.with_user(self.reviewer).action_approve()
        other_pricelist = self.env["product.pricelist"].create({"name": "Wholesale 2", "company_id": self.company.id})
        other_segment = self.env["dreyes.market.segment"].create({
            "name": "Chain", "company_id": self.company.id, "pricelist_id": other_pricelist.id,
        })
        self.profile.segment_id = other_segment
        self.assertEqual(self.profile.state, "pending_approval")
        self.assertFalse(self.profile.can_purchase)

    def test_corrections_require_reason_and_suspend_purchase(self):
        self.profile.with_user(self.reviewer).action_mark_reviewed()
        self.profile.with_user(self.reviewer).action_approve()
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_request_corrections()
        self.profile.correction_reason = "Upload a readable permit."
        self.profile.with_user(self.reviewer).action_request_corrections()
        self.assertEqual(self.profile.state, "no_profile")
        self.assertFalse(self.profile.can_purchase)

    def test_tax_number_formats(self):
        with self.assertRaises(ValidationError):
            self.profile.ein = "123"
        with self.assertRaises(ValidationError):
            self.profile.tax_permit_number = "TX-123"

    def test_segment_company_and_archive_guards(self):
        other_company = self.env["res.company"].create({"name": "Other Test"})
        other_pricelist = self.env["product.pricelist"].create({"name": "Other", "company_id": other_company.id})
        with self.assertRaises(ValidationError):
            self.env["dreyes.market.segment"].create({
                "name": "Invalid", "company_id": self.company.id, "pricelist_id": other_pricelist.id,
            })
        self.profile.with_user(self.reviewer).action_mark_reviewed()
        self.profile.with_user(self.reviewer).action_approve()
        with self.assertRaises(UserError):
            self.segment.active = False

    def test_distribution_site_purchase_gate(self):
        website = self.website.with_user(self.portal_user)
        self.assertFalse(website._dreyes_can_purchase())
        product = self.env["product.template"].create({"name": "Protected product", "list_price": 99.0})
        self.assertEqual(product.with_user(self.portal_user)._get_sales_prices(website)[product.id]["price_reduce"], 0)
        self.profile.with_user(self.reviewer).action_mark_reviewed()
        self.profile.with_user(self.reviewer).action_approve()
        self.assertTrue(website._dreyes_can_purchase())

    def test_existing_user_migration_is_idempotent(self):
        second_partner = self.env["res.partner"].create({"name": "Legacy incomplete"})
        self.env["res.users"].with_context(no_reset_password=True).create({
            "name": second_partner.name, "login": "legacy-incomplete@example.com", "partner_id": second_partner.id,
            "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        migrate_existing_profiles(self.env)
        migrate_existing_profiles(self.env)
        profiles = self.env["dreyes.distributor.profile"].search([
            ("partner_id", "=", second_partner.id), ("company_id", "=", self.company.id),
        ])
        self.assertEqual(len(profiles), 1)
        self.assertEqual(profiles.state, "no_profile")

    def test_legacy_tax_permit_migration_moves_the_file_to_the_history(self):
        import importlib.util
        from odoo.tools.misc import file_path
        spec = importlib.util.spec_from_file_location(
            "dreyes_dist_permit_migration", file_path("dreyes_dist/migrations/19.0.2.3.0/post-migrate.py"))
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        legacy = self.env["ir.attachment"].create({
            "name": "legacy-permit.pdf", "datas": base64.b64encode(b"%PDF-1.4 legacy"), "mimetype": "application/pdf",
            "res_model": "res.partner", "res_id": self.partner.id, "public": True})
        no_profile = self.env["res.partner"].create({"name": "Legacy customer without profile", "is_company": True})
        orphan = self.env["ir.attachment"].create({
            "name": "orphan-permit.pdf", "datas": base64.b64encode(b"%PDF-1.4 orphan"), "mimetype": "application/pdf",
            "public": True})
        self.profile.current_permit_id = False
        self.env.cr.execute("ALTER TABLE res_partner ADD COLUMN IF NOT EXISTS tax_permit_attachment_id integer")
        self.env.cr.execute("UPDATE res_partner SET tax_permit_attachment_id = %s WHERE id = %s", (legacy.id, self.partner.id))
        self.env.cr.execute("UPDATE res_partner SET tax_permit_attachment_id = %s WHERE id = %s", (orphan.id, no_profile.id))
        migration.migrate(self.env.cr, "19.0.2.2.0")
        migration.migrate(self.env.cr, "19.0.2.2.0")
        self.env.invalidate_all()
        permit = self.profile.permit_ids.filtered(lambda p: p.attachment_id == legacy)
        self.assertEqual(len(permit), 1)
        self.assertEqual(self.profile.current_permit_id, permit)
        self.assertEqual(permit.filename, "legacy-permit.pdf")
        self.assertEqual((legacy.res_model, legacy.res_id, legacy.public),
                         ("dreyes.distributor.profile", self.profile.id, False))
        # A customer without a profile keeps the file, private, in its chatter (only once).
        self.assertEqual((orphan.res_model, orphan.res_id, orphan.public), ("res.partner", no_profile.id, False))
        notes = self.env["mail.message"].search([
            ("model", "=", "res.partner"), ("res_id", "=", no_profile.id), ("attachment_ids", "in", orphan.ids)])
        self.assertEqual(len(notes), 1)
        self.assertTrue(orphan.exists())

    def test_internal_users_never_get_a_distributor_profile(self):
        Profile = self.env["dreyes.distributor.profile"]
        employee = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Internal Employee", "login": "internal-dist-test@example.com",
            "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        self.assertFalse(self.website._dreyes_profile_for_partner(employee.partner_id, create=True))
        self.assertFalse(self.website.with_user(employee)._dreyes_current_profile(create=True))
        self.assertFalse(Profile.search([("partner_id", "=", employee.partner_id.commercial_partner_id.id)]))
        with self.assertRaises(UserError):
            Profile.create({"partner_id": employee.partner_id.id, "company_id": self.company.id,
                            "website_id": self.website.id})

        new_buyer = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "New Portal Buyer", "login": "new-portal-dist-test@example.com",
            "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        profile = self.website.with_user(new_buyer)._dreyes_current_profile(create=True)
        self.assertEqual(profile.partner_id, new_buyer.partner_id.commercial_partner_id)
        self.assertEqual(profile.state, "no_profile")

    def test_unapproved_cart_add_and_quantity_updates_are_blocked(self):
        order = self.env["sale.order"].with_company(self.company).create({
            "partner_id": self.partner.id, "company_id": self.company.id,
            "website_id": self.website.id, "pricelist_id": self.pricelist.id,
        })
        product = self.env["product.product"].create({"name": "Blocked cart product"})
        with self.assertRaises(UserError):
            order._cart_add(product.id)
        with self.assertRaises(UserError):
            order._cart_update_line_quantity(0, 2)
        self.assertFalse(order.order_line)

    def test_approval_reprices_existing_draft_cart(self):
        product = self.env["product.product"].create({"name": "Repriced product", "list_price": 100.0})
        self.env["product.pricelist.item"].create({
            "pricelist_id": self.pricelist.id, "product_id": product.id,
            "applied_on": "0_product_variant", "compute_price": "fixed", "fixed_price": 75.0,
        })
        order = self.env["sale.order"].with_company(self.company).create({
            "partner_id": self.partner.id, "company_id": self.company.id, "website_id": self.website.id,
            "order_line": [(0, 0, {"product_id": product.id, "product_uom_qty": 1, "price_unit": 100.0})],
        })
        self.profile.with_user(self.reviewer).action_mark_reviewed()
        self.profile.with_user(self.reviewer).action_approve()
        self.assertEqual(order.pricelist_id, self.pricelist)
        self.assertEqual(order.order_line.price_unit, 75.0)


    def _approve(self):
        self.profile.write({"state": "pending_approval"})
        self.profile.with_user(self.reviewer).action_approve()
        self.assertEqual(self.profile.state, "approved")

    def test_losing_approval_withdraws_segment_pricelist_and_reprices_drafts(self):
        default = self.env["product.pricelist"].create({"name": "Default Test", "company_id": self.company.id, "sequence": 1})
        manual = self.env["product.pricelist"].create({"name": "Manual Test", "company_id": self.company.id})
        product = self.env["product.product"].create({"name": "Segment product", "list_price": 100.0})
        for pricelist, price in ((self.pricelist, 75.0), (manual, 60.0)):
            self.env["product.pricelist.item"].create({
                "pricelist_id": pricelist.id, "product_id": product.id,
                "applied_on": "0_product_variant", "compute_price": "fixed", "fixed_price": price,
            })
        Order = self.env["sale.order"].with_company(self.company)
        partner = self.partner.with_company(self.company)
        other_segment = self.env["dreyes.market.segment"].create({
            "name": "Other segment", "company_id": self.company.id,
            "pricelist_id": self.env["product.pricelist"].create({"name": "Other Test", "company_id": self.company.id}).id,
        })

        def corrections():
            self.profile.correction_reason = "Fix the permit."
            self.profile.with_user(self.reviewer).action_request_corrections()

        def portal_edit():
            # The portal saves an approved profile back to review (controllers/main.py).
            self.profile.sudo().write({"state": "under_review", "approved_at": False, "approved_by_id": False})

        def segment_change():
            self.profile.segment_id = other_segment

        for name, lose_approval in (("corrections", corrections), ("portal edit", portal_edit), ("segment", segment_change)):
            with self.subTest(name):
                self.profile.segment_id = self.segment
                self._approve()
                self.assertEqual(partner.specific_property_product_pricelist, self.pricelist)
                line = [(0, 0, {"product_id": product.id, "product_uom_qty": 1})]
                cart = Order.create({"partner_id": self.partner.id, "company_id": self.company.id,
                                     "website_id": self.website.id, "order_line": line})
                quote = Order.create({"partner_id": self.partner.id, "company_id": self.company.id, "order_line": line})
                kept = Order.create({"partner_id": self.partner.id, "company_id": self.company.id,
                                     "pricelist_id": manual.id, "order_line": line})
                self.assertEqual((cart | quote).order_line.mapped("price_unit"), [75.0, 75.0])

                lose_approval()

                self.assertNotEqual(self.profile.state, "approved")
                self.assertFalse(partner.specific_property_product_pricelist)
                self.assertEqual(partner.property_product_pricelist, default)
                # The cart is repriced at once.
                self.assertEqual(cart.pricelist_id, default)
                self.assertEqual(cart.order_line.price_unit, 100.0)
                # The backend quotation keeps its prices until the salesperson updates them.
                self.assertEqual(quote.pricelist_id, default)
                self.assertEqual(quote.order_line.price_unit, 75.0)
                self.assertTrue(quote.show_update_pricelist)
                self.assertEqual(kept.pricelist_id, manual)
                self.assertEqual(kept.order_line.price_unit, 60.0)
                (cart | quote | kept).unlink()

    def test_approval_moves_backend_quotes_without_touching_manual_prices(self):
        default = self.env["product.pricelist"].create({"name": "Default Test", "company_id": self.company.id, "sequence": 1})
        promo = self.env["product.pricelist"].create({"name": "Promo Test", "company_id": self.company.id})
        product = self.env["product.product"].create({"name": "Quoted product", "list_price": 100.0})
        Order = self.env["sale.order"].with_company(self.company)
        line = [(0, 0, {"product_id": product.id, "product_uom_qty": 1, "price_unit": 90.0, "discount": 10.0})]
        quote = Order.create({"partner_id": self.partner.id, "company_id": self.company.id, "order_line": line})
        self.assertEqual(quote.pricelist_id, default)
        promo_quote = Order.create({"partner_id": self.partner.id, "company_id": self.company.id,
                                    "pricelist_id": promo.id, "order_line": line})
        self._approve()
        self.assertEqual(quote.pricelist_id, self.pricelist)
        self.assertTrue(quote.show_update_pricelist)
        self.assertEqual((quote.order_line.price_unit, quote.order_line.discount), (90.0, 10.0))
        self.assertEqual(promo_quote.pricelist_id, promo)
        self.assertFalse(promo_quote.show_update_pricelist)

    def test_losing_approval_keeps_orders_when_segment_pricelist_is_the_default(self):
        self.pricelist.sequence = 0
        partner = self.partner.with_company(self.company)
        self.assertEqual(partner.property_product_pricelist, self.pricelist)
        self._approve()
        cart = self.env["sale.order"].with_company(self.company).create({
            "partner_id": self.partner.id, "company_id": self.company.id, "website_id": self.website.id,
            "order_line": [(0, 0, {"product_id": self.env["product.product"].create({"name": "P", "list_price": 10.0}).id})],
        })
        self.profile.correction_reason = "Fix the permit."
        self.profile.with_user(self.reviewer).action_request_corrections()
        self.assertFalse(partner.specific_property_product_pricelist)
        self.assertEqual(cart.pricelist_id, self.pricelist)

    def test_losing_approval_keeps_a_pricelist_set_by_hand(self):
        manual = self.env["product.pricelist"].create({"name": "Hand-picked", "company_id": self.company.id})
        self._approve()
        partner = self.partner.with_company(self.company)
        partner.specific_property_product_pricelist = manual
        self.profile.correction_reason = "Fix the permit."
        self.profile.with_user(self.reviewer).action_request_corrections()
        self.assertEqual(partner.specific_property_product_pricelist, manual)


    # -- Company + person contact model (#6) ---------------------------------------

    def _save_as_portal_user(self, user=None, profile=None, **post):
        controller = DreyesDistProfile()
        env = self.env(user=user or self.portal_user)
        profile = profile or self.profile
        mock_request = SimpleNamespace(env=env, httprequest=SimpleNamespace(files={}))
        values = dict({
            "first_name": "Ana", "last_name": "Buyer", "email": "buyer@example.com",
            "street": "9 Market St", "city": "Austin", "state_id": str(self.env.ref("base.state_us_43").id),
            "zip": "78702", "phone": "+1 5125550199", "ein": "123456789", "tax_permit_number": "12345678901",
        }, **post)
        with (
            patch("odoo.http.request", mock_request),
            patch("odoo.addons.dreyes_dist.controllers.main.request", mock_request),
            patch.object(controller, "_read_upload", return_value=False),
        ):
            controller._save(profile.sudo(), values)

    def test_portal_profile_with_legal_name_creates_the_customer_company(self):
        person = self.partner
        self.assertEqual(self.profile.partner_id, person)
        self._save_as_portal_user(legal_business_name="Buyer Foods LLC")

        company = self.profile.partner_id
        self.assertTrue(company.is_company)
        self.assertEqual(company.name, "Buyer Foods LLC")
        self.assertEqual(person.parent_id, company)
        self.assertEqual(person.commercial_partner_id, company)
        self.assertEqual((person.name, person.first_name, person.last_name), ("Ana Buyer", "Ana", "Buyer"))
        self.assertEqual((company.street, company.zip, company.phone), ("9 Market St", "78702", "+1 5125550199"))
        self.assertEqual(person.street, "9 Market St")  # contacts follow the company address
        self.assertEqual(company.email, "buyer@example.com")
        self.assertEqual((self.profile.contact_first_name, self.profile.contact_last_name), ("Ana", "Buyer"))
        self.assertTrue(self.profile.is_complete)
        self.assertEqual(self.website.with_user(self.portal_user)._dreyes_current_profile(create=True), self.profile)

        self._save_as_portal_user(legal_business_name="Buyer Foods Group LLC", first_name="Ana María")
        self.assertEqual(self.profile.partner_id, company)
        self.assertEqual(company.name, "Buyer Foods Group LLC")
        self.assertEqual(person.name, "Ana María Buyer")
        self.assertFalse(company.first_name)

    def test_portal_profile_without_legal_name_keeps_the_person(self):
        self._save_as_portal_user(legal_business_name="")
        self.assertEqual(self.profile.partner_id, self.partner)
        self.assertFalse(self.partner.parent_id)
        self.assertEqual(self.partner.street, "9 Market St")

    def test_promotion_moves_the_approved_pricelist_to_the_company(self):
        self._approve()
        person = self.partner.with_company(self.company)
        self.assertEqual(person.specific_property_product_pricelist, self.pricelist)
        company = self.partner._dreyes_promote_to_company("Buyer Promoted LLC")
        self.assertEqual(self.profile.partner_id, company)
        self.assertEqual(self.profile.state, "approved")
        self.assertEqual(company.with_company(self.company).specific_property_product_pricelist, self.pricelist)
        self.assertEqual(person.specific_property_product_pricelist, self.pricelist)  # synced from the company

    def test_portal_user_created_on_the_company_keeps_the_company_name(self):
        company = self.env["res.partner"].create({"name": "Acme LLC", "is_company": True, "email": "acme@example.com"})
        profile = self.env["dreyes.distributor.profile"].create({
            "partner_id": company.id, "company_id": self.company.id, "website_id": self.website.id,
            "legal_business_name": "Acme LLC"})
        user = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Acme LLC", "login": "acme-company-user@example.com", "partner_id": company.id,
            "company_id": self.company.id, "company_ids": [(6, 0, [self.company.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self._save_as_portal_user(user=user, profile=profile, legal_business_name="Acme LLC", email="ana@acme.example")
        self.assertEqual(company.name, "Acme LLC")
        self.assertFalse(company.first_name)
        contact = profile._dreyes_primary_contact()
        self.assertEqual(contact.parent_id, company)
        self.assertEqual((contact.name, contact.email), ("Ana Buyer", "ana@acme.example"))
        self.assertEqual(company.street, "9 Market St")

    def test_promotion_keeps_the_commercial_data_of_the_person(self):
        manual = self.env["product.pricelist"].create({"name": "Person pricelist", "company_id": self.company.id})
        person = self.partner.with_company(self.company)
        person.write({"vat": "US-123", "specific_property_product_pricelist": manual.id})
        company = self.partner._dreyes_promote_to_company("Commercial Data LLC")
        self.assertEqual(company.vat, "US-123")
        self.assertEqual(company.with_company(self.company).specific_property_product_pricelist, manual)
        self.assertEqual(person.vat, "US-123")
        self.assertEqual(person.specific_property_product_pricelist, manual)

    def test_customer_notifications_reach_the_person_and_the_company(self):
        company = self.partner._dreyes_promote_to_company("Notify LLC")
        company.email = "office@notify.example"
        self.partner.email = "ana@notify.example"
        mails = self.env["mail.mail"].search([])
        self.profile.correction_reason = "Falta el EIN"
        self.profile.notify_customer("dreyes_dist.mail_template_profile_corrections")
        message = self.profile.message_ids[:1]
        self.assertEqual(message.subtype_id, self.env.ref("dreyes_dist.mt_profile_customer_notice"))
        self.assertEqual(message.subject, "Correcciones requeridas en su perfil")
        self.assertIn("Falta el EIN", message.body)
        self.assertEqual(message.notified_partner_ids, self.partner | company)
        self.assertNotIn(self.reviewer.partner_id, message.notified_partner_ids)
        sent = (self.env["mail.mail"].search([]) - mails).recipient_ids
        self.assertEqual(sent, self.partner | company)

    def test_customer_notices_come_from_the_company_and_skip_internal_followers(self):
        self.company.email = "office@company.example"
        self.profile.message_subscribe(partner_ids=self.reviewer.partner_id.ids)
        mails = self.env["mail.mail"].search([])
        self.profile.with_user(self.reviewer).notify_customer("dreyes_dist.mail_template_profile_approved")
        message = self.profile.message_ids[:1]
        self.assertEqual(message.author_id, self.reviewer.partner_id)
        self.assertNotIn(self.reviewer.partner_id, message.notified_partner_ids)
        mail = self.env["mail.mail"].search([]) - mails
        self.assertIn("office@company.example", mail.email_from)
        self.assertEqual(mail.recipient_ids, self.partner)

    def test_customer_notification_sent_once_when_person_and_company_share_the_email(self):
        company = self.partner._dreyes_promote_to_company("Same Mail LLC")
        company.email = self.partner.email
        self.profile.notify_customer("dreyes_dist.mail_template_profile_approved")
        self.assertEqual(self.profile.message_ids[:1].notified_partner_ids, self.partner)

    def test_review_activity_goes_to_the_last_reviewer_and_closes_on_approval(self):
        activity_type = self.env.ref("dreyes_dist.mail_activity_type_profile_review")
        # The CRM card carries it when dreyes_dist_clients is installed, else the profile.
        holder = self.profile.sudo()._dreyes_review_holders()[-1]
        reviews = lambda: self.env["mail.activity"].search([
            ("res_model", "=", holder._name), ("res_id", "=", holder.id),
            ("activity_type_id", "=", activity_type.id)])
        self.profile.notify_reviewers("dreyes_dist.mail_template_review_submitted")
        self.assertFalse(reviews(), "no reviewer has worked on the profile yet")
        self.profile.with_user(self.reviewer).notify_customer("dreyes_dist.mail_template_profile_pending_approval")
        self.profile.notify_reviewers("dreyes_dist.mail_template_review_modified")
        self.profile.notify_reviewers("dreyes_dist.mail_template_review_updated")
        self.assertEqual(reviews().user_id, self.reviewer)
        self.assertEqual(len(reviews()), 1)
        self.profile.state = "under_review"
        self.profile.state = "no_profile"
        self.assertFalse(reviews())

    def test_default_reviewer_gets_the_review_of_a_new_profile(self):
        activity_type = self.env.ref("dreyes_dist.mail_activity_type_profile_review")
        holder = self.profile.sudo()._dreyes_review_target()
        reviews = lambda: self.env["mail.activity"].search([
            ("res_model", "=", holder._name), ("res_id", "=", holder.id),
            ("activity_type_id", "=", activity_type.id)])
        outsider = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Not a reviewer", "login": "not-reviewer-dist@example.com", "company_id": self.company.id,
            "company_ids": [(6, 0, [self.company.id])], "group_ids": [(6, 0, self.env.ref("base.group_user").ids)]})
        self.company.dreyes_default_reviewer_id = outsider
        self.profile.notify_reviewers("dreyes_dist.mail_template_review_submitted")
        self.assertFalse(reviews(), "only an active reviewer can get the review")
        self.company.dreyes_default_reviewer_id = self.reviewer
        self.profile.notify_reviewers("dreyes_dist.mail_template_review_submitted")
        self.assertEqual(reviews().user_id, self.reviewer)

    def test_contact_model_migration(self):
        Partner = self.env["res.partner"]
        Profile = self.env["dreyes.distributor.profile"]

        def profile_for(partner, **vals):
            return Profile.create(dict({"partner_id": partner.id, "company_id": self.company.id,
                                        "website_id": self.website.id}, **vals))

        person = Partner.create({"name": "Legacy Person", "first_name": "Leo", "last_name": "Person"})
        person_profile = profile_for(person, legal_business_name="Legacy Person LLC")
        unnamed = Partner.create({"name": "No Legal Name"})
        unnamed_profile = profile_for(unnamed)
        bare = Partner.create({"name": "Bare Co", "is_company": True, "first_name": "Bea", "last_name": "Bare",
                               "email": "bare@example.com"})
        profile_for(bare)
        nameless = Partner.create({"name": "Nameless Co", "is_company": True, "first_name": "Nia", "last_name": "Less"})
        nameless_contact = Partner.create({"name": "Front desk", "parent_id": nameless.id})
        profile_for(nameless)
        named = Partner.create({"name": "Named Co", "is_company": True, "first_name": "Old", "last_name": "Names"})
        named_contact = Partner.create({"name": "Real Person", "parent_id": named.id, "first_name": "Real", "last_name": "Person"})
        profile_for(named)
        hooked = Partner.create({"name": "Hooked Person"})
        hooked_profile = profile_for(hooked, legal_business_name=" hooked person ")  # copied by the install hook

        Profile._dreyes_migrate_contact_model()
        Profile._dreyes_migrate_contact_model()  # idempotent

        self.assertTrue(person_profile.partner_id.is_company)
        self.assertEqual(person_profile.partner_id.name, "Legacy Person LLC")
        self.assertEqual(person.parent_id, person_profile.partner_id)
        self.assertEqual(unnamed_profile.partner_id, unnamed)
        self.assertEqual(len(bare.child_ids), 1)
        self.assertEqual((bare.child_ids.name, bare.child_ids.email), ("Bea Bare", "bare@example.com"))
        self.assertEqual((nameless_contact.first_name, nameless_contact.last_name), ("Nia", "Less"))
        self.assertEqual(nameless_contact.name, "Front desk")
        self.assertEqual((named_contact.first_name, named_contact.last_name), ("Real", "Person"))
        self.assertEqual(len(named.child_ids), 1)
        self.assertEqual(hooked_profile.partner_id, hooked)
        self.assertFalse(hooked.parent_id)


@tagged("post_install", "-at_install")
class TestDistributionPortal(HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.website = cls.env["website"].create({
            "name": "Distribution HTTP Test", "domain": cls.base_url(),
            "company_id": cls.env.company.id, "signup_form_type": "extended",
        })
        cls.product = cls.env["product.template"].create({
            "name": "Distribution HTTP Product", "list_price": 99.0, "is_published": True,
            "website_id": cls.website.id,
        })
        cls.http_headers = {}
        cls.login = "portal-http-dist-test@example.com"
        cls.password = "portal-http-dist-test"
        partner = cls.env["res.partner"].create({"name": "Portal HTTP Test", "email": cls.login, "zip": "78701"})
        cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": partner.name, "login": cls.login, "password": cls.password, "partner_id": partner.id,
            "company_id": cls.website.company_id.id,
            "company_ids": [(6, 0, [cls.website.company_id.id])],
            "group_ids": [(6, 0, [cls.env.ref("base.group_portal").id])],
        })

    def test_signup_with_a_backend_customer_email_sends_the_invitation(self):
        self.env["ir.config_parameter"].sudo().set_param("auth_signup.invitation_scope", "b2c")
        self.authenticate(None, None)
        customer = self.env["res.partner"].create({
            "name": "Backend Customer LLC", "is_company": True, "email": "backend-customer@example.com",
            "first_name": "Bo", "last_name": "Backend", "company_id": self.website.company_id.id,
        })
        profile = self.env["dreyes.distributor.profile"].create({
            "partner_id": customer.id, "company_id": self.website.company_id.id, "website_id": self.website.id,
        })
        Users = self.env["res.users"].with_context(active_test=False)
        partners_before = self.env["res.partner"].search_count([])
        data = {
            "login": "Backend-Customer@example.com", "name": "Someone", "password": "Signup-Test-123",
            "confirm_password": "Signup-Test-123", "csrf_token": http.Request.csrf_token(self),
        }
        response = self.url_open("/web/signup", data=data)
        self.assertEqual(response.status_code, 200)
        self.assertIn("le enviamos un email", response.text)
        user = Users.search([("login", "=", "backend-customer@example.com")])
        self.assertEqual(len(user), 1)
        self.assertTrue(user._is_portal())
        self.assertEqual(user.partner_id.parent_id, customer)
        self.assertEqual(user.partner_id.name, "Bo Backend")
        self.assertFalse(user.login_date)  # nobody is signed in: the email owner activates it
        self.assertEqual(self.env["res.partner"].search_count([]), partners_before + 1)
        self.assertIn("backend-customer@example.com", profile.message_ids[0].body)

        # Signing up again: the account now exists and the native message applies.
        response = self.url_open("/web/signup", data=dict(data, csrf_token=http.Request.csrf_token(self)))
        self.assertNotIn("le enviamos un email", response.text)
        self.assertEqual(len(Users.search([("login", "=", "backend-customer@example.com")])), 1)

    def _signup(self, login):
        return self.url_open("/web/signup", data={
            "login": login, "name": "Visitor", "password": "Signup-Test-123",
            "confirm_password": "Signup-Test-123", "csrf_token": http.Request.csrf_token(self),
        })

    def test_signup_never_attaches_to_a_customer_whose_emails_users_control(self):
        """A portal customer plants someone else's email on its company or a delivery
        address: that person's sign-up must create an independent account."""
        self.env["ir.config_parameter"].sudo().set_param("auth_signup.invitation_scope", "b2c")
        self.authenticate(None, None)
        company_id = self.website.company_id.id
        attacker = self.env["res.partner"].create({
            "name": "Attacker LLC", "is_company": True, "email": "victim@example.com", "company_id": company_id})
        self.env["res.partner"].create({"name": "Drop", "parent_id": attacker.id, "type": "delivery",
                                        "email": "victim2@example.com"})
        attacker_person = self.env["res.partner"].create({"name": "Attacker", "parent_id": attacker.id,
                                                          "email": "attacker@example.com"})
        self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Attacker", "login": "attacker@example.com", "partner_id": attacker_person.id,
            "company_id": company_id, "company_ids": [(6, 0, [company_id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self.env["dreyes.distributor.profile"].create({
            "partner_id": attacker.id, "company_id": company_id, "website_id": self.website.id})
        for login in ("victim@example.com", "victim2@example.com"):
            with self.subTest(login):
                self.authenticate(None, None)
                response = self._signup(login)
                self.assertNotIn("le enviamos un email", response.text)
                victim = self.env["res.users"].search([("login", "=", login)])
                self.assertEqual(len(victim), 1)
                self.assertNotEqual(victim.partner_id.commercial_partner_id, attacker)

    def test_failed_signup_invitation_leaves_nothing_behind(self):
        self.env["ir.config_parameter"].sudo().set_param("auth_signup.invitation_scope", "b2c")
        self.authenticate(None, None)
        customer = self.env["res.partner"].create({
            "name": "Failing LLC", "is_company": True, "email": "failing@example.com",
            "company_id": self.website.company_id.id})
        self.env["dreyes.distributor.profile"].create({
            "partner_id": customer.id, "company_id": self.website.company_id.id, "website_id": self.website.id})
        Profile = type(self.env["dreyes.distributor.profile"])
        with patch.object(Profile, "_dreyes_invite_contact", side_effect=UserError("boom")):
            response = self._signup("failing@example.com")
        self.assertIn("Contáctenos", response.text)
        self.assertFalse(customer.child_ids)
        self.assertFalse(self.env["res.users"].with_context(active_test=False).search([("login", "=", "failing@example.com")]))

    def test_signup_with_a_new_email_creates_the_account(self):
        self.env["ir.config_parameter"].sudo().set_param("auth_signup.invitation_scope", "b2c")
        self.authenticate(None, None)
        response = self.url_open("/web/signup", data={
            "login": "brand-new-dist@example.com", "name": "Brand New", "password": "Signup-Test-123",
            "confirm_password": "Signup-Test-123", "csrf_token": http.Request.csrf_token(self),
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.env["res.users"].search([("login", "=", "brand-new-dist@example.com")]))

    def test_internal_user_browsing_distribution_site_gets_no_profile(self):
        admin = self.env.ref("base.user_admin")
        partners = admin.partner_id | admin.partner_id.commercial_partner_id
        Profile = self.env["dreyes.distributor.profile"].sudo()
        before = Profile.search([("partner_id", "in", partners.ids)])
        self.authenticate("admin", "admin")
        for url in ("/", "/my/home", "/shop"):
            self.assertEqual(self.url_open(url, headers=self.http_headers).status_code, 200, url)
        response = self.url_open("/my/distributor-profile", headers=self.http_headers, allow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/my/home"))
        self.assertEqual(Profile.search([("partner_id", "in", partners.ids)]), before)

    def test_portal_user_of_internal_company_sees_unavailable_profile(self):
        company_partner = self.env["res.partner"].create({"name": "Staff-owned company", "is_company": True})
        self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Staff owner", "login": "staff-owner-dist-test", "partner_id": company_partner.id,
            "company_id": self.website.company_id.id, "company_ids": [(6, 0, [self.website.company_id.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        contact = self.env["res.partner"].create({"name": "Portal contact", "parent_id": company_partner.id})
        self.env["res.users"].with_context(no_reset_password=True).create({
            "name": contact.name, "login": "portal-contact-dist-test", "password": "portal-contact-dist-test",
            "partner_id": contact.id, "company_id": self.website.company_id.id,
            "company_ids": [(6, 0, [self.website.company_id.id])],
            "group_ids": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        self.authenticate("portal-contact-dist-test", "portal-contact-dist-test")
        response = self.url_open("/my/distributor-profile", headers=self.http_headers)
        self.assertEqual(response.status_code, 200)
        self.assertIn("Perfil de distribuidor no disponible", response.text)
        self.assertNotIn("Guardar borrador", response.text)
        self.assertFalse(self.env["dreyes.distributor.profile"].sudo().search([("partner_id", "=", company_partner.id)]))

    def test_internal_user_previews_segment_prices_without_buying(self):
        pricelist = self.env["product.pricelist"].create({
            "name": "Preview wholesale", "company_id": self.website.company_id.id,
            "item_ids": [(0, 0, {"applied_on": "1_product", "product_tmpl_id": self.product.id,
                                 "compute_price": "fixed", "fixed_price": 42.0})],
        })
        self.env["dreyes.market.segment"].create({
            "name": "Preview segment", "company_id": self.website.company_id.id, "pricelist_id": pricelist.id,
        })
        self.authenticate("admin", "admin")
        shop = self.url_open("/shop", headers=self.http_headers)
        self.assertNotIn("Precio disponible al aprobar la cuenta", shop.text)
        self.assertIn("Preview segment", shop.text)
        self.assertIn("99.00", shop.text)
        self.url_open("/shop/dreyes_price_preview/%s" % pricelist.id, headers=self.http_headers)
        self.assertIn("42.00", self.url_open("/shop", headers=self.http_headers).text)
        response = self.url_open("/shop/cart/add", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "id": 1, "params": {
                "product_template_id": self.product.id, "product_id": self.product.product_variant_id.id, "quantity": 1},
        }), headers={"Content-Type": "application/json"})
        self.assertIn("Su cuenta debe estar aprobada", response.json()["error"]["data"]["message"])
        other = self.env["product.pricelist"].create({"name": "Not a segment", "company_id": self.website.company_id.id})
        self.assertEqual(self.url_open("/shop/dreyes_price_preview/%s" % other.id, headers=self.http_headers).status_code, 404)
        self.authenticate(self.login, self.password)
        self.assertEqual(self.url_open("/shop/dreyes_price_preview/%s" % pricelist.id, headers=self.http_headers).status_code, 404)

    def test_cart_json_routes_reject_unapproved_account(self):
        self.authenticate(self.login, self.password)
        requests = [
            ("/shop/cart/add", {"product_template_id": self.product.id,
                                "product_id": self.product.product_variant_id.id, "quantity": 1}),
            ("/shop/cart/update", {"line_id": 0, "quantity": 2}),
        ]
        for route, params in requests:
            response = self.url_open(route, data=json.dumps({
                "jsonrpc": "2.0", "method": "call", "params": params, "id": 1,
            }), headers={"Content-Type": "application/json"})
            self.assertEqual(response.status_code, 200)
            self.assertIn("Su cuenta debe estar aprobada", response.json()["error"]["data"]["message"])
        self.assertFalse(self.env["sale.order"].search_count([("website_id", "=", self.website.id)]))

    def test_profile_and_catalog_are_available_without_approval(self):
        self.authenticate(self.login, self.password)
        profile_response = self.url_open("/my/distributor-profile", headers=self.http_headers)
        self.assertEqual(profile_response.status_code, 200)
        self.assertIn("Guardar borrador", profile_response.text)
        document = html.fromstring(profile_response.content)
        self.assertEqual(document.xpath("//input[@name='zip']/@value"), ["78701"])
        self.assertFalse(document.xpath("//select[@name='phone_code']"))
        self.assertIn("Sin perfil", profile_response.text)
        shop_response = self.url_open("/shop", headers=self.http_headers)
        self.assertEqual(shop_response.status_code, 200)
        self.assertIn("Precio disponible al aprobar la cuenta", shop_response.text)
        cart_response = self.url_open("/shop/cart", headers=self.http_headers, allow_redirects=False)
        self.assertEqual(cart_response.status_code, 303)
        self.assertEqual(cart_response.headers["Location"], "/my/distributor-profile")
