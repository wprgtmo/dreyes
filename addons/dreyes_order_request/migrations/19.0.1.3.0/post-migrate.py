# -*- coding: utf-8 -*-
"""Snapshot the order requests that were already pending.

What the customer asked for is now kept when the request arrives, to tell them what changed on
confirmation. The pending requests from before have none: their current lines are taken instead.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    orders = env["sale.order"].search([
        ("dreyes_order_request_state", "=", "pending"), ("state", "in", ("draft", "sent")),
    ]).filtered(lambda order: not order.dreyes_requested_lines)
    orders._dreyes_snapshot_request()
    _logger.info("Snapshot of %s pending order requests", len(orders))
