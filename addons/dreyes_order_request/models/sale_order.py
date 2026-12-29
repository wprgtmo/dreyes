# -*- coding: utf-8 -*-
import logging

from odoo import Command, _, fields, models

from odoo.addons.dreyes_order_request import const

_logger = logging.getLogger(__name__)


class SaleOrder(models.Model):
    _inherit = "sale.order"

    dreyes_order_request_state = fields.Selection(
        [
            ("pending", "Pendiente de verificación"),
            ("confirmed", "Confirmada"),
            ("rejected", "Rechazada"),
        ],
        string="Solicitud de pedido", readonly=True, copy=False, index=True, tracking=True,
        help="Pedido enviado desde la tienda con la forma de pago \"Solicitud de pedido\": "
             "ventas verifica la disponibilidad antes de confirmarlo.",
    )

    def _dreyes_allows_provider(self, provider):
        """Whether ``provider`` may be used to pay these orders (an empty recordset: no order).

        The purchase mode of a website only governs its new orders: a quotation of the shop.
        An order request is only a way to send such an order; anything else (a confirmed order,
        an invoice, a quotation made in the backend, a payment link) is paid online as usual.
        """
        is_request = provider.custom_mode == const.CUSTOM_MODE
        checkout = len(self) == 1 and self.state in ("draft", "sent") and self.website_id
        if not checkout:
            return not is_request
        return self.website_id._dreyes_allows_provider(provider)

    # New request notices ------------------------------------------------------

    VERIFY_ACTIVITY = "dreyes_order_request.mail_activity_type_verify_availability"

    def _dreyes_request_team(self):
        self.ensure_one()
        return self.team_id or self.website_id.salesteam_id

    def _dreyes_request_team_partners(self):
        """Salesperson and members of the team, the internal users told of a new request."""
        self.ensure_one()
        team = self._dreyes_request_team()
        users = (self.user_id | team.user_id | team.member_ids | self._dreyes_request_verifier())
        return users.filtered(lambda u: u.active and not u.share).partner_id

    def _dreyes_request_verifier(self):
        """The order's salesperson, else the team leader, else the website's salesperson."""
        self.ensure_one()
        for user in (self.user_id, self._dreyes_request_team().user_id, self.website_id.salesperson_id):
            if user and user.active and not user.share:
                return user
        return self.env["res.users"]

    def _dreyes_post_request_notice(self, template_xmlid, partners, subtype_xmlid):
        self.ensure_one()
        template = self.env.ref(template_xmlid)
        # Sent on behalf of the company: whoever runs the post-processing is the public user,
        # the customer or a cron.
        email_from = template.email_from and template._render_field("email_from", self.ids)[self.id]
        return self.message_post_with_source(
            template, message_type="comment", subtype_xmlid=subtype_xmlid,
            partner_ids=[Command.set(partners.ids)],
            author_id=self.company_id.partner_id.id,
            email_from=email_from or self.company_id.email_formatted,
        )

    def _dreyes_notify_new_request(self):
        """Acknowledge the request to the customer, tell the sales team and ask to verify it.

        A failing notice (e.g. a broken template) is logged: it never blocks recording the request.
        """
        for order in self:
            try:
                with self.env.cr.savepoint():
                    if order.partner_id.email:
                        # Own subtype: the followers are not subscribed to it, only the customer gets it.
                        order._dreyes_post_request_notice(
                            "dreyes_order_request.mail_template_order_request_received",
                            order.partner_id, "dreyes_order_request.mt_order_request_customer_notice",
                        )
                    order._dreyes_post_request_notice(
                        "dreyes_order_request.mail_template_order_request_team",
                        order._dreyes_request_team_partners(), "mail.mt_note",
                    )
                    order._dreyes_schedule_verification()
            except Exception:
                _logger.exception("Could not send the notices of the order request %s", order.name)

    def _dreyes_schedule_verification(self):
        """A "Verificar disponibilidad" activity for the verifier, once per order."""
        activity_type = self.env.ref(self.VERIFY_ACTIVITY)
        for order in self:
            if order.activity_ids.filtered(lambda a: a.activity_type_id == activity_type):
                continue
            verifier = order._dreyes_request_verifier()
            if not verifier:
                _logger.warning("Order request %s: no salesperson, team leader or website salesperson "
                                "to verify it", order.name)
                continue
            # No "assigned to you" email: it would come from whoever runs the post-processing
            # (the public user, the customer or a cron), and the team note already tells them.
            order.with_context(mail_activity_quick_update=True).activity_schedule(
                self.VERIFY_ACTIVITY, user_id=verifier.id,
                note=_("Verificar la disponibilidad de la solicitud de pedido %s", order.name),
            )

    def _dreyes_pending_requests(self):
        return self.filtered(lambda so: so.dreyes_order_request_state == "pending")

    def action_confirm(self):
        res = super().action_confirm()
        confirmed = self.filtered(
            lambda so: so.dreyes_order_request_state in ("pending", "rejected") and so.state == "sale"
        )
        confirmed.write({"dreyes_order_request_state": "confirmed"})
        confirmed.activity_feedback([self.VERIFY_ACTIVITY])
        return res

    def _action_cancel(self):
        requests = self._dreyes_pending_requests()
        res = super()._action_cancel()
        rejected = requests.filtered(lambda so: so.state == "cancel")
        rejected.write({"dreyes_order_request_state": "rejected"})
        rejected.activity_unlink([self.VERIFY_ACTIVITY])
        rejected.transaction_ids.filtered(
            lambda tx: tx.state == "pending" and tx.provider_id.custom_mode == const.CUSTOM_MODE
        )._set_canceled()
        return res

    def action_draft(self):
        rejected = self.filtered(lambda so: so.dreyes_order_request_state == "rejected" and so.state == "cancel")
        res = super().action_draft()
        # Back to a quotation: the request has to be verified again.
        reopened = rejected.filtered(lambda so: so.state == "draft")
        reopened.write({"dreyes_order_request_state": "pending"})
        reopened.sudo()._dreyes_schedule_verification()
        return res

    def _send_payment_succeeded_for_order_mail(self):
        """Override of `sale`: an order request was not paid, so no "payment pending" email."""
        others = self - self._dreyes_pending_requests()
        return super(SaleOrder, others)._send_payment_succeeded_for_order_mail()

    def _has_to_be_signed(self):
        """Override of `sale`: a pending request cannot be accepted from the portal."""
        return super()._has_to_be_signed() and self.dreyes_order_request_state != "pending"

    def _has_to_be_paid(self):
        """Override of `sale`: a pending request cannot be paid from the portal."""
        return super()._has_to_be_paid() and self.dreyes_order_request_state != "pending"
