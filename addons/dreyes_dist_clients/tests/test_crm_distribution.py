import base64
from lxml import etree
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestCRMDistribution(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'CRM distribution test'})
        cls.other_company = cls.env['res.company'].create({'name': 'CRM other company'})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id, cls.other_company.id]))
        cls.website = cls.env['website'].create({
            'name': 'CRM distribution', 'company_id': cls.company.id, 'signup_form_type': 'extended'})
        cls.other_website = cls.env['website'].create({
            'name': 'CRM other', 'company_id': cls.other_company.id, 'signup_form_type': 'extended'})
        cls.partner = cls.env['res.partner'].create({
            'name': 'CRM buyer', 'is_company': True, 'first_name': 'Ana', 'last_name': 'Buyer',
            'email': 'crm-buyer@example.com', 'phone': '5125550100', 'street': '1 Main',
            'city': 'Austin', 'zip': '78701', 'country_id': cls.env.ref('base.us').id,
            'state_id': cls.env.ref('base.state_us_43').id})
        cls.child = cls.env['res.partner'].create({'name': 'CRM contact', 'parent_id': cls.partner.id})
        cls.new_partner = cls.env['res.partner'].create({'name': 'CRM new buyer', 'is_company': True})
        cls.pricelist = cls.env['product.pricelist'].create({'name': 'CRM wholesale', 'company_id': cls.company.id})
        cls.segment = cls.env['dreyes.market.segment'].create({
            'name': 'CRM market', 'company_id': cls.company.id, 'pricelist_id': cls.pricelist.id})
        cls.profile = cls.env['dreyes.distributor.profile'].create({
            'partner_id': cls.partner.id, 'company_id': cls.company.id, 'website_id': cls.website.id,
            'legal_business_name': 'CRM Buyer LLC', 'segment_id': cls.segment.id,
            'ein': '123456789', 'tax_permit_number': '12345678901'})
        attachment = cls.env['ir.attachment'].create({
            'name': 'crm-permit.pdf', 'datas': base64.b64encode(b'%PDF-1.4 CRM'),
            'res_model': cls.profile._name, 'res_id': cls.profile.id})
        cls.profile.current_permit_id = cls.env['dreyes.distributor.permit'].create({
            'profile_id': cls.profile.id, 'attachment_id': attachment.id, 'filename': 'crm-permit.pdf'})
        cls.other_profile = cls.env['dreyes.distributor.profile'].create({
            'partner_id': cls.partner.id, 'company_id': cls.other_company.id,
            'website_id': cls.other_website.id, 'legal_business_name': 'Other buyer'})
        users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.reviewer = users.create({
            'name': 'CRM reviewer', 'login': 'crm-reviewer-test', 'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id, cls.other_company.id])],
            'group_ids': [(6, 0, cls.env.ref('dreyes_dist.group_distribution_reviewer').ids)]})
        cls.salesperson = users.create({
            'name': 'CRM salesperson', 'login': 'crm-sales-test', 'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'group_ids': [(6, 0, cls.env.ref('sales_team.group_sale_salesman').ids)]})

    def _customer(self, partner=None, company=None):
        return (partner or self.partner).with_user(self.reviewer).with_company(company or self.company)

    def test_native_views_and_legacy_links(self):
        for name in ('action_crm_distribution_customers', 'action_crm_distribution_pending'):
            action = self.env.ref('dreyes_dist_clients.' + name)
            self.assertEqual(action.res_model, 'res.partner')
            self.assertEqual(action.view_mode, 'kanban,list,form,activity')
            self.assertFalse(action.view_ids)
        self.assertEqual(self.env.ref('dreyes_dist_clients.action_distribution_clients_all').res_model,
                         'dreyes.distributor.profile')
        self.assertFalse(self.env['ir.module.module'].search([('name', '=', 'dreyes_dist_clients')]).application)

    def test_projection_and_edits_follow_active_company(self):
        customer = self._customer()
        self.assertEqual(customer.distribution_profile_id, self.profile)
        customer.write({'distribution_legal_business_name': 'Edited in CRM'})
        self.assertEqual(self.profile.legal_business_name, 'Edited in CRM')
        other = self._customer(company=self.other_company)
        self.assertEqual(other.distribution_profile_id, self.other_profile)
        self.assertEqual(other.distribution_legal_business_name, 'Other buyer')
        self.assertEqual(customer.distribution_legal_business_name, 'Edited in CRM')
        self.assertEqual(self._customer(self.child).distribution_profile_id, self.profile)
        self.assertEqual(customer.distribution_state, 'no_profile')
        self.assertEqual(other.distribution_state, 'no_profile')
        self.other_profile.state = 'under_review'
        self.assertEqual(other.distribution_state, 'under_review')
        self.assertEqual(customer.distribution_state, 'no_profile')

    def test_native_search_uses_company_and_handles_empty_values(self):
        Partner = self._customer().env['res.partner']
        self.assertIn(self.partner, Partner.search([('distribution_has_profile', '=', True)]))
        self.assertNotIn(self.new_partner, Partner.search([('distribution_has_profile', '=', True)]))
        self.assertIn(self.new_partner, Partner.search([('distribution_has_profile', '=', False)]))
        self.assertIn(self.partner, Partner.search([('distribution_segment_id', '=', self.segment.id)]))
        self.assertIn(self.new_partner, Partner.search([('distribution_segment_id', '=', False)]))
        self.assertIn(self.new_partner, Partner.search([('distribution_state', '!=', 'approved')]))
        self.assertIn(self.partner, Partner.search([('distribution_state', '=', 'no_profile')]))
        self.assertNotIn(self.partner, Partner.with_company(self.other_company).search([('distribution_segment_id', '=', self.segment.id)]))
        self.assertFalse(Partner.search([('distribution_has_profile', 'in', [])]))

    def test_delegated_workflow_and_permit_replacement(self):
        customer = self._customer()
        customer.action_distribution_send_to_review()
        self.assertEqual(self.profile.state, 'under_review')
        customer.action_distribution_mark_reviewed()
        customer.action_distribution_approve()
        self.assertTrue(customer.distribution_can_purchase)
        self.assertEqual(customer.distribution_pricelist_id, self.pricelist)
        self.assertEqual(self.other_profile.state, 'no_profile')
        wizard_action = customer.action_distribution_upload_permit()
        self.assertEqual(wizard_action['context']['default_profile_id'], self.profile.id)
        wizard = customer.env['dreyes.distributor.permit.upload'].create({
            'profile_id': self.profile.id, 'filename': 'replacement.pdf',
            'file': base64.b64encode(b'%PDF-1.4 replacement')})
        wizard.action_upload()
        self.assertEqual(self.profile.state, 'under_review')
        self.assertFalse(customer.distribution_can_purchase)
        self.assertEqual(len(customer.distribution_permit_ids), 2)
        self.assertTrue(customer.distribution_tax_permit_file)
        customer.action_distribution_reset()
        self.assertEqual(self.profile.state, 'no_profile')

    def test_corrections_and_standard_validation_are_preserved(self):
        customer = self._customer()
        customer.action_distribution_send_to_review()
        with self.assertRaises(UserError):
            customer.action_distribution_request_corrections()
        customer.distribution_correction_reason = 'Complete documentation'
        customer.action_distribution_request_corrections()
        self.assertEqual(self.profile.state, 'no_profile')
        self.profile.ein = False
        customer.action_distribution_send_to_review()
        with self.assertRaises(UserError):
            customer.action_distribution_mark_reviewed()
        with self.assertRaises(UserError):
            customer.action_distribution_approve_historical()

    def test_creation_reuses_commercial_customer_without_accounts_or_emails(self):
        customer = self._customer(self.new_partner)
        users = self.env['res.users'].search_count([])
        mails = self.env['mail.mail'].search_count([])
        self.assertFalse(customer.distribution_has_profile)
        customer.action_create_distribution_profile()
        self.assertTrue(customer.distribution_has_profile)
        profile = customer.distribution_profile_id
        self.assertEqual(profile.state, 'no_profile')
        self.assertFalse(profile.can_purchase)
        self.assertEqual(profile.website_id, self.website)
        customer.action_create_distribution_profile()
        self.assertEqual(customer.distribution_profile_id, profile)
        child = customer.env['res.partner'].create({'name': 'New child', 'parent_id': customer.id})
        child.action_create_distribution_profile()
        self.assertEqual(child.distribution_profile_id, profile)
        self.assertEqual(users, self.env['res.users'].search_count([]))
        self.assertEqual(mails, self.env['mail.mail'].search_count([]))

    def test_multi_site_requires_selection_and_rejects_wrong_site_or_company(self):
        second = self.env['website'].create({
            'name': 'CRM second site', 'company_id': self.company.id, 'signup_form_type': 'extended'})
        customer = self._customer(self.new_partner)
        action = customer.action_create_distribution_profile()
        self.assertEqual(action['res_model'], 'dreyes.distributor.profile.create')
        self.assertFalse(customer.distribution_has_profile)
        wizard = customer.env['dreyes.distributor.profile.create'].create({
            'partner_id': customer.id, 'company_id': self.company.id, 'website_id': self.other_website.id})
        with self.assertRaises(UserError):
            wizard.action_create_profile()
        wizard.website_id = second
        wizard.action_create_profile()
        self.assertEqual(customer.distribution_profile_id.website_id, second)
        wizard.company_id = self.other_company
        with self.assertRaises(UserError):
            wizard.action_create_profile()
        owned = self.env['res.partner'].create({'name': 'Other company customer', 'company_id': self.other_company.id})
        with self.assertRaises(UserError):
            self._customer(owned)._create_distribution_profile(self.website)

    def test_no_distribution_site_rejects_creation(self):
        self.website.signup_form_type = 'basic'
        with self.assertRaises(UserError):
            self._customer(self.new_partner).action_create_distribution_profile()

    def test_non_reviewer_cannot_read_search_edit_or_use_actions(self):
        for user in (self.salesperson, self.env.ref('base.public_user')):
            customer = self.partner.with_user(user).with_company(self.company)
            with self.assertRaises(AccessError):
                customer.read(['distribution_ein'])
            with self.assertRaises(AccessError):
                customer.write({'distribution_segment_id': self.segment.id})
            for method in ('action_distribution_send_to_review', 'action_distribution_upload_permit',
                           'action_create_distribution_profile', 'action_distribution_open_profile'):
                with self.assertRaises(AccessError):
                    getattr(customer, method)()
            with self.assertRaises(AccessError):
                customer.search([('distribution_state', '=', 'approved')])

    def test_projection_cannot_write_state_pointer_or_audit(self):
        customer = self._customer()
        for values in ({'distribution_state': 'approved'}, {'distribution_profile_id': self.other_profile.id},
                       {'distribution_approved_by_id': self.reviewer.id}):
            with self.assertRaises(AccessError):
                customer.write(values)
        with self.assertRaises(UserError):
            self._customer(self.new_partner).write({'distribution_ein': '123456789'})
        with self.assertRaises(UserError):
            customer.env['res.partner'].create({'name': 'Forged CRM buyer', 'distribution_ein': '123456789'})

    def test_reviewer_menu_access_does_not_grant_opportunities(self):
        self.assertFalse(self.reviewer.has_group('sales_team.group_sale_salesman'))
        ordinary = self.env['crm.lead'].create({'name': 'Ordinary restricted opportunity'})
        self.assertFalse(ordinary.with_user(self.reviewer).has_access('read'))
        menus = self.env['ir.ui.menu'].with_user(self.reviewer)
        visible = menus._visible_menu_ids()
        self.assertIn(self.env.ref('crm.crm_menu_root').id, visible)
        self.assertIn(self.env.ref('crm.menu_crm_opportunities').id, visible)

    def test_native_form_hides_distribution_from_sales_and_resolves_from_lead(self):
        form = self._customer().get_view(view_id=self.env.ref('base.view_partner_form').id, view_type='form')
        self.assertTrue(etree.fromstring(form['arch']).xpath("//page[@name='dreyes_distribution']"))
        salesperson = self.partner.with_user(self.salesperson).with_context(allowed_company_ids=[self.company.id])
        sales_form = salesperson.get_view(view_id=self.env.ref('base.view_partner_form').id, view_type='form')
        self.assertFalse(etree.fromstring(sales_form['arch']).xpath("//page[@name='dreyes_distribution']"))
        lead = self.env['crm.lead'].create({'name': 'Native CRM opportunity', 'partner_id': self.partner.id, 'company_id': self.company.id})
        before = lead.stage_id
        self.assertEqual(lead.partner_id.with_user(self.reviewer).distribution_profile_id, self.profile)
        self._customer().action_distribution_reset()
        self.assertEqual(lead.stage_id, before)

    def test_backend_cannot_create_profile_for_internal_user_contact(self):
        employee = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'CRM employee', 'login': 'crm-employee-test', 'company_id': self.company.id,
            'company_ids': [(6, 0, [self.company.id])], 'group_ids': [(6, 0, self.env.ref('base.group_user').ids)]})
        customer = self._customer(employee.partner_id)
        with self.assertRaises(UserError):
            customer.action_create_distribution_profile()
        self.assertFalse(self.env['dreyes.distributor.profile'].search([('partner_id', '=', employee.partner_id.id)]))
