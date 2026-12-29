# -*- coding: utf-8 -*-
from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    dreyes_purchase_mode = fields.Selection(related="website_id.dreyes_purchase_mode", readonly=False)
