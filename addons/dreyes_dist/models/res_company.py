# -*- coding: utf-8 -*-
from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    signup_form_type = fields.Selection(
        selection=[
            ("basic", "Basico"),
            ("extended", "Extendido"),
        ],
        string="Formulario de registro",
        default="basic",
        required=True,
    )
    dreyes_default_reviewer_id = fields.Many2one(
        "res.users", string="Revisor por defecto",
        domain=lambda self: [
            ("share", "=", False),
            ("all_group_ids", "in", self.env.ref("dreyes_dist.group_distribution_reviewer").ids),
        ],
        help="Recibe la actividad 'Revisar expediente' cuando el expediente no tiene comercial "
             "ni un revisor que ya haya escrito al cliente.",
    )
