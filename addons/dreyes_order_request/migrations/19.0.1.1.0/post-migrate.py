# -*- coding: utf-8 -*-
"""Keep offering order requests where they were already offered.

The purchase mode of the websites is new in this version and starts as "Pago en línea", which
would hide the "Solicitud de pedido" provider. The websites where it was published become
"Ambas": the provider's website, or every website of its company when it is not tied to one.
"""
import logging

from odoo import SUPERUSER_ID, api

from odoo.addons.dreyes_order_request import const

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    providers = env["payment.provider"].search([
        ("custom_mode", "=", const.CUSTOM_MODE), ("state", "!=", "disabled"), ("is_published", "=", True),
    ])
    for provider in providers:
        websites = provider.website_id or env["website"].search([("company_id", "=", provider.company_id.id)])
        websites = websites.filtered(lambda w: w.dreyes_purchase_mode == "online")
        if websites:
            websites.write({"dreyes_purchase_mode": "both"})
            _logger.info("Purchase mode set to 'both' on websites %s (provider %s)", websites.ids, provider.id)
