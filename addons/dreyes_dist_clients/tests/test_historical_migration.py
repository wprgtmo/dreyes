import importlib.util
import json

from odoo.tests import TransactionCase, tagged
from odoo.tools.misc import file_path


@tagged('post_install', '-at_install')
class TestHistoricalApprovalMigration(TransactionCase):
    def test_historical_approval_data_is_kept_in_the_chatter(self):
        spec = importlib.util.spec_from_file_location(
            'dreyes_dist_clients_historical_migration',
            file_path('dreyes_dist_clients/migrations/19.0.1.11.0/post-migrate.py'))
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        company = self.env['res.company'].create({'name': 'Historical migration test'})
        site = self.env['website'].create({'name': 'Historical portal', 'company_id': company.id,
                                           'signup_form_type': 'extended'})
        partner = self.env['res.partner'].create({'name': 'Imported <b>market</b>', 'is_company': True,
                                                  'company_id': company.id})
        profile = self.env['dreyes.distributor.profile'].create({
            'partner_id': partner.id, 'company_id': company.id, 'website_id': site.id,
            'legal_business_name': 'Imported market LLC'})
        other = self.env['dreyes.distributor.profile'].create({
            'partner_id': self.env['res.partner'].create({'name': 'Not imported', 'is_company': True}).id,
            'company_id': company.id, 'website_id': site.id, 'legal_business_name': 'Not imported LLC'})
        row = json.dumps([{'Company Name': 'Imported market', 'Email': 'market@example.com'}])
        cr = self.env.cr
        for column, kind in (('historical_import_source', 'varchar'), ('historical_import_data', 'text'),
                             ('historical_approval_reason', 'text'),
                             ('historical_approved_at', 'timestamp'), ('historical_approved_by_id', 'integer')):
            cr.execute(f'ALTER TABLE dreyes_distributor_profile ADD COLUMN IF NOT EXISTS {column} {kind}')
        cr.execute("""UPDATE dreyes_distributor_profile
                         SET historical_import_source = 'dreyesdistribution/2026-12-04',
                             historical_import_data = %s, historical_approval_reason = 'Cliente <script>x</script>',
                             historical_approved_at = '2026-12-04 07:43:34', historical_approved_by_id = %s
                       WHERE id = %s""", (row, self.env.user.id, profile.id))
        migration.migrate(cr, '19.0.1.10.0')
        migration.migrate(cr, '19.0.1.10.0')
        self.env.invalidate_all()

        notes = self.env['mail.message'].search([
            ('model', '=', profile._name), ('res_id', '=', profile.id), ('body', 'ilike', 'Aprobación histórica')])
        self.assertEqual(len(notes), 1)
        self.assertIn('dreyesdistribution/2026-12-04', notes.body)
        self.assertIn('2026-12-04 07:43:34', notes.body)
        self.assertIn(self.env.user.name, notes.body)
        self.assertNotIn('<script>', notes.body)
        self.assertEqual(len(notes.attachment_ids), 1)
        attachment = notes.attachment_ids
        self.assertEqual((attachment.name, attachment.res_model, attachment.res_id, attachment.public),
                         ('importacion_historica.json', profile._name, profile.id, False))
        self.assertEqual(attachment.raw.decode(), row)
        self.assertFalse(self.env['mail.message'].search_count([
            ('model', '=', other._name), ('res_id', '=', other.id), ('body', 'ilike', 'Aprobación histórica')]))
