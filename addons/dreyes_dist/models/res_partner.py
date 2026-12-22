# -*- coding: utf-8 -*-
from odoo import fields, models

# Business data kept on the customer company; the person keeps name and email.
COMPANY_FIELDS = ("street", "street2", "city", "zip", "state_id", "country_id", "phone")


class ResPartner(models.Model):
    _inherit = "res.partner"

    first_name = fields.Char(string="First name")
    last_name = fields.Char(string="Last name")
    join_community = fields.Boolean(string="Join the community")
    tax_permit_attachment_id = fields.Many2one(
        comodel_name="ir.attachment",
        string="Texas Sales and Use Tax Permit",
        copy=False,
    )

    def _dreyes_portal_users(self, archived=False):
        """Portal users of the customer (the commercial partner or its contacts).

        Active users by default; with ``archived``, those whose access was revoked.
        """
        self.ensure_one()
        customer = self.commercial_partner_id.sudo().with_context(active_test=False)
        partners = customer | customer.child_ids.filtered(lambda p: p.type in ("contact", "other"))
        return partners.user_ids.filtered(lambda user: user.active != archived and user._is_portal())

    def _dreyes_promote_to_company(self, name):
        """Make this standalone person a contact of a new customer company.

        The distributor model is "company + person": the company (legal name, address,
        phone) is the commercial partner holding the distributor profile and pricelist;
        the person keeps first/last name, email and the portal user. Profiles held by
        the person move to the company. Returns the company.
        """
        self.ensure_one()
        person = self.sudo()
        if person.is_company or person.parent_id:
            return person.commercial_partner_id
        values = {field: person[field].id if person._fields[field].type == "many2one" else person[field]
                  for field in COMPANY_FIELDS}
        values.update({
            "name": name, "is_company": True, "email": person.email,
            "company_id": person.company_id.id, "customer_rank": max(person.customer_rank, 1),
        })
        # Commercial data (VAT, fiscal position, payment terms, pricelist...) belongs to
        # the commercial entity: move it first, or re-parenting would erase it from the
        # person with the new company's empty values.
        values.update(person._get_commercial_values())
        company = self.env["res.partner"].sudo().create(values)
        dependent = person._company_dependent_commercial_fields()
        for res_company in self.env["res.company"].sudo().search([]) if dependent else ():
            person_in_company = person.with_company(res_company)
            set_fields = [fname for fname in dependent if person_in_company[fname]]
            if set_fields:
                company.with_company(res_company).write(person_in_company._convert_fields_to_values(set_fields))
        person.write({"parent_id": company.id, "type": "contact"})
        profiles = self.env["dreyes.distributor.profile"].sudo().with_context(active_test=False).search([
            ("partner_id", "=", person.id),
        ])
        profiles._dreyes_move_to_partner(company)
        return company
