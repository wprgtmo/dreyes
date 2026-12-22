# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """CRM cards follow the profiles moved to their customer company (#6)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["dreyes.distributor.profile"]._backfill_crm_pipeline()
