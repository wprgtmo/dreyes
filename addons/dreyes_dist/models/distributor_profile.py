# -*- coding: utf-8 -*-
import re


from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Command


PROFILE_STATES = [
    ("no_profile", "Sin perfil"),
    ("under_review", "En revisión"),
    ("pending_approval", "Pendiente de aprobación"),
    ("approved", "Aprobado"),
]


class DreyesMarketSegment(models.Model):
    _name = "dreyes.market.segment"
    _description = "Segmento de mercado de distribución"
    _order = "company_id, name"
    _check_company_auto = True

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    pricelist_id = fields.Many2one(
        "product.pricelist", required=True, check_company=True,
        domain="[('company_id', 'in', [False, company_id])]",
    )
    profile_ids = fields.One2many("dreyes.distributor.profile", "segment_id")
    approved_profile_count = fields.Integer(compute="_compute_approved_profile_count")

    _name_company_uniq = models.Constraint(
        "unique(name, company_id)", "El nombre del segmento debe ser único por compañía."
    )

    @api.depends("profile_ids.state")
    def _compute_approved_profile_count(self):
        for segment in self:
            segment.approved_profile_count = len(segment.profile_ids.filtered(lambda p: p.state == "approved"))

    @api.constrains("company_id", "pricelist_id")
    def _check_pricelist_company(self):
        for segment in self:
            if segment.pricelist_id.company_id and segment.pricelist_id.company_id != segment.company_id:
                raise ValidationError(_("La lista de precios debe pertenecer a la misma compañía del segmento."))

    def write(self, vals):
        if vals.get("active") is False and any(self.mapped("approved_profile_count")):
            raise UserError(_("No se puede archivar un segmento utilizado por clientes aprobados."))
        pricelist_changed = "pricelist_id" in vals
        result = super().write(vals)
        if pricelist_changed:
            for segment in self:
                segment.profile_ids.filtered(lambda p: p.state == "approved")._activate_pricelist()
        return result

    def unlink(self):
        if any(self.mapped("profile_ids")):
            raise UserError(_("No se puede eliminar un segmento que tiene expedientes asociados; archívelo."))
        return super().unlink()


