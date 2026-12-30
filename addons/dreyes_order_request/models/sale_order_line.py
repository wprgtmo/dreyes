# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.tools import float_compare


class SaleOrderLine(models.Model):
    _inherit = "sale.order.line"

    dreyes_show_availability = fields.Boolean(compute="_compute_dreyes_availability")
    dreyes_short_of_stock = fields.Boolean(
        string="Sin stock suficiente", compute="_compute_dreyes_availability",
        help="La cantidad libre en el almacén de la orden no alcanza para esta línea.",
    )

    @api.depends("free_qty_today", "product_uom_qty", "display_qty_widget", "order_id.dreyes_order_request_state")
    def _compute_dreyes_availability(self):
        """Availability of a pending order request: the free quantity in the order's warehouse.

        `free_qty_today` (sale_stock) already discounts the previous lines of the same product.
        """
        for line in self:
            show = bool(
                line.order_id.dreyes_order_request_state == "pending" and line.state in ("draft", "sent")
                and line.product_id.is_storable and line.display_qty_widget
            )
            line.dreyes_show_availability = show
            line.dreyes_short_of_stock = show and float_compare(
                line.free_qty_today, line.product_uom_qty,
                precision_rounding=line.product_uom_id.rounding or 0.01) < 0
