# -*- coding: utf-8 -*-
from . import controllers
from . import models
from . import wizard

from odoo.addons.payment import reset_payment_provider, setup_provider


def post_init_hook(env):
    setup_provider(env, "custom", custom_mode="order_request")


def uninstall_hook(env):
    reset_payment_provider(env, "custom", custom_mode="order_request")
