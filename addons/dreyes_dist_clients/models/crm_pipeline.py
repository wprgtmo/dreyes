"""The native CRM pipeline is the distribution onboarding workflow."""
import logging

from markupsafe import Markup

from odoo import _, api, fields, models, SUPERUSER_ID
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize

from .res_partner import REVIEWER
from odoo.addons.dreyes_dist.models.distributor_profile import PROFILE_STATES

_logger = logging.getLogger(__name__)


def _dist_field(kind, path, **kwargs):
    return kind(related='dreyes_profile_id.' + path, compute_sudo=kwargs.pop('compute_sudo', False), groups=REVIEWER, **kwargs)


class CrmStage(models.Model):
    _inherit = 'crm.stage'

    dreyes_company_id = fields.Many2one('res.company', readonly=True, copy=False)
    dreyes_state = fields.Selection(PROFILE_STATES, readonly=True, copy=False)
    _dreyes_stage_unique = models.Constraint(
        'UNIQUE(dreyes_company_id, dreyes_state)', 'La etapa de distribución debe ser única por compañía y estado.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(v.get('dreyes_company_id') or v.get('dreyes_state') for v in vals_list):
            raise AccessError(_('Las etapas de distribución se configuran administrativamente.'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and (
                {'dreyes_company_id', 'dreyes_state'}.intersection(vals)
                or (self.filtered('dreyes_company_id') and {'is_won', 'team_ids'}.intersection(vals))):
            raise AccessError(_('No modifique el significado ni los equipos de las etapas de distribución.'))
        return super().write(vals)


class CrmTeam(models.Model):
    _inherit = 'crm.team'

    dreyes_distribution = fields.Boolean(readonly=True, copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(v.get('dreyes_distribution') for v in vals_list):
            raise AccessError(_('El equipo de distribución se configura administrativamente.'))
        return super().create(vals_list)

    def write(self, vals):
        if 'dreyes_distribution' in vals and not self.env.su:
            raise AccessError(_('El equipo de distribución se configura administrativamente.'))
        return super().write(vals)

    @api.model
    def _dreyes_sites(self, company):
        return self.env['website'].sudo().search([('company_id', '=', company.id)]).filtered(
            lambda site: site._dreyes_is_distribution_site())

    @api.model
    def _dreyes_setup(self, company):
        """Private provisioning. Never grants a user general sales permissions."""
        if not self._dreyes_sites(company):
            raise UserError(_('La compañía no tiene un sitio de distribución.'))
        self.env.cr.execute('SELECT id FROM res_company WHERE id = %s FOR UPDATE', [company.id])
        team = self.sudo().search([('company_id', '=', company.id), ('dreyes_distribution', '=', True)])
        if not team:
            team = self.sudo().with_context(tracking_disable=True).create({
                'name': 'Distribuidores', 'company_id': company.id, 'dreyes_distribution': True,
                'use_opportunities': True, 'user_id': False})
        team.ensure_one()
        Stage = self.env['crm.stage'].sudo()
        for sequence, (key, label) in enumerate(PROFILE_STATES, 1):
            stage = Stage.search([('dreyes_company_id', '=', company.id), ('dreyes_state', '=', key)])
            if not stage:
                Stage.create({'name': label, 'sequence': sequence * 10, 'dreyes_company_id': company.id,
                              'dreyes_state': key, 'team_ids': [(6, 0, team.ids)], 'fold': False, 'is_won': False})
        return team, Stage.search([('dreyes_company_id', '=', company.id)], order='sequence, id')

    @api.model
    def action_your_pipeline(self):
        if not self._dreyes_sites(self.env.company):
            return super().action_your_pipeline()
        self.env['res.partner']._check_distribution_reviewer()
        return self.env['ir.actions.actions']._for_xml_id('crm.crm_lead_action_pipeline')

    @api.model
    def _dreyes_pipeline_action(self, original):
        self.env['res.partner']._check_distribution_reviewer()
        team, stages = self._dreyes_setup(self.env.company)
        action = dict(original)
        action.update(name=_('Distribuidores'), domain=[('dreyes_is_distribution', '=', True),
                      ('company_id', '=', self.env.company.id)],
                      context=dict(self.env.context, default_type='opportunity', default_company_id=self.env.company.id,
                                   default_team_id=team.id, default_dreyes_is_distribution=True,
                                   default_stage_id=stages.filtered(lambda s: s.dreyes_state == 'no_profile').id,
                                   dreyes_distribution_pipeline=True, search_default_assigned_to_me=False,
                                   show_user_team_stages=False))
        search_view = self.env.ref('dreyes_dist_clients.view_distribution_pipeline_search', raise_if_not_found=False)
        if search_view:
            action['search_view_id'] = (search_view.id, _('Distribuidores'))
        action['views'] = [(self.env.ref('dreyes_dist_clients.view_distribution_pipeline_kanban').id, 'kanban')
                           if kind == 'kanban' else (view, kind) for view, kind in action['views']]
        return action


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    dreyes_is_distribution = fields.Boolean(default=False, copy=False, index=True)
    dreyes_profile_id = fields.Many2one('dreyes.distributor.profile', readonly=True, copy=False, ondelete='restrict', index=True, groups=REVIEWER)
    dreyes_website_id = fields.Many2one('website', string='Sitio de distribución', copy=False, groups=REVIEWER)
    _dreyes_profile_unique = models.Constraint('UNIQUE(dreyes_profile_id)', 'El distribuidor ya tiene una tarjeta en CRM.')

    dist_state = _dist_field(fields.Selection, 'state')
    dist_company_id = _dist_field(fields.Many2one, 'company_id')
    dist_website_id = _dist_field(fields.Many2one, 'website_id')
    dist_legal_business_name = _dist_field(fields.Char, 'legal_business_name', readonly=False)
    dist_segment_id = _dist_field(fields.Many2one, 'segment_id', readonly=False, store=True, index=True, compute_sudo=True)
    dist_pricelist_id = _dist_field(fields.Many2one, 'segment_id.pricelist_id', store=True, index=True, compute_sudo=True)
    dist_can_purchase = _dist_field(fields.Boolean, 'can_purchase')
    dist_is_complete = _dist_field(fields.Boolean, 'is_complete')
    dist_ein = _dist_field(fields.Char, 'ein', readonly=False)
    dist_tax_permit_number = _dist_field(fields.Char, 'tax_permit_number', readonly=False)
    dist_correction_reason = _dist_field(fields.Text, 'correction_reason', readonly=False)
    dist_tax_permit_file = _dist_field(fields.Binary, 'tax_permit_file')
    dist_tax_permit_filename = _dist_field(fields.Char, 'tax_permit_filename')
    dist_permit_ids = _dist_field(fields.One2many, 'permit_ids')
    dist_historical_import_source = _dist_field(fields.Char, 'historical_import_source')
    dist_historical_import_data = _dist_field(fields.Text, 'historical_import_data')
    dist_historical_approval_reason = _dist_field(fields.Text, 'historical_approval_reason', readonly=False)
    dist_historical_approved_at = _dist_field(fields.Datetime, 'historical_approved_at')
    dist_historical_approved_by_id = _dist_field(fields.Many2one, 'historical_approved_by_id')
    dist_submitted_at = _dist_field(fields.Datetime, 'submitted_at')
    dist_submitted_by_id = _dist_field(fields.Many2one, 'submitted_by_id')
    dist_reviewed_at = _dist_field(fields.Datetime, 'reviewed_at')
    dist_reviewed_by_id = _dist_field(fields.Many2one, 'reviewed_by_id')
    dist_approved_at = _dist_field(fields.Datetime, 'approved_at')
    dist_approved_by_id = _dist_field(fields.Many2one, 'approved_by_id')
    dist_first_name = _dist_field(fields.Char, 'contact_first_name', readonly=False)
    dist_last_name = _dist_field(fields.Char, 'contact_last_name', readonly=False)
    dist_street = _dist_field(fields.Char, 'partner_id.street', readonly=False)
    dist_street2 = _dist_field(fields.Char, 'partner_id.street2', readonly=False)
    dist_city = _dist_field(fields.Char, 'partner_id.city', readonly=False)
    dist_zip = _dist_field(fields.Char, 'partner_id.zip', readonly=False)
    dist_country_id = _dist_field(fields.Many2one, 'partner_id.country_id', readonly=False)
    dist_state_id = _dist_field(fields.Many2one, 'partner_id.state_id', readonly=False, store=True, index=True, compute_sudo=True)
    dist_portal_state = _dist_field(fields.Selection, 'partner_id.distribution_portal_state', compute_sudo=True)

    # Stored ORM-maintained projections allow native searchpanel GROUP BY/counters.
    # Computing them in sudo avoids breaking a normal contact edit by a salesperson
    # who cannot read distribution cards. Field groups and card record rules still
    # protect all reads; user edits keep the existing inverse/permission checks.
    dist_purchase_status = fields.Selection(
        [('enabled', 'Habilitada'), ('blocked', 'Bloqueada')], string='Compra',
        compute='_compute_dist_purchase_status', store=True, index=True,
        compute_sudo=True, groups=REVIEWER)

    @api.depends('dreyes_is_distribution', 'dreyes_profile_id.can_purchase')
    def _compute_dist_purchase_status(self):
        for card in self:
            card.dist_purchase_status = (
                'enabled' if card.dreyes_profile_id.can_purchase else 'blocked'
            ) if card.dreyes_is_distribution else False

    @api.model
    def default_get(self, names):
        vals = super().default_get(names)
        if self.env.context.get('default_dreyes_is_distribution'):
            self.env['res.partner']._check_distribution_reviewer()
            team, stages = self.env['crm.team']._dreyes_setup(self.env.company)
            defaults = {'stage_id': stages.filtered(lambda s: s.dreyes_state == 'no_profile').id,
                        'team_id': team.id, 'company_id': self.env.company.id, 'dreyes_is_distribution': True}
            sites = self.env['crm.team']._dreyes_sites(self.env.company)
            if len(sites) == 1:
                defaults['dreyes_website_id'] = sites.id
            vals.update({k: v for k, v in defaults.items() if k in names})
        return vals

    @api.model
    def _dreyes_sync_profile(self, profile):
        """Trusted internal synchronization; no client-supplied bypass context."""
        Lead = self.with_user(SUPERUSER_ID).with_company(profile.company_id).with_context(
            tracking_disable=True, mail_create_nosubscribe=True, default_dreyes_is_distribution=False,
            dreyes_distribution_customer=False)
        team, stages = self.env['crm.team']._dreyes_setup(profile.company_id)
        card = Lead.with_context(active_test=False).search([('dreyes_profile_id', '=', profile.id)])
        vals = {'name': profile.legal_business_name or profile.partner_id.name or _('Distribuidor'),
                'dreyes_is_distribution': True, 'dreyes_profile_id': profile.id,
                'dreyes_website_id': profile.website_id.id, 'company_id': profile.company_id.id,
                'team_id': team.id, 'type': 'opportunity', 'partner_id': profile.partner_id.id,
                'stage_id': stages.filtered(lambda s: s.dreyes_state == profile.state).id}
        if card:
            changed = {key: value for key, value in vals.items()
                       if (card[key].id if card._fields[key].type == 'many2one' else card[key]) != value}
            if changed:
                super(CrmLead, card).write(changed)
        else:
            card = super(CrmLead, Lead).create(dict(vals, user_id=False))
        return card

    @api.constrains('dreyes_is_distribution', 'dreyes_profile_id', 'company_id', 'partner_id', 'team_id', 'stage_id', 'dreyes_website_id')
    def _check_dreyes_profile_link(self):
        for card in self.filtered('dreyes_is_distribution'):
            p = card.sudo().dreyes_profile_id
            if (not p or card.company_id != p.company_id or card.partner_id != p.partner_id
                    or card.team_id.company_id != p.company_id or not card.team_id.dreyes_distribution
                    or card.stage_id.dreyes_company_id != p.company_id or card.stage_id.dreyes_state != p.state
                    or card.dreyes_website_id != p.website_id):
                raise ValidationError(_('La tarjeta CRM debe coincidir con el expediente y su compañía, cliente y estado.'))

    @api.model_create_multi
    def create(self, vals_list):
        records = self.browse()
        for original in vals_list:
            vals = dict(original)
            if vals.get('dreyes_profile_id'):
                raise AccessError(_('El vínculo con un expediente sólo se establece desde el flujo de distribución.'))
            if not vals.get('dreyes_is_distribution', self.env.context.get('default_dreyes_is_distribution', False)):
                records |= super(CrmLead, self).create(vals)
                continue
            self.env['res.partner']._check_distribution_reviewer()
            if vals.get('dreyes_profile_id') or (vals.get('company_id') and vals['company_id'] != self.env.company.id):
                raise AccessError(_('Cree la tarjeta desde la compañía activa sin asignar expedientes ajenos.'))
            team, stages = self.env['crm.team']._dreyes_setup(self.env.company)
            first = stages.filtered(lambda s: s.dreyes_state == 'no_profile')
            if vals.get('stage_id') and vals['stage_id'] != first.id:
                raise UserError(_('Un distribuidor nuevo debe comenzar en Sin perfil.'))
            partner = self.env['res.partner'].browse(vals.get('partner_id') or vals.get('commercial_partner_id')).commercial_partner_id
            reused = False
            if not partner:
                partner = self.env['res.partner']._distribution_existing_customer(vals.get('email_from'))
                reused = bool(partner)
                if partner and not partner.is_company:
                    # A person registered on the portal: the card creates its company.
                    partner.check_access('write')
                    partner = partner._dreyes_promote_to_company(
                        vals.get('partner_name') or vals.get('name') or partner.name)
            if not partner:
                values = {'name': vals.get('partner_name') or vals.get('name') or _('Distribuidor'),
                          'is_company': True, 'company_id': self.env.company.id, 'customer_rank': 1}
                if vals.get('email_from'): values['email'] = vals['email_from']
                if vals.get('phone'): values['phone'] = vals['phone']
                partner = self.env['res.partner'].with_context(dreyes_distribution_customer=False).create(values)
            partner.check_access('write')
            if partner.company_id and partner.company_id != self.env.company:
                raise UserError(_('El cliente pertenece a otra compañía.'))
            existing = self.env['dreyes.distributor.profile'].search([
                ('partner_id', '=', partner.id), ('company_id', '=', self.env.company.id)])
            if existing:
                raise UserError(_('Este cliente ya tiene un expediente. Abra su tarjeta existente en el pipeline.'))
            sites = self.env['crm.team']._dreyes_sites(self.env.company)
            site = self.env['website'].browse(vals.get('dreyes_website_id')) if vals.get('dreyes_website_id') else sites if len(sites) == 1 else self.env['website']
            if len(site) != 1 or site not in sites:
                raise UserError(_('Seleccione el sitio de distribución antes de guardar.'))
            profile = partner._create_distribution_profile(site)
            card = self._dreyes_sync_profile(profile).with_user(self.env.user)
            metadata = {k: v for k, v in vals.items() if k not in {
                'dreyes_is_distribution', 'dreyes_profile_id', 'dreyes_website_id', 'company_id', 'team_id',
                'partner_id', 'commercial_partner_id', 'stage_id', 'type'} and not k.startswith('dist_')}
            if metadata:
                card.write(metadata)
            if reused:
                card.message_post(body=_(
                    'Se usó el contacto existente %(name)s, que ya tenía el email %(email)s.',
                    name=partner.display_name, email=partner.email_normalized))
            records |= card
        return records

    def write(self, vals):
        cards = self.filtered('dreyes_is_distribution')
        projected = {key for key in vals if key.startswith('dist_')}
        editable = {'dist_legal_business_name', 'dist_segment_id', 'dist_ein', 'dist_tax_permit_number',
                    'dist_correction_reason', 'dist_historical_approval_reason', 'dist_first_name', 'dist_last_name',
                    'dist_street', 'dist_street2', 'dist_city', 'dist_zip', 'dist_country_id', 'dist_state_id'}
        if projected:
            self.env['res.partner']._check_distribution_reviewer()
            if projected - editable or cards != self:
                raise AccessError(_('Use las acciones de revisión para modificar estado y auditoría.'))
        if cards:
            self.env['res.partner']._check_distribution_reviewer()
            cards.check_access('write')
            for key in ('dreyes_is_distribution', 'dreyes_profile_id', 'company_id', 'team_id', 'partner_id', 'dreyes_website_id', 'type'):
                if key in vals and any((card[key].id if card._fields[key].type == 'many2one' else card[key]) != vals[key] for card in cards):
                    raise UserError(_('No cambie la identidad del distribuidor desde la tarjeta CRM.'))
            if vals.get('active') is False:
                raise UserError(_('Use Volver a sin perfil para suspender la compra; no archive el expediente.'))
            if 'stage_id' in vals:
                stage = self.env['crm.stage'].browse(vals['stage_id'])
                actions = {'no_profile': 'action_reset_profile', 'under_review': 'action_send_to_review',
                           'pending_approval': 'action_mark_reviewed', 'approved': 'action_approve'}
                for card in cards:
                    if stage.dreyes_company_id != card.company_id or stage.dreyes_state not in actions:
                        raise UserError(_('Utilice una de las cuatro etapas de distribución.'))
            if 'name' in vals:
                cards.dreyes_profile_id.write({'legal_business_name': vals['name']})
            # A native form may save edited data and a statusbar change together.
            # Persist the submitted fields before validating the requested review.
            remaining = {k: v for k, v in vals.items() if k != 'stage_id'}
            if remaining:
                super(CrmLead, cards).write(remaining)
            if 'stage_id' in vals:
                for card in cards:
                    if card.dreyes_profile_id.state != stage.dreyes_state:
                        getattr(card.dreyes_profile_id, actions[stage.dreyes_state])()
        elif 'dreyes_profile_id' in vals or vals.get('dreyes_is_distribution'):
            raise AccessError(_('No convierta oportunidades existentes en expedientes de distribución.'))
        normal = self - cards
        if normal:
            super(CrmLead, normal).write(vals)
        return True

    @api.model
    def _read_group_stage_ids(self, stages, domain):
        if self.env.context.get('dreyes_distribution_pipeline'):
            self.env['res.partner']._check_distribution_reviewer()
            return self.env['crm.stage'].search([('dreyes_company_id', '=', self.env.company.id)], order='sequence,id')
        return super()._read_group_stage_ids(stages, domain).filtered(lambda s: not s.dreyes_company_id)

    def _dist_action(self, method):
        self.ensure_one()
        self.env['res.partner']._check_distribution_reviewer()
        self.check_access('write')
        if not self.dreyes_is_distribution:
            raise UserError(_('La tarjeta no corresponde a un distribuidor.'))
        result = getattr(self.dreyes_profile_id, method)()
        return result if isinstance(result, dict) else {'type': 'ir.actions.client', 'tag': 'reload'}

    def action_dist_review(self): return self._dist_action('action_send_to_review')
    def action_dist_mark_reviewed(self): return self._dist_action('action_mark_reviewed')
    def action_dist_approve(self): return self._dist_action('action_approve')
    def action_dist_reset(self): return self._dist_action('action_reset_profile')
    def action_dist_correct(self): return self._dist_action('action_request_corrections')
    def action_dist_historical(self): return self._dist_action('action_approve_historical_import')
    def action_dist_upload(self): return self._dist_action('action_upload_tax_permit')
    def action_dist_portal_invite(self): return self.partner_id.with_company(self.company_id).action_distribution_portal_invite()
    def action_dist_followup(self): return self.partner_id.with_company(self.company_id).action_distribution_open_profile()

    def action_set_won(self):
        if self.filtered('dreyes_is_distribution'):
            raise UserError(_('Use Aprobar para habilitar al distribuidor.'))
        return super().action_set_won()

    def copy(self, default=None):
        if self.dreyes_is_distribution:
            raise UserError(_('El cliente ya tiene una tarjeta; cree un distribuidor nuevo desde Nuevo.'))
        return super().copy(default)

    def unlink(self):
        if self.filtered('dreyes_is_distribution'):
            raise UserError(_('No elimine expedientes del pipeline de distribución.'))
        return super().unlink()


class DistributionPipelineProfile(models.Model):
    _inherit = 'dreyes.distributor.profile'

    crm_card_ids = fields.One2many('crm.lead', 'dreyes_profile_id', groups=REVIEWER)

    @api.model_create_multi
    def create(self, vals_list):
        profiles = super().create(vals_list)
        for profile in profiles:
            if self.env['crm.team']._dreyes_sites(profile.company_id):
                self.env['crm.lead']._dreyes_sync_profile(profile)
        return profiles

    def write(self, vals):
        if any(key in vals for key in ('partner_id', 'company_id', 'website_id')):
            for profile in self:
                if profile.sudo().crm_card_ids and any(
                        (profile[k].id != vals[k]) for k in ('partner_id', 'company_id', 'website_id') if k in vals):
                    raise UserError(_('El expediente ya está vinculado al pipeline; no cambie su identidad.'))
        result = super().write(vals)
        for profile in self:
            if self.env['crm.team']._dreyes_sites(profile.company_id):
                self.env['crm.lead']._dreyes_sync_profile(profile)
        return result

    def _dreyes_move_to_partner(self, partner):
        super()._dreyes_move_to_partner(partner)
        for profile in self:
            if self.env['crm.team']._dreyes_sites(profile.company_id):
                self.env['crm.lead']._dreyes_sync_profile(profile)

    def _dreyes_review_holders(self):
        cards = self.sudo().crm_card_ids
        return super()._dreyes_review_holders() + ([cards] if cards else [])

    def _dreyes_review_target(self):
        return self.sudo().crm_card_ids[:1] or super()._dreyes_review_target()

    def _dreyes_review_user(self):
        """The salesperson of the CRM card when they are a reviewer; otherwise the default."""
        return (self._dreyes_reviewer_user(self.sudo().crm_card_ids[:1].user_id)
                or super()._dreyes_review_user())

    def _dreyes_after_notice(self, message):
        """Log the notice on the CRM cards too, without notifying anyone."""
        super()._dreyes_after_notice(message)
        for card in self.sudo().crm_card_ids:
            card._message_log(
                body=Markup("<p><b>%s</b></p>%s") % (message.subject or "", message.body),
                author_id=message.author_id.id,
            )

    @api.model
    def _backfill_crm_pipeline(self):
        for profile in self.sudo().search([]):
            if self.env['crm.team']._dreyes_sites(profile.company_id):
                self.env['crm.lead']._dreyes_sync_profile(profile)

    @api.model
    def _dreyes_remove_internal_user_profiles(self):
        """Delete profiles (and their CRM cards) wrongly created for internal users.

        Administrative cleanup run from a migration; sale orders are kept.
        """
        if not self.env.su:
            raise AccessError(_('La limpieza de expedientes internos es administrativa.'))
        users = self.env['res.users'].with_context(active_test=False).search([('share', '=', False)])
        # Only profiles held directly by an internal user's own partner: a customer company
        # that merely has an employee among its contacts keeps its profile.
        profiles = self.search([('partner_id', 'in', users.partner_id.ids)])
        if not profiles:
            return profiles
        for profile in profiles:
            _logger.info('Removing distributor profile %s (%s, state=%s) of an internal user',
                         profile.id, profile.partner_id.display_name, profile.state)
            partner = profile.partner_id.commercial_partner_id.with_company(profile.company_id)
            # Reset only the pricelist granted by the distribution approval, never a manual one.
            # Compare the stored value: the computed field falls back to defaults.
            if profile.segment_id.pricelist_id and partner.specific_property_product_pricelist == profile.segment_id.pricelist_id:
                partner.specific_property_product_pricelist = False
        cards = self.env['crm.lead'].with_context(active_test=False).search([('dreyes_profile_id', 'in', profiles.ids)])
        # CrmLead.unlink forbids deleting distribution cards; bypass it for this cleanup only.
        super(CrmLead, cards).unlink()
        removed = profiles.ids
        # The ORM also deletes the profile's attachments (tax permits) and chatter.
        profiles.unlink()
        return self.browse(removed)


class ResPartnerPipeline(models.Model):
    _inherit = 'res.partner'

    dreyes_registration_website_id = fields.Many2one('website', store=False, groups=REVIEWER, string='Sitio de distribución')

    @api.model
    def action_dreyes_crm_customers(self):
        xmlid = 'dreyes_dist_clients.action_crm_distribution_customers' if self.env['crm.team']._dreyes_sites(self.env.company) else 'base.action_partner_form'
        return self.env['ir.actions.actions']._for_xml_id(xmlid)

    @api.model
    def _dreyes_customer_action(self, original):
        self._check_distribution_reviewer()
        action = dict(original)
        action.update(name=_('Clientes distribuidores'),
                      domain=[('distribution_has_profile', '=', True), ('parent_id', '=', False)],
                      context=dict(self.env.context, res_partner_search_mode='customer', default_is_company=True,
                                   default_company_id=self.env.company.id, dreyes_distribution_customer=True))
        sites = self._distribution_websites()
        if len(sites) == 1:
            action['context']['default_dreyes_registration_website_id'] = sites.id
        return action

    @api.model
    def default_get(self, names):
        vals = super().default_get(names)
        if self.env.context.get('dreyes_distribution_customer'):
            self._check_distribution_reviewer()
            if 'company_id' in names:
                vals['company_id'] = self.env.company.id
            sites = self._distribution_websites()
            if 'dreyes_registration_website_id' in names and len(sites) == 1:
                vals['dreyes_registration_website_id'] = sites.id
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.context.get('dreyes_distribution_customer'):
            return super().create(vals_list)
        self._check_distribution_reviewer()
        sites = self._distribution_websites()
        prepared, chosen = [], []
        for original in vals_list:
            vals = dict(original)
            sid = vals.pop('dreyes_registration_website_id', None) or self.env.context.get('default_dreyes_registration_website_id')
            site = self.env['website'].browse(sid) if sid else sites if len(sites) == 1 else self.env['website']
            if not vals.get('parent_id') and (len(site) != 1 or site not in sites):
                raise UserError(_('Seleccione un sitio de distribución antes de guardar el cliente.'))
            if not vals.get('parent_id'):
                existing = self._distribution_existing_customer(vals.get('email'))
                if existing:
                    raise UserError(_(
                        'Ya existe el contacto %(name)s con el email %(email)s. Ábralo y use "Crear expediente de distribución".',
                        name=existing.display_name, email=email_normalize(vals['email'])))
            prepared.append(vals)
            chosen.append(site)
        partners = super().create(prepared)
        for partner, site in zip(partners, chosen):
            if not partner.parent_id:
                partner._create_distribution_profile(site)
        return partners


class DistributionNativeActions(models.Model):
    _inherit = 'ir.actions.act_window'

    def _get_action_dict(self):
        action = super()._get_action_dict()
        # Native window actions may be reloaded directly by the router/bookmarks,
        # without re-running the menu's server action. Apply the company scope here.
        pipeline = self.env.ref('crm.crm_lead_action_pipeline')
        customers = self.env.ref('dreyes_dist_clients.action_crm_distribution_customers', raise_if_not_found=False)
        if self.id == pipeline.id:
            if self.env['crm.team']._dreyes_sites(self.env.company):
                return self.env['crm.team']._dreyes_pipeline_action(action)
        elif customers and self.id == customers.id:
            if self.env['crm.team']._dreyes_sites(self.env.company):
                return self.env['res.partner']._dreyes_customer_action(action)
            return self.env['ir.actions.actions']._for_xml_id('base.action_partner_form')
        return action
