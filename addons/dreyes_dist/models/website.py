# -*- coding: utf-8 -*-
from odoo import fields, models
from odoo.http import request

PREVIEW_PRICELIST_SESSION_KEY = "dreyes_preview_pricelist"


class Website(models.Model):
    _inherit = "website"

    signup_form_type = fields.Selection(
        selection=[
            ("basic", "Basico"),
            ("extended", "Extendido"),
        ],
        string="Formulario de registro",
        default="basic",
    )

    def _dreyes_is_distribution_site(self):
        self.ensure_one()
        return (self.signup_form_type or self.company_id.signup_form_type or "basic") == "extended"

    def _dreyes_profile_for_partner(self, partner, create=False):
        self.ensure_one()
        Profile = self.env["dreyes.distributor.profile"]
        if not self._dreyes_is_distribution_site() or not partner:
            return Profile
        commercial_partner = partner.commercial_partner_id
        profile = Profile.sudo().search([
            ("partner_id", "=", commercial_partner.id),
            ("company_id", "=", self.company_id.id),
        ], limit=1)
        if not profile and create and not Profile._dreyes_is_internal_partner(commercial_partner):
            profile = Profile.sudo().create({
                "partner_id": commercial_partner.id,
                "company_id": self.company_id.id,
                "website_id": self.id,
            })
        return profile

    def _dreyes_current_profile(self, create=False):
        self.ensure_one()
        if not self.env.user._is_portal():
            return self.env["dreyes.distributor.profile"]
        return self._dreyes_profile_for_partner(self.env.user.partner_id, create=create)

    def _dreyes_can_purchase(self):
        self.ensure_one()
        if not self._dreyes_is_distribution_site():
            return True
        profile = self._dreyes_current_profile(create=False)
        return bool(profile and profile.can_purchase)

    def _dreyes_is_price_preview_user(self):
        """Internal users may see distribution prices on the website, but never buy there."""
        self.ensure_one()
        return self._dreyes_is_distribution_site() and self.env.user._is_internal()

    def _dreyes_can_view_prices(self):
        self.ensure_one()
        return self._dreyes_can_purchase() or self._dreyes_is_price_preview_user()

    def _dreyes_preview_segments(self):
        """Active segments of the website company, offered to internal users as price previews."""
        self.ensure_one()
        if not self._dreyes_is_price_preview_user():
            return self.env["dreyes.market.segment"]
        return self.env["dreyes.market.segment"].sudo().search([
            ("company_id", "=", self.company_id.id), ("active", "=", True),
        ]).filtered(lambda segment: segment.pricelist_id.active)

    def _dreyes_preview_pricelist(self):
        self.ensure_one()
        pricelist_id = request and request.session.get(PREVIEW_PRICELIST_SESSION_KEY)
        if not pricelist_id:
            return self.env["product.pricelist"]
        return self._dreyes_preview_segments().pricelist_id.filtered(lambda pricelist: pricelist.id == pricelist_id)[:1]

    def _get_and_cache_current_pricelist(self):
        self.ensure_one()
        if self._dreyes_is_distribution_site():
            preview = self._dreyes_preview_pricelist()
            if preview:
                return preview.sudo()
            profile = self._dreyes_current_profile(create=False)
            if profile and profile.can_purchase:
                return profile.segment_id.pricelist_id
        return super()._get_and_cache_current_pricelist()

    def get_pricelist_available(self, show_visible=False):
        self.ensure_one()
        if self._dreyes_is_distribution_site():
            preview = self._dreyes_preview_pricelist()
            if preview:
                return preview
            profile = self._dreyes_current_profile(create=False)
            if profile and profile.can_purchase:
                return profile.segment_id.pricelist_id
        return super().get_pricelist_available(show_visible=show_visible)
