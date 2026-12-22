# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Distributor customers become "company + person" contacts (#6)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["dreyes.distributor.profile"]._dreyes_migrate_contact_model()
