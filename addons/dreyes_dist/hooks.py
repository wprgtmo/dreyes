# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate_existing_profiles(env):
    if not isinstance(env, api.Environment):
        env = api.Environment(env, SUPERUSER_ID, {})
    websites = env["website"].sudo().search([("signup_form_type", "=", "extended")])
    Profile = env["dreyes.distributor.profile"].sudo()
    for website in websites:
        users = env["res.users"].sudo().search([
            ("share", "=", True), ("company_id", "=", website.company_id.id),
            ("login", "not in", ["public", "portaltemplate"]),
        ])
        for partner in users.mapped("partner_id.commercial_partner_id"):
            if Profile._dreyes_is_internal_partner(partner) or Profile.search_count(
                    [("partner_id", "=", partner.id), ("company_id", "=", website.company_id.id)]):
                continue
            # The customer completes the profile, tax permit included, from the portal.
            Profile.create({
                "partner_id": partner.id, "company_id": website.company_id.id, "website_id": website.id,
                "legal_business_name": partner.name, "state": "no_profile",
            })


def post_init_hook(env):
    if not isinstance(env, api.Environment):
        env = api.Environment(env, SUPERUSER_ID, {})
    migrate_existing_profiles(env)
