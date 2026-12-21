"""Company-aware distribution management on the native CRM customer form."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.fields import Command, Domain
from odoo.tools import email_normalize

REVIEWER = 'dreyes_dist.group_distribution_reviewer'
# Advisory-lock namespace for backend registrations of a distributor email.
LOCK_NAMESPACE = 48170
EDITABLE = {
    'distribution_legal_business_name', 'distribution_segment_id', 'distribution_ein',
    'distribution_tax_permit_number', 'distribution_correction_reason',
    'distribution_historical_approval_reason',
}


def _profile_field(field_type, path, **kwargs):
    # Invalidation must follow stored relations, not the computed company pointer.
    return field_type(
        related='distribution_profile_id.' + path,
        depends=['distribution_profile_id', 'commercial_partner_id.distribution_profile_ids.' + path],
        depends_context=['company', 'uid'], compute_sudo=False, groups=REVIEWER, **kwargs)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    distribution_profile_ids = fields.One2many('dreyes.distributor.profile', 'partner_id', groups=REVIEWER)
    distribution_profile_id = fields.Many2one(
        'dreyes.distributor.profile', compute='_compute_distribution_profile', compute_sudo=False, groups=REVIEWER, search='_search_distribution_profile')
    distribution_has_profile = fields.Boolean(
        compute='_compute_distribution_profile', search='_search_distribution_has_profile', groups=REVIEWER)
    distribution_available = fields.Boolean(compute='_compute_distribution_profile', groups=REVIEWER)
    distribution_company_id = _profile_field(fields.Many2one, 'company_id')
    distribution_website_id = _profile_field(fields.Many2one, 'website_id')
    distribution_state = _profile_field(fields.Selection, 'state', search='_search_distribution_state')
    distribution_segment_id = _profile_field(fields.Many2one, 'segment_id', readonly=False, search='_search_distribution_segment')
    distribution_pricelist_id = _profile_field(fields.Many2one, 'segment_id.pricelist_id')
    distribution_legal_business_name = _profile_field(fields.Char, 'legal_business_name', readonly=False)
    distribution_ein = _profile_field(fields.Char, 'ein', readonly=False)
    distribution_tax_permit_number = _profile_field(fields.Char, 'tax_permit_number', readonly=False)
    distribution_correction_reason = _profile_field(fields.Text, 'correction_reason', readonly=False)
    distribution_can_purchase = _profile_field(fields.Boolean, 'can_purchase')
    distribution_is_complete = _profile_field(fields.Boolean, 'is_complete')
    distribution_tax_permit_file = _profile_field(fields.Binary, 'tax_permit_file')
    distribution_tax_permit_filename = _profile_field(fields.Char, 'tax_permit_filename')
    distribution_permit_ids = _profile_field(fields.One2many, 'permit_ids')
    distribution_historical_import_source = _profile_field(fields.Char, 'historical_import_source')
    distribution_historical_import_data = _profile_field(fields.Text, 'historical_import_data')
    distribution_historical_approval_reason = _profile_field(fields.Text, 'historical_approval_reason', readonly=False)
    distribution_historical_approved_at = _profile_field(fields.Datetime, 'historical_approved_at')
    distribution_historical_approved_by_id = _profile_field(fields.Many2one, 'historical_approved_by_id')
    distribution_submitted_at = _profile_field(fields.Datetime, 'submitted_at')
    distribution_submitted_by_id = _profile_field(fields.Many2one, 'submitted_by_id')
    distribution_reviewed_at = _profile_field(fields.Datetime, 'reviewed_at')
    distribution_reviewed_by_id = _profile_field(fields.Many2one, 'reviewed_by_id')
    distribution_approved_at = _profile_field(fields.Datetime, 'approved_at')
    distribution_approved_by_id = _profile_field(fields.Many2one, 'approved_by_id')
    distribution_portal_state = fields.Selection(
        [('none', 'Sin acceso'), ('invited', 'Invitado'), ('active', 'Activo'), ('revoked', 'Revocado')],
        string='Acceso al portal',
        compute='_compute_distribution_portal_state', compute_sudo=True, groups=REVIEWER)

    def _check_distribution_reviewer(self):
        if not self.env.user.has_group(REVIEWER):
            raise AccessError(_('Sólo los revisores pueden gestionar la distribución.'))

    def _distribution_portal_users(self, archived=False):
        """Portal users of the customer (the commercial partner or its contacts).

        Active users by default; with ``archived``, those whose access was revoked.
        """
        self.ensure_one()
        customer = self.commercial_partner_id.sudo().with_context(active_test=False)
        partners = customer | customer.child_ids.filtered(lambda p: p.type in ('contact', 'other'))
        return partners.user_ids.filtered(lambda user: user.active != archived and user._is_portal())

    @api.depends('commercial_partner_id', 'commercial_partner_id.child_ids', 'commercial_partner_id.user_ids',
                 'commercial_partner_id.user_ids.active')
    def _compute_distribution_portal_state(self):
        for partner in self:
            if not partner.id:
                partner.distribution_portal_state = 'none'
                continue
            users = partner._distribution_portal_users()
            partner.distribution_portal_state = (
                'active' if users.filtered('login_date') else 'invited' if users
                else 'revoked' if partner._distribution_portal_users(archived=True) else 'none')

    @api.model
    def _distribution_existing_customer(self, email):
        """The customer of the active company that already uses this email, if any.

        Only a standalone contact (the customer itself) is reused. Raises when the
        customer already has a profile, when several customers share the email, or
        when the email belongs to a contact inside another company: the reviewer must
        pick the customer explicitly. Contacts of internal users are ignored.

        Holds a transaction lock on the email until commit, so two reviewers cannot
        register the same customer at the same time.
        """
        self._check_distribution_reviewer()
        normalized = email_normalize(email or '')
        if not normalized:
            return self.browse()
        self._distribution_lock_email(normalized)
        Profile = self.env['dreyes.distributor.profile']
        matches = self.search([
            ('email_normalized', '=', normalized), ('company_id', 'in', [False, self.env.company.id]),
        ]).filtered(lambda partner: not Profile._dreyes_is_internal_partner(partner))
        customers = matches.commercial_partner_id
        if len(customers) > 1:
            raise UserError(_(
                'Varios contactos usan el email %(email)s: %(names)s. Seleccione el cliente correcto en lugar de crear uno nuevo.',
                email=normalized, names=', '.join(customers.mapped('display_name'))))
        if customers.distribution_profile_id:
            raise UserError(_(
                '%(name)s ya tiene un expediente de distribución con el email %(email)s. Abra su tarjeta en el pipeline.',
                name=customers.display_name, email=normalized))
        if customers and customers not in matches:
            contact = matches[:1]
            raise UserError(_(
                'El email %(email)s es de %(contact)s, contacto de %(company)s. Seleccione el cliente correcto o use otro email.',
                email=normalized, contact=contact.name, company=customers.display_name))
        return customers

    @api.model
    def _distribution_lock_email(self, normalized):
        """Serialize backend registrations of one email in the active company.

        The lock waits for a concurrent registration to finish. Our snapshot cannot
        see a partner that transaction committed meanwhile, so compare with a fresh
        cursor and ask the reviewer to retry when the data changed under us.
        """
        key = '%s:%s' % (self.env.company.id, normalized)
        self.env.cr.execute('SELECT pg_advisory_xact_lock(%s, hashtext(%s))', [LOCK_NAMESPACE, key])
        self.env['res.partner'].flush_model(['email_normalized', 'active'])
        query = 'SELECT id FROM res_partner WHERE email_normalized = %s AND active'
        self.env.cr.execute(query, [normalized])
        seen = {row[0] for row in self.env.cr.fetchall()}
        with self.env.registry.cursor() as cr:
            cr.execute(query, [normalized])
            committed = {row[0] for row in cr.fetchall()}
        if committed - seen:
            raise UserError(_('Otro usuario acaba de registrar el email %s. Vuelva a intentarlo.', normalized))

    @api.model
    def _distribution_websites(self):
        self._check_distribution_reviewer()
        return self.env['website'].search([('company_id', '=', self.env.company.id)]).filtered(
            lambda site: site._dreyes_is_distribution_site())

    @api.depends('commercial_partner_id', 'commercial_partner_id.company_id',
                 'commercial_partner_id.distribution_profile_ids',
                 'commercial_partner_id.distribution_profile_ids.company_id')
    @api.depends_context('company', 'uid')
    def _compute_distribution_profile(self):
        self._check_distribution_reviewer()
        profiles = self.env['dreyes.distributor.profile'].search([
            ('company_id', '=', self.env.company.id),
            ('partner_id', 'in', self.commercial_partner_id.ids),
        ])
        by_partner = {p.partner_id.id: p for p in profiles}
        available = bool(self._distribution_websites())
        for partner in self:
            profile = by_partner.get(partner.commercial_partner_id.id)
            partner.distribution_profile_id = profile
            partner.distribution_has_profile = bool(profile)
            partner.distribution_available = available and (
                not partner.commercial_partner_id.company_id
                or partner.commercial_partner_id.company_id == self.env.company)

    @api.model
    def _distribution_search_partners(self, profile_domain, *, exclude=False):
        self._check_distribution_reviewer()
        profiles = self.env['dreyes.distributor.profile'].search(
            Domain('company_id', '=', self.env.company.id) & Domain(profile_domain))
        return Domain('commercial_partner_id', 'not in' if exclude else 'in', profiles.partner_id.ids)

    @api.model
    def _search_distribution_profile(self, operator, value):
        if operator in ('any', 'any!', 'not any', 'not any!'):
            matched = self._distribution_search_partners(value)
            return ~matched if operator.startswith('not ') else matched
        return self._search_distribution_value('id', operator, value)

    @api.model
    def _search_distribution_has_profile(self, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(_('Operador de búsqueda no admitido para expedientes.'))
        values = set(value) if operator in ('in', 'not in') else {value}
        self._check_distribution_reviewer()
        negate = operator in ('!=', 'not in')
        if not values:
            return Domain.TRUE if negate else Domain.FALSE
        if values == {False, True}:
            return Domain.FALSE if negate else Domain.TRUE
        positive = bool(next(iter(values))) != negate
        return self._distribution_search_partners([], exclude=not positive)

    @api.model
    def _search_distribution_value(self, field, operator, value):
        if operator not in ('=', '!=', 'in', 'not in'):
            raise UserError(_('Operador de búsqueda no admitido para distribución.'))
        domain = self._distribution_search_partners([(field, operator, value)])
        missing_matches = (
            (operator == '=' and value is False)
            or (operator == '!=' and value is not False)
            or (operator == 'in' and False in value)
            or (operator == 'not in' and False not in value)
        )
        if missing_matches:
            domain |= self._distribution_search_partners([], exclude=True)
        return domain

    @api.model
    def _search_distribution_state(self, operator, value):
        return self._search_distribution_value('state', operator, value)

    @api.model
    def _search_distribution_segment(self, operator, value):
        return self._search_distribution_value('segment_id', operator, value)

    @api.model_create_multi
    def create(self, vals_list):
        if any(any(key.startswith('distribution_') for key in vals) for vals in vals_list):
            self._check_distribution_reviewer()
            raise UserError(_('Guarde primero el contacto y cree su expediente de distribución.'))
        return super().create(vals_list)

    def write(self, values):
        projected = {key for key in values if key.startswith('distribution_')}
        if projected:
            self._check_distribution_reviewer()
            if projected - EDITABLE:
                raise AccessError(_('El estado y la auditoría sólo se modifican mediante las acciones del expediente.'))
            for partner in self:
                partner._distribution_current_profile().check_access('write')
        return super().write(values)

    def _distribution_current_profile(self):
        self.ensure_one()
        self._check_distribution_reviewer()
        self.check_access('read')
        profile = self.distribution_profile_id
        if not profile:
            raise UserError(_('El cliente no tiene expediente en la compañía activa.'))
        profile.check_access('write')
        return profile

    def _distribution_reload(self):
        return {'type': 'ir.actions.client', 'tag': 'reload'}

    def _distribution_run_action(self, method):
        getattr(self._distribution_current_profile(), method)()
        return self._distribution_reload()

    def action_distribution_send_to_review(self):
        return self._distribution_run_action('action_send_to_review')

    def action_distribution_mark_reviewed(self):
        return self._distribution_run_action('action_mark_reviewed')

    def action_distribution_approve(self):
        return self._distribution_run_action('action_approve')

    def action_distribution_request_corrections(self):
        return self._distribution_run_action('action_request_corrections')

    def action_distribution_reset(self):
        return self._distribution_run_action('action_reset_profile')

    def action_distribution_approve_historical(self):
        return self._distribution_run_action('action_approve_historical_import')

    def action_distribution_upload_permit(self):
        return self._distribution_current_profile().action_upload_tax_permit()

    def action_distribution_open_profile(self):
        profile = self._distribution_current_profile()
        return {
            'type': 'ir.actions.act_window', 'name': _('Expediente de distribución'),
            'res_model': profile._name, 'res_id': profile.id, 'view_mode': 'form',
            'views': [(self.env.ref('dreyes_dist.view_dreyes_distributor_profile_form').id, 'form')],
            'target': 'new',
        }

    def action_distribution_portal_invite(self):
        """Give the customer portal access, or send the pending invitation again.

        Reviewers need not manage contacts or users: the native portal wizard runs as
        superuser, limited to customers with a profile in the active company.
        """
        self.ensure_one()
        profile = self._distribution_current_profile()
        customer = profile.partner_id
        users = customer._distribution_portal_users()
        if not users and customer._distribution_portal_users(archived=True):
            raise UserError(_(
                'El acceso al portal de %s fue revocado. Sólo un administrador puede restablecerlo.', customer.display_name))
        if users.filtered('login_date'):
            raise UserError(_('%s ya accede al portal.', customer.display_name))
        target = users[:1].partner_id or customer
        email = target.email_normalized
        if not email:
            raise UserError(_('Indique un email válido para %s antes de invitarlo al portal.', target.display_name))
        if not users and self.env['res.users'].sudo().with_context(active_test=False).search_count([('login', '=', email), ('partner_id', '!=', target.id)]):
            raise UserError(_('Ya existe un usuario con el email %s. Revise el contacto antes de invitarlo.', email))
        wizard = self.env['portal.wizard'].sudo().create({'partner_ids': [Command.set(target.ids)]})
        wizard_user = wizard.user_ids.filtered(lambda line: line.partner_id == target)
        if users:
            wizard_user.action_invite_again()
            body = _('Invitación al portal reenviada a %s.', email)
        else:
            wizard_user.action_grant_access()
            body = _('Acceso al portal concedido e invitación enviada a %s.', email)
        profile.sudo().message_post(body=body, author_id=self.env.user.partner_id.id)
        self.invalidate_recordset(['distribution_portal_state'])
        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {'type': 'success', 'message': _('Invitación enviada a %s.', email),
                       'next': self._distribution_reload()},
        }

    def _create_distribution_profile(self, website):
        self.ensure_one()
        self._check_distribution_reviewer()
        partner = self.commercial_partner_id
        partner.check_access('write')
        if partner.company_id and partner.company_id != self.env.company:
            raise UserError(_('Seleccione la compañía del cliente antes de crear el expediente.'))
        if website not in self._distribution_websites():
            raise UserError(_('Seleccione un sitio de distribución de la compañía activa.'))
        # Serialize simultaneous requests and preserve the existing partner/company constraint.
        self.env.cr.execute('SELECT id FROM res_partner WHERE id = %s FOR UPDATE', [partner.id])
        Profile = self.env['dreyes.distributor.profile']
        profile = Profile.search([('partner_id', '=', partner.id), ('company_id', '=', self.env.company.id)], limit=1)
        if not profile:
            profile = Profile.with_context(tracking_disable=True, mail_create_nosubscribe=True).create({
                'partner_id': partner.id, 'company_id': self.env.company.id,
                'website_id': website.id, 'legal_business_name': partner.name,
            })
        self.invalidate_recordset(['distribution_profile_id', 'distribution_has_profile'])
        return profile

    def action_create_distribution_profile(self):
        self.ensure_one()
        self._check_distribution_reviewer()
        self.check_access('write')
        if self.distribution_profile_id:
            return self._distribution_reload()
        websites = self._distribution_websites()
        if not websites:
            raise UserError(_('La compañía activa no tiene sitios de distribución.'))
        if len(websites) == 1:
            self._create_distribution_profile(websites)
            return self._distribution_reload()
        return {
            'type': 'ir.actions.act_window', 'name': _('Crear expediente de distribución'),
            'res_model': 'dreyes.distributor.profile.create', 'view_mode': 'form', 'target': 'new',
            'context': dict(self.env.context, default_partner_id=self.id, default_company_id=self.env.company.id),
        }


class DistributionProfileCreate(models.TransientModel):
    _name = 'dreyes.distributor.profile.create'
    _description = 'Crear expediente de distribución desde CRM'

    partner_id = fields.Many2one('res.partner', required=True, readonly=True)
    company_id = fields.Many2one('res.company', required=True, readonly=True, default=lambda self: self.env.company)
    available_website_ids = fields.Many2many('website', compute='_compute_websites')
    website_id = fields.Many2one('website', required=True, domain="[('id', 'in', available_website_ids)]")

    @api.depends('company_id')
    @api.depends_context('company', 'uid')
    def _compute_websites(self):
        sites = self.env['res.partner']._distribution_websites()
        for wizard in self:
            wizard.available_website_ids = sites if wizard.company_id == self.env.company else self.env['website']

    def action_create_profile(self):
        self.ensure_one()
        self.env['res.partner']._check_distribution_reviewer()
        self.check_access('write')
        if self.company_id != self.env.company:
            raise UserError(_('La compañía debe coincidir con la compañía activa.'))
        self.partner_id._create_distribution_profile(self.website_id)
        return self.partner_id._distribution_reload()
