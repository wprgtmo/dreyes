"""Explicit, auditable approval for migrated distribution customers only."""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError


class DistributionHistoricalImport(models.Model):
    _inherit = 'dreyes.distributor.profile'

    historical_import_source = fields.Char(readonly=True, copy=False, groups='dreyes_dist.group_distribution_reviewer', tracking=True)
    historical_import_data = fields.Text(readonly=True, copy=False, groups='dreyes_dist.group_distribution_reviewer')
    historical_approval_reason = fields.Text(copy=False, groups='dreyes_dist.group_distribution_reviewer', tracking=True)
    historical_approved_at = fields.Datetime(readonly=True, copy=False, groups='dreyes_dist.group_distribution_reviewer')
    historical_approved_by_id = fields.Many2one('res.users', readonly=True, copy=False, groups='dreyes_dist.group_distribution_reviewer')

    @api.model
    def _check_historical_provenance_write(self, values):
        if {'historical_import_source', 'historical_import_data', 'historical_approved_at', 'historical_approved_by_id'}.intersection(values) and not self.env.su:
            raise AccessError(_('El origen y la auditoría histórica sólo pueden establecerse mediante la importación administrativa.'))

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            self._check_historical_provenance_write(values)
        return super().create(vals_list)

    def write(self, values):
        self._check_historical_provenance_write(values)
        return super().write(values)

    def action_approve_historical_import(self):
        self._check_reviewer()
        self.check_access('write')
        company = self.env.ref('dreyes_distribution_import.company', raise_if_not_found=False)
        website = self.env.ref('dreyes_distribution_import.website', raise_if_not_found=False)
        for profile in self:
            registered = self.env['ir.model.data'].sudo().search_count([
                ('module', '=', 'dreyes_distribution_import'), ('name', '=like', 'profile_%'),
                ('model', '=', self._name), ('res_id', '=', profile.id),
            ])
            if (not company or not website or not registered or not profile.historical_import_source
                    or profile.company_id != company or profile.website_id != website or website.company_id != company):
                raise UserError(_('Sólo se pueden aprobar por esta vía clientes identificados por la importación de Distribución.'))
            if not (profile.historical_approval_reason or '').strip():
                raise UserError(_('Registre el motivo de la aprobación histórica.'))
            if (not profile.partner_id.active or not profile.legal_business_name
                    or (profile.partner_id.company_id and profile.partner_id.company_id != company)
                    or not profile.segment_id or not profile.segment_id.active or profile.segment_id.company_id != company
                    or not profile.segment_id.pricelist_id.active
                    or (profile.segment_id.pricelist_id.company_id and profile.segment_id.pricelist_id.company_id != company)):
                raise UserError(_('El cliente, la compañía, el segmento y la lista de precios deben ser válidos y activos.'))
        now = fields.Datetime.now()
        for profile in self:
            if profile.state == 'approved' and profile.historical_approved_at:
                continue
            profile.sudo().write({
                'state': 'approved', 'approved_at': now, 'approved_by_id': self.env.user.id,
                'historical_approved_at': now, 'historical_approved_by_id': self.env.user.id,
            })
            profile._activate_pricelist()
        return True