class DreyesDistributorProfile(models.Model):
    _name = "dreyes.distributor.profile"
    _description = "Expediente de distribuidor"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "write_date desc"
    _rec_name = "legal_business_name"
    _check_company_auto = True

    partner_id = fields.Many2one("res.partner", required=True, ondelete="cascade", index=True, tracking=True)
    company_id = fields.Many2one("res.company", required=True, index=True, tracking=True)
    website_id = fields.Many2one("website", required=True, ondelete="restrict")
    state = fields.Selection(PROFILE_STATES, required=True, default="no_profile", tracking=True, index=True)
    segment_id = fields.Many2one(
        "dreyes.market.segment", tracking=True, check_company=True,
        domain="[('company_id', '=', company_id), ('active', '=', True)]",
    )
    legal_business_name = fields.Char(tracking=True)
    company_logo = fields.Image(string="Logo de la empresa", max_width=512, max_height=512, attachment=True)
    ein = fields.Char(string="EIN", groups="dreyes_dist.group_distribution_reviewer")
    tax_permit_number = fields.Char(string="Número de permiso de Texas", tracking=True)
    permit_ids = fields.One2many("dreyes.distributor.permit", "profile_id", string="Historial de permisos")
    current_permit_id = fields.Many2one("dreyes.distributor.permit", string="Permiso vigente", tracking=True, copy=False)
    correction_reason = fields.Text(string="Correcciones solicitadas", tracking=True)
    submitted_at = fields.Datetime(copy=False, tracking=True)
    submitted_by_id = fields.Many2one("res.users", copy=False)
    reviewed_at = fields.Datetime(copy=False, tracking=True)
    reviewed_by_id = fields.Many2one("res.users", copy=False)
    approved_at = fields.Datetime(copy=False, tracking=True)
    approved_by_id = fields.Many2one("res.users", copy=False)
    contact_first_name = fields.Char(
        string="Nombre", compute="_compute_contact_names", inverse="_inverse_contact_names")
    contact_last_name = fields.Char(
        string="Apellido", compute="_compute_contact_names", inverse="_inverse_contact_names")
    is_complete = fields.Boolean(compute="_compute_is_complete")
    can_purchase = fields.Boolean(compute="_compute_can_purchase")

    _partner_company_uniq = models.Constraint(
        "unique(partner_id, company_id)", "Ya existe un expediente para este cliente y compañía."
    )

    @api.depends(
        "legal_business_name", "ein", "tax_permit_number", "current_permit_id",
        "contact_first_name", "contact_last_name", "partner_id.street", "partner_id.city",
        "partner_id.state_id", "partner_id.zip", "partner_id.country_id", "partner_id.phone", "partner_id.email",
    )
    def _compute_is_complete(self):
        for profile in self:
            partner = profile.partner_id
            profile.is_complete = all([
                profile.legal_business_name, profile.ein, profile.tax_permit_number, profile.current_permit_id,
                profile.contact_first_name, profile.contact_last_name, partner.street, partner.city, partner.state_id,
                partner.zip, partner.country_id, partner.phone, profile._dreyes_contact_email(),
            ])

    @api.depends("state", "segment_id", "segment_id.active", "segment_id.pricelist_id", "segment_id.pricelist_id.active")
    def _compute_can_purchase(self):
        for profile in self:
            profile.can_purchase = bool(
                profile.state == "approved" and profile.segment_id.active and profile.segment_id.pricelist_id.active
                and (not profile.segment_id.pricelist_id.company_id or profile.segment_id.pricelist_id.company_id == profile.company_id)
            )

    @api.constrains("ein", "tax_permit_number")
    def _check_tax_numbers(self):
        for profile in self:
            if profile.ein and not re.fullmatch(r"\d{9}", profile.ein):
                raise ValidationError(_("El EIN debe contener exactamente 9 dígitos."))
            if profile.tax_permit_number and not re.fullmatch(r"\d{11}", profile.tax_permit_number):
                raise ValidationError(_("El número del permiso de Texas debe contener exactamente 11 dígitos."))

    @api.constrains("company_id", "website_id", "segment_id")
    def _check_company_links(self):
        for profile in self:
            if profile.website_id.company_id != profile.company_id:
                raise ValidationError(_("El sitio web y el expediente deben pertenecer a la misma compañía."))
            if profile.segment_id and profile.segment_id.company_id != profile.company_id:
                raise ValidationError(_("El segmento y el expediente deben pertenecer a la misma compañía."))

    def _check_reviewer(self):
        if not self.env.user.has_group("dreyes_dist.group_distribution_reviewer"):
            raise UserError(_("No tiene permisos para procesar expedientes de distribución."))

    def _required_missing_labels(self):
        self.ensure_one()
        partner = self.partner_id
        values = [
            (self.legal_business_name, _("Nombre legal de la empresa")),
            (self.contact_first_name, _("Nombre")), (self.contact_last_name, _("Apellido")),
            (self._dreyes_contact_email(), _("Correo electrónico")), (partner.street, _("Dirección")),
            (partner.city, _("Ciudad")), (partner.state_id, _("Estado")),
            (partner.zip, _("Código postal")), (partner.country_id, _("País")),
            (partner.phone, _("Teléfono")), (self.ein, _("EIN")),
            (self.tax_permit_number, _("Número de permiso de Texas")),
            (self.current_permit_id, _("Archivo del tax permit")),
        ]
        return [label for value, label in values if not value]

    REVIEW_ACTIVITY = "dreyes_dist.mail_activity_type_profile_review"

    def _reviewer_partners(self):
        """Partners of the active reviewers of the profile's company, computed at each notice."""
        group = self.env.ref("dreyes_dist.group_distribution_reviewer")
        return group.all_user_ids.filtered(
            lambda user: user.active and not user.share and self.company_id in user.company_ids
        ).partner_id

    def _dreyes_customer_partners(self):
        """The person and the company (the "Correo" edited on the client form), one per email."""
        self.ensure_one()
        partners, emails = self.env["res.partner"], set()
        for partner in self._dreyes_primary_contact() | self.partner_id:
            if partner.email_normalized and partner.email_normalized not in emails:
                emails.add(partner.email_normalized)
                partners |= partner
        return partners

    def _dreyes_post_notice(self, template_xmlid, partners, subtype_xmlid):
        """Post the template on the profile's chatter, notifying ``partners``."""
        self.ensure_one()
        template = self.env.ref(template_xmlid)
        # The template's sender (the company) is kept, but the message is authored by
        # whoever acted: Odoo would otherwise make the sender's partner the author.
        email_from = template.email_from and template._render_field("email_from", self.ids)[self.id]
        message = self.message_post_with_source(
            template, message_type="comment", subtype_xmlid=subtype_xmlid,
            partner_ids=[Command.set(partners.ids)],
            author_id=self.env.user.partner_id.id,
            email_from=email_from or self.env.user.email_formatted,
        )
        self._dreyes_after_notice(message)
        return message

    def _dreyes_after_notice(self, message):
        """Hook: called with every notice posted on the profile."""

    def notify_reviewers(self, template_xmlid):
        """Internal note for the current reviewers, plus a review activity."""
        for profile in self:
            profile.sudo()._dreyes_post_notice(template_xmlid, profile._reviewer_partners(), "mail.mt_note")
            profile.sudo()._dreyes_schedule_review()

    def notify_customer(self, template_xmlid):
        for profile in self:
            partners = profile._dreyes_customer_partners()
            if partners:
                # Own subtype: followers are not subscribed to it, only the customer is notified.
                profile._dreyes_post_notice(template_xmlid, partners, "dreyes_dist.mt_profile_customer_notice")

    # Review activity -------------------------------------------------------

    def _dreyes_review_holders(self):
        """Every record that may carry the review activity."""
        return [self]

    def _dreyes_review_target(self):
        """Record that gets a new review activity."""
        return self

    def _dreyes_reviewer_user(self, user):
        """``user`` if it is an active reviewer of the profile's company, else empty."""
        self.ensure_one()
        return user.filtered(lambda u: u.active and u.partner_id in self._reviewer_partners())[:1]

    def _dreyes_review_user(self):
        """Reviewer who last wrote to the customer, else the company's default reviewer."""
        self.ensure_one()
        message = self.env["mail.message"].sudo().search([
            ("model", "=", self._name), ("res_id", "=", self.id),
            ("message_type", "=", "comment"), ("author_id", "in", self._reviewer_partners().ids),
        ], order="id desc", limit=1)
        return (self._dreyes_reviewer_user(message.author_id.user_ids)
                or self._dreyes_reviewer_user(self.company_id.sudo().dreyes_default_reviewer_id))

    def _dreyes_schedule_review(self):
        self.ensure_one()
        activity_type = self.env.ref(self.REVIEW_ACTIVITY)
        if any(self.env["mail.activity"].sudo().search_count([
            ("res_model", "=", holder._name), ("res_id", "in", holder.ids), ("activity_type_id", "=", activity_type.id),
        ], limit=1) for holder in self._dreyes_review_holders()):
            return
        user = self._dreyes_review_user()
        if user:
            self._dreyes_review_target().activity_schedule(
                self.REVIEW_ACTIVITY, user_id=user.id,
                note=_("Expediente de %s", self.legal_business_name or self.partner_id.name),
            )

    def _dreyes_close_review(self):
        for profile in self.sudo():
            for holder in profile._dreyes_review_holders():
                holder.activity_feedback([self.REVIEW_ACTIVITY])

    def action_mark_reviewed(self):
        self._check_reviewer()
        for profile in self:
            if profile.state != "under_review":
                raise UserError(_("Sólo los expedientes en revisión pueden marcarse como revisados."))
            missing = profile._required_missing_labels()
            if missing:
                raise UserError(_("Faltan datos obligatorios: %s") % ", ".join(missing))
            if not profile.segment_id or not profile.segment_id.active:
                raise UserError(_("Debe asignar un segmento de mercado activo."))
            profile.write({
                "state": "pending_approval", "reviewed_at": fields.Datetime.now(),
                "reviewed_by_id": self.env.user.id, "correction_reason": False,
            })
            profile.notify_customer("dreyes_dist.mail_template_profile_pending_approval")

    def action_approve(self):
        self._check_reviewer()
        for profile in self:
            if profile.state != "pending_approval":
                raise UserError(_("Sólo los expedientes pendientes de aprobación pueden aprobarse."))
            if not profile.segment_id or not profile.segment_id.pricelist_id:
                raise UserError(_("El segmento debe tener una lista de precios válida."))
            profile.write({
                "state": "approved", "approved_at": fields.Datetime.now(),
                "approved_by_id": self.env.user.id, "correction_reason": False,
            })
            profile.notify_customer("dreyes_dist.mail_template_profile_approved")

    def action_request_corrections(self):
        self._check_reviewer()
        for profile in self:
            if not (profile.correction_reason or "").strip():
                raise UserError(_("Escriba las correcciones solicitadas antes de devolver el expediente."))
            profile.write({"state": "no_profile", "approved_at": False, "approved_by_id": False})
            profile.notify_customer("dreyes_dist.mail_template_profile_corrections")

    def _dreyes_draft_orders(self, partner):
        """Draft quotations and carts of the customer in the profile's company."""
        self.ensure_one()
        return self.env["sale.order"].sudo().search([
            ("partner_id", "child_of", partner.id), ("state", "=", "draft"),
            ("company_id", "=", self.company_id.id),
        ])

    @staticmethod
    def _dreyes_switch_order_pricelist(order, pricelist):
        """Move a draft order to ``pricelist``.

        Website carts are repriced at once. Backend quotations may carry negotiated
        prices or discounts, so they only get the native "Actualizar precios" warning
        and the salesperson decides.
        """
        order.pricelist_id = pricelist
        if order.website_id:
            order._recompute_cart()
        elif order.order_line:
            order.show_update_pricelist = True

    def _activate_pricelist(self):
        for profile in self.filtered("can_purchase"):
            pricelist = profile.segment_id.pricelist_id
            commercial_partner = profile.partner_id.commercial_partner_id.sudo().with_company(profile.company_id)
            previous = commercial_partner.property_product_pricelist
            # Store it on the customer even when it is also the default pricelist, so that
            # losing the approval knows exactly what to withdraw.
            commercial_partner.specific_property_product_pricelist = pricelist
            for order in profile._dreyes_draft_orders(commercial_partner):
                # A pricelist picked by hand on a backend quotation is kept.
                if order.pricelist_id != pricelist and (order.website_id or order.pricelist_id in (previous, order.pricelist_id.browse())):
                    self._dreyes_switch_order_pricelist(order, pricelist)

    def _deactivate_pricelist(self, granted):
        """Withdraw the segment pricelist an approval granted (``granted``: profile id -> pricelist).

        Only the granted pricelist is removed: a pricelist set by hand on the customer or
        on an order is kept. The customer falls back to the default pricelist, and draft
        carts and quotations priced with the granted pricelist move to it. When the
        default is the granted pricelist itself (it is everyone's pricelist), orders
        keep it.
        """
        for profile in self:
            pricelist = granted.get(profile.id)
            if not pricelist:
                continue
            partner = profile.partner_id.commercial_partner_id.sudo().with_company(profile.company_id)
            if partner.specific_property_product_pricelist == pricelist:
                partner.specific_property_product_pricelist = False
            fallback = partner.property_product_pricelist
            if not fallback or fallback == pricelist:
                continue
            for order in profile._dreyes_draft_orders(partner).filtered(lambda o: o.pricelist_id == pricelist):
                self._dreyes_switch_order_pricelist(order, fallback)

    # -- Contacts: the customer is a company, its people are child contacts ----------

    def _dreyes_primary_contact(self):
        """The person to talk to: a contact with a portal user, else the one sharing the
        company email, else the first contact. A customer that is still a standalone
        person (portal sign-up before the legal name is known) is its own contact."""
        self.ensure_one()
        customer = self.partner_id.sudo()
        if not customer.is_company:
            return customer
        contacts = customer.child_ids.filtered(lambda contact: contact.type == "contact")
        with_user = contacts.filtered("user_ids")
        same_email = contacts.filtered(
            lambda contact: contact.email_normalized and contact.email_normalized == customer.email_normalized)
        return (with_user or same_email or contacts)[:1]

    def _dreyes_contact_email(self):
        self.ensure_one()
        return self._dreyes_primary_contact().email or self.partner_id.email

    @api.depends("partner_id", "partner_id.is_company", "partner_id.first_name", "partner_id.last_name",
                 "partner_id.child_ids", "partner_id.child_ids.first_name", "partner_id.child_ids.last_name",
                 "partner_id.child_ids.user_ids", "partner_id.child_ids.email", "partner_id.child_ids.type")
    def _compute_contact_names(self):
        for profile in self:
            # Until its contact has names, the names stored on the company (older data) apply.
            contact = profile._dreyes_primary_contact() if profile.partner_id else profile.partner_id
            if not (contact.first_name or contact.last_name):
                contact = profile.partner_id
            profile.contact_first_name = contact.first_name
            profile.contact_last_name = contact.last_name

    def _inverse_contact_names(self):
        for profile in self:
            values = {"first_name": profile.contact_first_name, "last_name": profile.contact_last_name}
            name = " ".join(filter(None, [profile.contact_first_name, profile.contact_last_name]))
            if name:
                values["name"] = name
            contact = profile._dreyes_primary_contact()
            if contact:
                contact.write(values)
            elif name:
                profile._dreyes_new_contact(values)

    def _dreyes_new_contact(self, values):
        self.ensure_one()
        customer = self.partner_id.sudo()
        return self.env["res.partner"].sudo().create(dict({
            "parent_id": customer.id, "type": "contact", "email": customer.email,
            "name": customer.name, "company_id": customer.company_id.id,
        }, **values))

    def _dreyes_portal_contact(self, email=None):
        """The contact that gets portal access for ``email`` (default: the primary one).

        Reuses the contact with that email, or a primary contact that has no email yet;
        otherwise a new contact of the customer is created.
        """
        self.ensure_one()
        customer = self.partner_id.sudo()
        if not customer.is_company:
            return customer
        contacts = customer.child_ids.filtered(lambda contact: contact.type == "contact")
        primary = self._dreyes_primary_contact()
        if not email:
            if primary:
                if not primary.email_normalized and customer.email_normalized:
                    primary.email = customer.email
                return primary
            return self._dreyes_new_contact({
                "first_name": customer.first_name, "last_name": customer.last_name,
                "name": " ".join(filter(None, [customer.first_name, customer.last_name])) or customer.name,
            })
        match = contacts.filtered(lambda contact: contact.email_normalized == email)[:1]
        if match:
            return match
        if primary and not primary.email_normalized:
            primary.email = email
            return primary
        # Never a name typed by the visitor: the recorded names, else the email.
        values = {"email": email, "name": email}
        if not contacts and (customer.first_name or customer.last_name):
            values.update(first_name=customer.first_name, last_name=customer.last_name,
                          name=" ".join(filter(None, [customer.first_name, customer.last_name])))
        return self._dreyes_new_contact(values)

    def _dreyes_invite_contact(self, contact):
        """Give ``contact`` portal access, or send its pending invitation again.

        Trusted server-side helper (runs the native portal wizard as superuser): the
        callers decide who may invite whom. Returns the invited email.
        """
        self.ensure_one()
        contact = contact.sudo()
        email = contact.email_normalized
        if not email:
            raise UserError(_("Indique un email válido para %s antes de invitarlo al portal.", contact.display_name))
        users = contact.with_context(active_test=False).user_ids
        if users.filtered(lambda user: not user.share):
            raise UserError(_("%s es un usuario interno.", contact.display_name))
        taken = self.env["res.users"].sudo().with_context(active_test=False).search_count([
            ("login", "=", email), ("partner_id", "!=", contact.id)])
        if taken:
            raise UserError(_("Ya existe un usuario con el email %s. Revise el contacto antes de invitarlo.", email))
        wizard = self.env["portal.wizard"].sudo().create({"partner_ids": [Command.set(contact.ids)]})
        line = wizard.user_ids.filtered(lambda wizard_user: wizard_user.partner_id == contact)
        if line.is_portal:
            line.action_invite_again()
            body = _("Invitación al portal reenviada a %s.", email)
        else:
            line.action_grant_access()
            body = _("Acceso al portal concedido e invitación enviada a %s.", email)
        author = contact if self.env.user._is_public() else self.env.user.partner_id
        self.sudo().message_post(body=body, author_id=author.id)
        return email

    @api.model
    def _dreyes_migrate_contact_model(self):
        """Bring existing profiles to the "company + person" model (#6).

        - A customer that is still a person with a known legal name becomes the contact
          of a new company holding the profile.
        - A company without contacts gets one from the first/last name stored on it; a
          contact without names receives them. Nothing is deleted.
        """
        for profile in self.sudo().with_context(active_test=False).search([]):
            customer = profile.partner_id
            if not customer.is_company:
                legal_name = (profile.legal_business_name or "").strip()
                # The install hook copied the person's own name as legal name: that is
                # not a business name given by the customer.
                if legal_name and legal_name.casefold() != (customer.name or "").strip().casefold() \
                        and not customer.parent_id:
                    customer._dreyes_promote_to_company(legal_name)
                continue
            names = {"first_name": customer.first_name, "last_name": customer.last_name}
            if not (customer.first_name or customer.last_name):
                continue
            contact = profile._dreyes_primary_contact()
            if not contact:
                profile._dreyes_new_contact(dict(names, name=" ".join(filter(None, names.values()))))
            elif not (contact.first_name or contact.last_name):
                contact.write(names)

    def _dreyes_move_to_partner(self, partner):
        """Trusted identity change: the customer person became a contact of ``partner``.

        Bypasses the guards on ``partner_id`` (the CRM card follows in
        dreyes_dist_clients) and moves the granted pricelist with the profile.
        """
        self._dreyes_check_not_internal(partner.ids)
        approved = self.filtered(lambda profile: profile.state == "approved")
        models.BaseModel.write(self.sudo(), {"partner_id": partner.id})
        approved._activate_pricelist()

    @api.model
    def _dreyes_is_internal_partner(self, partner):
        """A partner whose commercial entity is linked to an internal user is never a distributor."""
        commercial = partner.commercial_partner_id.sudo().with_context(active_test=False)
        return any(not user.share for user in commercial.user_ids)

    def _dreyes_check_not_internal(self, partner_ids):
        partners = self.env["res.partner"].browse(partner_ids)
        if any(self._dreyes_is_internal_partner(partner) for partner in partners):
            raise UserError(_("No se puede crear un expediente de distribución para un contacto vinculado a un usuario interno."))

    @api.model_create_multi
    def create(self, vals_list):
        self._dreyes_check_not_internal([vals["partner_id"] for vals in vals_list if vals.get("partner_id")])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("partner_id"):
            self._dreyes_check_not_internal([vals["partner_id"]])
        segment_changed = "segment_id" in vals
        approval_may_change = segment_changed or "state" in vals
        previously_approved = self.filtered(lambda p: p.state == "approved") if approval_may_change else self.browse()
        granted = {profile.id: profile.segment_id.pricelist_id for profile in previously_approved}
        result = super().write(vals)
        if segment_changed:
            demoted = previously_approved.filtered(lambda p: p.state == "approved")
            if demoted:
                super(DreyesDistributorProfile, demoted).write({
                    "state": "pending_approval", "approved_at": False, "approved_by_id": False,
                })
        if approval_may_change:
            # Single place that follows the approval: grant the segment pricelist on
            # entering "approved", withdraw it on leaving, whatever the action.
            previously_approved.filtered(lambda p: p.state != "approved")._deactivate_pricelist(granted)
            (self - previously_approved).filtered(lambda p: p.state == "approved")._activate_pricelist()
        if vals.get("state") in ("approved", "no_profile"):
            self._dreyes_close_review()
        return result


class DreyesDistributorPermit(models.Model):
    _name = "dreyes.distributor.permit"
    _description = "Versión de tax permit"
    _order = "uploaded_at desc, id desc"

    profile_id = fields.Many2one("dreyes.distributor.profile", required=True, ondelete="cascade", index=True)
    attachment_id = fields.Many2one("ir.attachment", required=True, ondelete="restrict")
    filename = fields.Char(required=True)
    mimetype = fields.Char()
    uploaded_at = fields.Datetime(required=True, default=fields.Datetime.now)
    uploaded_by_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user)
