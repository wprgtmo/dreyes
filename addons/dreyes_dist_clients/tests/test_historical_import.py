from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestHistoricalImport(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.website = cls.env['website'].create({'name': 'Historical test', 'company_id': cls.company.id})
        cls.pricelist = cls.env['product.pricelist'].create({'name': 'Historical prices', 'company_id': cls.company.id})
        cls.segment = cls.env['dreyes.market.segment'].create({'name': 'Historical customers', 'company_id': cls.company.id, 'pricelist_id': cls.pricelist.id})
        cls.partner = cls.env['res.partner'].create({'name': 'Historical buyer', 'company_id': cls.company.id})
        cls.profile = cls.env['dreyes.distributor.profile'].sudo().create({
            'partner_id': cls.partner.id, 'company_id': cls.company.id, 'website_id': cls.website.id,
            'legal_business_name': 'Historical buyer', 'segment_id': cls.segment.id,
            'historical_import_source': 'test-import', 'historical_approval_reason': 'Existing customer migration',
        })
        cls.reviewer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Historical reviewer', 'login': 'historical-reviewer-test',
            'company_id': cls.company.id, 'company_ids': [(6, 0, cls.company.ids)],
            'group_ids': [(6, 0, cls.env.ref('dreyes_dist.group_distribution_reviewer').ids)],
        })
        for name, record in [('company', cls.company), ('website', cls.website), ('profile_test', cls.profile)]:
            xmlid = cls.env['ir.model.data'].search([('module', '=', 'dreyes_distribution_import'), ('name', '=', name)])
            vals = {'module': 'dreyes_distribution_import', 'name': name, 'model': record._name, 'res_id': record.id, 'noupdate': True}
            if xmlid:
                xmlid.write(vals)
            else:
                cls.env['ir.model.data'].create(vals)

    def test_approval_audit_prices_and_no_email(self):
        mails = self.env['mail.mail'].search_count([])
        self.profile.with_user(self.reviewer).action_approve_historical_import()
        self.assertTrue(self.profile.can_purchase)
        self.assertFalse(self.profile.ein)
        self.assertFalse(self.profile.current_permit_id)
        self.assertEqual(self.profile.historical_approved_by_id, self.reviewer)
        self.assertTrue(self.profile.historical_approved_at)
        self.assertEqual(self.partner.with_company(self.company).specific_property_product_pricelist, self.pricelist)
        self.assertEqual(mails, self.env['mail.mail'].search_count([]))
        before = self.profile.historical_approved_at
        self.profile.with_user(self.reviewer).action_approve_historical_import()
        self.assertEqual(before, self.profile.historical_approved_at)

    def test_segment_reason_and_standard_requirements(self):
        self.profile.segment_id = False
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve_historical_import()
        self.profile.segment_id = self.segment
        self.profile.historical_approval_reason = False
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve_historical_import()
        self.profile.state = 'pending_approval'
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve()

    def test_non_imported_customer_rejected(self):
        self.env['ir.model.data'].search([('module', '=', 'dreyes_distribution_import'), ('name', '=', 'profile_test')]).unlink()
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve_historical_import()

    def test_public_user_cannot_approve(self):
        with self.assertRaises(UserError):
            self.profile.with_user(self.env.ref('base.public_user')).action_approve_historical_import()

    def test_reviewer_cannot_forge_provenance_or_audit(self):
        for values in [{'historical_import_source': 'forged'}, {'historical_approved_by_id': self.reviewer.id}]:
            with self.assertRaises(AccessError):
                self.profile.with_user(self.reviewer).write(values)

    def test_wrong_company_and_inactive_segment_rejected(self):
        self.segment.active = False
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve_historical_import()
        self.segment.active = True
        other = self.env['res.company'].create({'name': 'Other historical test'})
        self.env['ir.model.data'].search([('module', '=', 'dreyes_distribution_import'), ('name', '=', 'company')]).res_id = other.id
        with self.assertRaises(UserError):
            self.profile.with_user(self.reviewer).action_approve_historical_import()
