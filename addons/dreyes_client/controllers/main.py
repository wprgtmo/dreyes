# -*- coding: utf-8 -*-
from odoo import fields
from odoo.addons.portal.controllers.portal import CustomerPortal
from odoo.http import request


class DreyesClientPortal(CustomerPortal):
    def _format_currency(self, currency, amount):
        amount_text = f"{amount:,.2f}"
        if currency.position == "after":
            return f"{amount_text} {currency.symbol}"
        return f"{currency.symbol}{amount_text}"

    def _dreyes_total_sales(self, orders, base_domain, company):
        """Confirmed orders of the customer, in the company currency."""
        total = 0.0
        groups = orders._read_group(base_domain + [("state", "=", "sale")], ["currency_id"], ["amount_total:sum"])
        for currency, amount in groups:
            total += currency._convert(amount, company.currency_id, company, fields.Date.context_today(orders))
        return total

    def _dreyes_total_due(self, invoices, invoice_domain):
        """Open balance of posted invoices minus credit notes, in the company currency."""
        [(amount,)] = invoices._read_group(invoice_domain, aggregates=["amount_residual_signed:sum"])
        return amount or 0.0

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        # /my/counters serializes every returned key as a DOM counter.
        # Dashboard records and labels belong only to the initial HTML render,
        # which calls this method with an empty counter list.
        if counters:
            return values

        partner = request.env.user.sudo().partner_id.commercial_partner_id
        profile_getter = getattr(request.website, "_dreyes_current_profile", None)
        profile = profile_getter(create=False) if profile_getter else False
        company_logo = profile.company_logo if profile else False
        company = request.website.company_id
        company_currency = company.currency_id
        sale_order_model = request.env["sale.order"].sudo()
        invoice_model = request.env["account.move"].sudo()

        # Only the website's company, and only what the customer was actually sent.
        base_domain = [("partner_id", "child_of", partner.id), ("company_id", "=", company.id)]
        order_domain = base_domain + [("state", "in", ["sent", "sale"])]
        invoice_domain = base_domain + [
            ("move_type", "in", ["out_invoice", "out_refund"]), ("state", "=", "posted"),
        ]

        recent_orders = sale_order_model.search(order_domain, limit=3, order="date_order desc, id desc")
        recent_invoices = invoice_model.search(invoice_domain, limit=3, order="invoice_date desc, id desc")

        values.update({
            "dreyes_client_partner": partner,
            "dreyes_client_logo": company_logo,
            "dreyes_client_recent_orders": recent_orders,
            "dreyes_client_recent_invoices": recent_invoices,
            "dreyes_client_total_sales_text": self._format_currency(
                company_currency, self._dreyes_total_sales(sale_order_model, base_domain, company)),
            "dreyes_client_total_due_text": self._format_currency(
                company_currency, self._dreyes_total_due(invoice_model, invoice_domain)),
        })
        return values
