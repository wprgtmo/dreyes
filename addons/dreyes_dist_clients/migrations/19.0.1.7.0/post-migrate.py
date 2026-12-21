# -*- coding: utf-8 -*-
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Remove distributor profiles and CRM cards created for internal users (#3)."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["dreyes.distributor.profile"]._dreyes_remove_internal_user_profiles()
