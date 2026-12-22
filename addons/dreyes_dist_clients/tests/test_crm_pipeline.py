import base64
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestDistributionPipeline(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env['res.company'].create({'name': 'Pipeline distribution test'})
        cls.other = cls.env['res.company'].create({'name': 'Ordinary sales test'})
        cls.env = cls.env(context=dict(cls.env.context, allowed_company_ids=[cls.company.id, cls.other.id]))
        cls.site = cls.env['website'].create({'name': 'Pipeline portal', 'company_id': cls.company.id, 'signup_form_type': 'extended'})
        cls.partner = cls.env['res.partner'].create({
            'name': 'Pipeline buyer', 'is_company': True, 'company_id': cls.company.id,
            'first_name': 'Ana', 'last_name': 'Buyer', 'email': 'pipeline@example.com', 'phone': '5125550100',
            'street': '1 Main St', 'city': 'Austin', 'zip': '78701',
            'country_id': cls.env.ref('base.us').id, 'state_id': cls.env.ref('base.state_us_43').id})
        cls.child = cls.env['res.partner'].create({'name': 'Delivery address', 'parent_id': cls.partner.id, 'type': 'delivery'})
        cls.pricelist = cls.env['product.pricelist'].create({'name': 'Pipeline prices', 'company_id': cls.company.id})
        cls.segment = cls.env['dreyes.market.segment'].create({'name': 'Pipeline segment', 'company_id': cls.company.id, 'pricelist_id': cls.pricelist.id})
        cls.profile = cls.env['dreyes.distributor.profile'].create({
            'partner_id': cls.partner.id, 'company_id': cls.company.id, 'website_id': cls.site.id,
            'legal_business_name': 'Pipeline buyer LLC', 'segment_id': cls.segment.id,
            'ein': '123456789', 'tax_permit_number': '12345678901'})
        attachment = cls.env['ir.attachment'].create({'name': 'pipeline.pdf', 'datas': base64.b64encode(b'%PDF-1.4 test'),
            'res_model': cls.profile._name, 'res_id': cls.profile.id})
        cls.profile.current_permit_id = cls.env['dreyes.distributor.permit'].create({
            'profile_id': cls.profile.id, 'attachment_id': attachment.id, 'filename': 'pipeline.pdf'})
        cls.reviewer = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Pipeline reviewer', 'login': 'pipeline-reviewer-test', 'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id, cls.other.id])],
            'group_ids': [(6, 0, cls.env.ref('dreyes_dist.group_distribution_reviewer').ids)]})
        cls.sales = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Ordinary salesperson', 'login': 'pipeline-sales-test', 'company_id': cls.company.id,
            'company_ids': [(6, 0, [cls.company.id])],
            'group_ids': [(6, 0, cls.env.ref('sales_team.group_sale_salesman').ids)]})

    def _stage(self, state):
        return self.env['crm.stage'].search([('dreyes_company_id', '=', self.company.id), ('dreyes_state', '=', state)])

    def _card(self):
        return self.profile.crm_card_ids.with_user(self.reviewer)

    def _new_model(self):
        return self.env['crm.lead'].with_user(self.reviewer).with_context(default_dreyes_is_distribution=True)

    def test_main_pipeline_and_customers_are_native_and_company_scoped(self):
        action = self.env['crm.team'].with_user(self.reviewer).action_your_pipeline()
        self.assertEqual(action['res_model'], 'crm.lead')
        self.assertFalse(action['context']['search_default_assigned_to_me'])
        self.assertIn(('company_id', '=', self.company.id), action['domain'])
        stages = self.env['crm.lead'].with_user(self.reviewer).with_context(action['context'])._read_group_stage_ids(self.env['crm.stage'], [])
        self.assertEqual(stages.mapped('dreyes_state'), ['no_profile','under_review','pending_approval','approved'])
        customers = self.env['res.partner'].with_user(self.reviewer).action_dreyes_crm_customers()
        self.assertEqual(customers['res_model'], 'res.partner')
        records = self.env['res.partner'].with_user(self.reviewer).search(customers['domain'])
        self.assertIn(self.partner, records)
        self.assertNotIn(self.child, records)
        self.assertEqual(self.env.ref('crm.res_partner_menu_customer').action,
                         self.env.ref('dreyes_dist_clients.action_native_crm_distribution_customers'))

    def _panel(self, field, filter_domain=None, **kwargs):
        action = self.env['crm.team'].with_user(self.reviewer).action_your_pipeline()
        return self._card().with_context(action['context']).search_panel_select_multi_range(
            field, search_domain=action['domain'], filter_domain=filter_domain or [],
            enable_counters=True, **kwargs)['values']

    def test_searchpanel_has_six_native_filters_only_in_distribution_pipeline(self):
        from lxml import etree
        action = self.env['crm.team'].with_user(self.reviewer).action_your_pipeline()
        self.assertEqual(action['search_view_id'][0], self.env.ref('dreyes_dist_clients.view_distribution_pipeline_search').id)
        view = self._card().get_view(action['search_view_id'][0], 'search')
        fields = etree.fromstring(view['arch']).xpath('//searchpanel/field/@name')
        self.assertEqual(fields, ['stage_id','dist_segment_id','dist_pricelist_id','dist_purchase_status','user_id','dist_state_id'])
        other = self.env['crm.team'].with_company(self.other).action_your_pipeline()
        self.assertNotEqual(other['search_view_id'][0], action['search_view_id'][0])

    def test_searchpanel_stage_counters_include_all_four_columns(self):
        values = self._panel('stage_id', expand=True, comodel_domain=[('dreyes_company_id', '=', self.company.id)])
        counters = {value['id']: value['__count'] for value in values}
        self.assertEqual(len(counters),4)
        self.assertEqual(counters[self._stage('no_profile').id],1)
        self.assertEqual(counters[self._stage('under_review').id],0)
        self.assertEqual(counters[self._stage('pending_approval').id],0)
        self.assertEqual(counters[self._stage('approved').id],0)

    def test_searchpanel_counts_and_combined_stage_segment_price_filters(self):
        other_price = self.pricelist.copy({'name':'Another panel price'})
        other_segment = self.segment.copy({'name':'Another panel segment','pricelist_id':other_price.id})
        buyer = self.env['res.partner'].create({'name':'Another panel buyer'})
        self.env['dreyes.distributor.profile'].create({
            'partner_id':buyer.id,'company_id':self.company.id,'website_id':self.site.id,
            'segment_id':other_segment.id})
        card = self._card()
        card.action_dist_review(); card.action_dist_mark_reviewed(); card.action_dist_approve()
        values = self._panel('dist_pricelist_id', [('stage_id','=',self._stage('approved').id),('dist_segment_id','=',self.segment.id)])
        counts = {v['id']: v['__count'] for v in values}
        self.assertEqual(counts.get(self.pricelist.id),1)
        self.assertEqual(counts.get(other_price.id,0),0)
        segments = self._panel('dist_segment_id', [('dist_pricelist_id','=',other_price.id)])
        self.assertEqual({v['id']:v['__count'] for v in segments}.get(other_segment.id),1)
        self.assertEqual(card.search_count([('dreyes_is_distribution','=',True),
            ('stage_id','=',self._stage('approved').id),('dist_segment_id','=',self.segment.id),
            ('dist_pricelist_id','=',self.pricelist.id)]),1)

    def test_searchpanel_projections_follow_segment_price_and_purchase_changes(self):
        card = self._card()
        self.assertEqual(card.dist_purchase_status,'blocked')
        card.action_dist_review(); card.action_dist_mark_reviewed(); card.action_dist_approve()
        self.assertEqual(card.dist_purchase_status,'enabled')
        self.pricelist.active = False
        self.assertEqual(card.dist_purchase_status,'blocked')
        self.pricelist.active = True
        self.assertEqual(card.dist_purchase_status,'enabled')
        new_price = self.pricelist.copy({'name':'Changed panel price'})
        self.segment.pricelist_id = new_price
        self.assertEqual(card.dist_pricelist_id,new_price)
        counts = {v['id']:v['__count'] for v in self._panel('dist_pricelist_id')}
        self.assertEqual(counts.get(new_price.id),1)

    def test_contact_edit_without_crm_access_updates_region_index_safely(self):
        state = self.env['res.country.state'].search([('country_id','=',self.env.ref('base.us').id),('code','=','NY')],limit=1)
        partner = self.partner.with_user(self.sales).with_context(allowed_company_ids=self.company.ids)
        partner.write({'state_id':state.id})
        self.assertEqual(self._card().dist_state_id,state)
        values = self._panel('dist_state_id')
        self.assertEqual({v['id']:v['__count'] for v in values}.get(state.id),1)
        with self.assertRaises(AccessError):
            self._card().with_user(self.sales).with_context(allowed_company_ids=self.company.ids).read(['dist_pricelist_id'])

    def test_native_window_reload_keeps_company_pipeline_and_customer_scope(self):
        pipeline = self.env.ref('crm.crm_lead_action_pipeline')._get_action_dict()
        self.assertTrue(pipeline['context']['dreyes_distribution_pipeline'])
        self.assertIn(('company_id', '=', self.company.id), pipeline['domain'])
        customers = self.env.ref('dreyes_dist_clients.action_crm_distribution_customers')._get_action_dict()
        self.assertTrue(customers['context']['dreyes_distribution_customer'])
        self.assertIn(('parent_id', '=', False), customers['domain'])
        switched = self.env.ref('dreyes_dist_clients.action_crm_distribution_customers').with_company(self.other)._get_action_dict()
        self.assertEqual(switched['id'], self.env.ref('base.action_partner_form').id)
        self.assertNotIn('dreyes_distribution_customer', switched.get('context', {}))

    def test_portal_creation_and_backfill_are_idempotent(self):
        buyer = self.env['res.partner'].create({'name': 'Portal pipeline buyer'})
        user = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Portal pipeline buyer', 'login': 'portal-pipeline-test', 'partner_id': buyer.id,
            'company_id': self.company.id, 'company_ids': [(6,0,self.company.ids)],
            'group_ids': [(6,0,self.env.ref('base.group_portal').ids)]})
        site = self.site.with_user(user)
        profile = site._dreyes_profile_for_partner(user.partner_id, create=True)
        card = profile.sudo().crm_card_ids
        self.assertEqual(len(card), 1)
        self.assertEqual(card.stage_id.dreyes_state, 'no_profile')
        self.assertEqual(card.company_id, self.company)
        self.assertEqual(site._dreyes_profile_for_partner(user.partner_id, create=True), profile)
        self.env['dreyes.distributor.profile']._backfill_crm_pipeline()
        self.assertEqual(profile.sudo().crm_card_ids, card)

    def test_pipeline_new_creates_customer_profile_and_card_without_accounts_or_email(self):
        users = self.env['res.users'].search_count([])
        mails = self.env['mail.mail'].search_count([])
        card = self._new_model().create({'name': 'New distributor from CRM', 'email_from': 'new-pipeline@example.com'})
        self.assertTrue(card.partner_id.is_company)
        self.assertEqual(card.partner_id.company_id, self.company)
        self.assertEqual(card.dreyes_profile_id.state, 'no_profile')
        self.assertFalse(card.dist_can_purchase)
        self.assertEqual(card.dreyes_profile_id.partner_id, card.partner_id)
        self.assertEqual(card.dreyes_profile_id.website_id, self.site)
        self.assertEqual(users, self.env['res.users'].search_count([]))
        self.assertEqual(mails, self.env['mail.mail'].search_count([]))

    def test_customers_new_creates_one_primary_customer_and_ignores_child_addresses(self):
        Partner = self.env['res.partner'].with_user(self.reviewer).with_context(dreyes_distribution_customer=True)
        partner = Partner.create({'name': 'Native Customers new', 'is_company': True, 'company_id': self.company.id})
        profile = partner.distribution_profile_id
        self.assertTrue(profile)
        self.assertEqual(len(profile.crm_card_ids), 1)
        child = Partner.create({'name': 'Shipping', 'parent_id': partner.id, 'type': 'delivery', 'is_company': False})
        self.assertEqual(child.distribution_profile_id, profile)
        self.assertFalse(child.distribution_profile_ids)

    def test_dragging_runs_review_checks_and_suspends_purchase(self):
        card = self._card()
        with self.assertRaises(UserError):
            card.with_context(dreyes_skip_sync=True).write({'stage_id': self._stage('approved').id})
        self.assertEqual(self.profile.state, 'no_profile')
        for state in ['under_review','pending_approval','approved']:
            card.write({'stage_id': self._stage(state).id})
            self.assertEqual(self.profile.state, state)
            self.assertEqual(card.stage_id.dreyes_state, state)
        self.assertTrue(card.dist_can_purchase)
        card.write({'stage_id': self._stage('under_review').id})
        self.assertFalse(card.dist_can_purchase)
        self.assertFalse(self.profile.approved_at)

    def test_missing_documents_cannot_be_bypassed_with_stage_or_direct_state(self):
        self.profile.ein = False
        card = self._card()
        card.write({'stage_id': self._stage('under_review').id})
        with self.assertRaises(UserError):
            card.write({'stage_id': self._stage('pending_approval').id})
        with self.assertRaises(AccessError):
            card.write({'dist_state':'approved'})
        with self.assertRaises(UserError):
            self._new_model().create({'name':'Invalid stage', 'stage_id':self._stage('approved').id})
        self.assertEqual(self.profile.state, 'under_review')

    def test_native_form_saves_edited_data_before_validating_new_stage(self):
        self.profile.ein = False
        card = self._card()
        card.action_dist_review()
        card.write({'dist_ein': '123456789', 'stage_id': self._stage('pending_approval').id})
        self.assertEqual(self.profile.ein, '123456789')
        self.assertEqual(self.profile.state, 'pending_approval')
        self.assertEqual(card.stage_id.dreyes_state, 'pending_approval')

    def test_profile_changes_and_segment_demotion_update_the_pipeline(self):
        self.profile.action_send_to_review()
        self.profile.action_mark_reviewed()
        self.profile.action_approve()
        self.assertEqual(self._card().stage_id.dreyes_state, 'approved')
        self.profile.legal_business_name = 'Updated legal name'
        self.assertEqual(self._card().name, 'Updated legal name')
        segment = self.segment.copy({'name':'Another segment'})
        self.profile.segment_id = segment
        self.assertEqual(self.profile.state,'pending_approval')
        self.assertEqual(self._card().stage_id.dreyes_state,'pending_approval')
        self.assertFalse(self._card().dist_can_purchase)

    def test_replacing_approved_permit_moves_card_back_to_review(self):
        card = self._card()
        card.action_dist_review(); card.action_dist_mark_reviewed(); card.action_dist_approve()
        before = self.profile.current_permit_id
        action = card.action_dist_upload()
        wizard = card.env['dreyes.distributor.permit.upload'].create({
            'profile_id':action['context']['default_profile_id'], 'filename':'new.pdf',
            'file':base64.b64encode(b'%PDF-1.4 new')})
        wizard.action_upload()
        self.assertEqual(card.stage_id.dreyes_state,'under_review')
        self.assertFalse(card.dist_can_purchase)
        self.assertIn(before, card.dist_permit_ids)

    def test_historical_approval_requires_explicit_action_and_updates_stage(self):
        self.profile.sudo().write({'ein':False,'historical_import_source':'pipeline-test',
                                  'historical_approval_reason':'Authorized historical migration'})
        for name,record in [('company',self.company),('website',self.site),('profile_pipeline_test',self.profile)]:
            modeldata=self.env['ir.model.data'].search([('module','=','dreyes_distribution_import'),('name','=',name)])
            vals={'module':'dreyes_distribution_import','name':name,'model':record._name,'res_id':record.id,'noupdate':True}
            modeldata.write(vals) if modeldata else self.env['ir.model.data'].create(vals)
        self._card().action_dist_historical()
        self.assertEqual(self._card().stage_id.dreyes_state,'approved')
        self.assertTrue(self._card().dist_can_purchase)
        self.assertFalse(self.profile.ein)

    def test_multiple_sites_require_an_explicit_selection(self):
        second=self.env['website'].create({'name':'Second pipeline site','company_id':self.company.id,'signup_form_type':'extended'})
        with self.assertRaises(UserError):
            self._new_model().create({'name':'Missing site'})
        card=self._new_model().create({'name':'Chosen site','dreyes_website_id':second.id})
        self.assertEqual(card.dreyes_profile_id.website_id,second)
        Partner=self.env['res.partner'].with_user(self.reviewer).with_context(dreyes_distribution_customer=True)
        with self.assertRaises(UserError):
            Partner.create({'name':'Missing Customers site'})
        partner=Partner.create({'name':'Chosen Customers site','dreyes_registration_website_id':second.id})
        self.assertEqual(partner.distribution_profile_id.website_id,second)

    def test_no_duplicate_customer_card_or_identity_reassignment(self):
        card=self._card()
        with self.assertRaises(UserError):
            self._new_model().create({'name':'Duplicate','partner_id':self.partner.id})
        with self.assertRaises(UserError):
            card.write({'dreyes_is_distribution':False})
        with self.assertRaises(UserError):
            card.copy()
        with self.assertRaises(UserError):
            card.unlink()
        with self.assertRaises(UserError):
            card.write({'active':False})
        with self.assertRaises(AccessError):
            self.env['crm.lead'].create({'name':'Forged link','dreyes_profile_id':self.profile.id})

    def test_regular_crm_in_other_companies_is_unchanged(self):
        action=self.env['crm.team'].with_company(self.other).action_your_pipeline()
        self.assertNotIn('dreyes_distribution_pipeline',action.get('context',{}))
        self.assertFalse(self.env['res.partner'].with_company(self.other).action_dreyes_crm_customers().get('domain'))
        stages=self.env['crm.lead'].with_company(self.other)._read_group_stage_ids(self.env['crm.stage'],[])
        self.assertFalse(stages.filtered('dreyes_company_id'))
        lead=self.env['crm.lead'].with_company(self.other).create({'name':'Regular sales opportunity'})
        self.assertFalse(lead.dreyes_is_distribution)
        self.assertFalse(lead.dreyes_profile_id)

    def test_only_reviewers_can_see_and_process_distribution_cards(self):
        card=self.profile.crm_card_ids
        self.assertTrue(card.with_user(self.reviewer).has_access('read'))
        ordinary=self.env['crm.lead'].create({'name':'Ordinary private opportunity','company_id':self.company.id})
        self.assertFalse(ordinary.with_user(self.reviewer).has_access('read'))
        salesman=card.with_user(self.sales).with_context(allowed_company_ids=self.company.ids)
        self.assertFalse(salesman.has_access('read'))
        with self.assertRaises(AccessError):
            salesman.action_dist_review()
        with self.assertRaises(AccessError):
            self.env['crm.team'].with_user(self.sales).with_context(allowed_company_ids=self.company.ids).action_your_pipeline()

    def test_native_card_views_resolve_for_reviewer_without_sensitive_fields_for_sales(self):
        view=self.env.ref('crm.crm_lead_view_form')
        reviewer=self._card().get_view(view.id,'form')
        self.assertIn('dreyes_distribution_pipeline',reviewer['arch'])
        normal=self.env['crm.lead'].with_user(self.sales).with_context(allowed_company_ids=self.company.ids)
        sales_view=normal.get_view(view.id,'form')
        self.assertNotIn('name="dist_ein"',sales_view['arch'])
        pipeline=self.env['crm.team'].with_user(self.reviewer).action_your_pipeline()
        self._card().get_views(pipeline['views'],options={'action_id':pipeline['id']})

    def test_cleanup_removes_profiles_and_cards_of_internal_users(self):
        Profile = self.env['dreyes.distributor.profile']
        Users = self.env['res.users'].with_context(no_reset_password=True)
        portal = self.env.ref('base.group_portal')
        # A legacy profile created while the user was still a portal user, then promoted to employee.
        employee = Users.create({
            'name': 'Legacy internal distributor', 'login': 'pipeline-internal-legacy', 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)], 'group_ids': [(6, 0, portal.ids)]})
        legacy = Profile.create({'partner_id': employee.partner_id.id, 'company_id': self.company.id,
                                 'website_id': self.site.id, 'segment_id': self.segment.id})
        employee.group_ids = [(6, 0, self.env.ref('base.group_user').ids)]
        self.assertFalse(employee.share)
        attachment = self.env['ir.attachment'].create({'name': 'legacy.pdf', 'datas': base64.b64encode(b'%PDF-1.4 x'),
                                                       'res_model': legacy._name, 'res_id': legacy.id})
        legacy.current_permit_id = self.env['dreyes.distributor.permit'].create({
            'profile_id': legacy.id, 'attachment_id': attachment.id, 'filename': 'legacy.pdf'})
        card = legacy.crm_card_ids
        self.assertEqual(len(card), 1)
        legacy_partner = employee.partner_id.with_company(self.company)
        legacy_partner.property_product_pricelist = self.pricelist
        # A real customer company with an employee among its contacts keeps everything,
        # including a pricelist set by hand.
        manual = self.env['product.pricelist'].create({'name': 'Manual prices', 'company_id': self.company.id})
        self.partner.with_company(self.company).property_product_pricelist = manual
        staff = Users.create({
            'name': 'Employee at customer', 'login': 'pipeline-staff-at-customer', 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)], 'group_ids': [(6, 0, self.env.ref('base.group_user').ids)]})
        staff.partner_id.parent_id = self.partner
        portal_card = self.profile.crm_card_ids

        with self.assertRaises(AccessError):
            Profile.with_user(self.reviewer)._dreyes_remove_internal_user_profiles()
        removed = Profile._dreyes_remove_internal_user_profiles()

        self.assertEqual(removed.ids, legacy.ids)
        self.assertFalse(legacy.exists())
        self.assertFalse(card.exists())
        self.assertFalse(attachment.exists())
        self.assertFalse(legacy_partner.specific_property_product_pricelist)
        self.assertTrue(self.profile.exists())
        self.assertTrue(portal_card.exists())
        self.assertEqual(self.partner.with_company(self.company).specific_property_product_pricelist, manual)
        self.assertFalse(Profile._dreyes_remove_internal_user_profiles())

    def _portal_user(self, login, email):
        return self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Portal ' + login, 'login': login, 'email': email, 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)], 'group_ids': [(6, 0, self.env.ref('base.group_portal').ids)]})

    def test_pipeline_new_reuses_the_contact_registered_on_the_portal(self):
        portal = self._portal_user('portal-signup-dup', 'Signup.Dup@Example.com')
        Partner = self.env['res.partner']
        self.assertEqual(Partner.search_count([('email_normalized', '=', 'signup.dup@example.com')]), 1)
        card = self._new_model().create({'name': 'Signup Dup LLC', 'email_from': ' SIGNUP.dup@example.com '})
        # The registered person becomes the contact of the new customer company.
        self.assertTrue(card.partner_id.is_company)
        self.assertEqual(card.partner_id.name, 'Signup Dup LLC')
        self.assertEqual(portal.partner_id.parent_id, card.partner_id)
        self.assertEqual(card.dreyes_profile_id.partner_id, card.partner_id)
        self.assertEqual(len(Partner.search([('email_normalized', '=', 'signup.dup@example.com')]).commercial_partner_id), 1)
        self.assertEqual(card.dist_portal_state, 'invited')
        self.assertIn('Se usó el contacto existente', card.message_ids[0].body)
        # The portal user now finds the profile created from the CRM instead of a second one.
        self.assertEqual(self.site.with_user(portal)._dreyes_current_profile(create=True), card.dreyes_profile_id)
        with self.assertRaisesRegex(UserError, 'ya tiene un expediente'):
            self._new_model().create({'name': 'Signup Dup again', 'email_from': 'signup.dup@example.com'})

    def test_backend_creation_blocks_customers_that_already_exist(self):
        Partner = self.env['res.partner']
        before = Partner.search_count([])
        with self.assertRaisesRegex(UserError, 'ya tiene un expediente'):
            self._new_model().create({'name': 'Pipeline buyer again', 'email_from': 'PIPELINE@example.com'})
        Partner.create({'name': 'Twin A', 'email': 'twin@example.com', 'company_id': self.company.id})
        Partner.create({'name': 'Twin B', 'email': 'twin@example.com'})
        with self.assertRaisesRegex(UserError, 'Varios contactos'):
            self._new_model().create({'name': 'Twin', 'email_from': 'twin@example.com'})
        Partner.create({'name': 'Other company twin', 'email': 'elsewhere@example.com', 'company_id': self.other.id})
        card = self._new_model().create({'name': 'Elsewhere LLC', 'email_from': 'elsewhere@example.com'})
        self.assertEqual(card.partner_id.company_id, self.company)
        self.assertEqual(card.partner_id.name, 'Elsewhere LLC')

        Customers = Partner.with_user(self.reviewer).with_context(dreyes_distribution_customer=True)
        lonely = Partner.create({'name': 'Lonely contact', 'email': 'lonely@example.com', 'company_id': self.company.id})
        with self.assertRaisesRegex(UserError, 'Lonely contact'):
            Customers.create({'name': 'Lonely LLC', 'is_company': True, 'email': 'Lonely@example.com'})
        with self.assertRaisesRegex(UserError, 'ya tiene un expediente'):
            Customers.create({'name': 'Pipeline copy', 'is_company': True, 'email': 'pipeline@example.com'})
        self.assertFalse(lonely.sudo().distribution_profile_ids)
        self.assertEqual(Partner.search_count([]), before + 5)
        child = Customers.create({'name': 'Same email child', 'parent_id': self.partner.id, 'email': 'pipeline@example.com'})
        self.assertEqual(child.commercial_partner_id, self.partner)

    def test_reviewer_invites_backend_customer_to_the_portal(self):
        customer = self.partner.with_user(self.reviewer).with_company(self.company)
        card = self._card()
        self.assertEqual(customer.distribution_portal_state, 'none')
        self.assertEqual(card.dist_portal_state, 'none')
        self.assertFalse(self.reviewer.has_group('base.group_partner_manager'))
        with self.assertRaises(AccessError):
            self.partner.with_user(self.sales).with_company(self.company).action_distribution_portal_invite()

        card.action_dist_portal_invite()
        user = self.partner._dreyes_portal_users()
        self.assertEqual(len(user), 1)
        self.assertTrue(user._is_portal())
        self.assertEqual(user.login, 'pipeline@example.com')
        # The access belongs to a person of the company, named after its contact.
        self.assertEqual(user.partner_id.parent_id, self.partner)
        self.assertEqual(user.partner_id.name, 'Ana Buyer')
        self.assertFalse(self.partner.with_context(active_test=False).user_ids)
        customer.invalidate_recordset()
        self.assertEqual(customer.distribution_portal_state, 'invited')
        self.assertIn('Acceso al portal concedido', self.profile.message_ids[0].body)
        self.assertEqual(self.profile.message_ids[0].author_id, self.reviewer.partner_id)
        # The invited user lands on the existing profile; no second one is created.
        self.assertEqual(self.site.with_user(user)._dreyes_current_profile(create=True), self.profile)

        customer.action_distribution_portal_invite()
        self.assertEqual(self.partner._dreyes_portal_users(), user)
        self.assertIn('reenviada', self.profile.message_ids[0].body)

        self.env['res.users.log'].with_user(user).sudo().create({})
        customer.invalidate_recordset()
        self.assertEqual(customer.distribution_portal_state, 'active')
        with self.assertRaisesRegex(UserError, 'ya accede al portal'):
            customer.action_distribution_portal_invite()

    def test_portal_invitation_requires_a_free_valid_email(self):
        site_card = self._new_model().create({'name': 'No email LLC'})
        with self.assertRaisesRegex(UserError, 'email válido'):
            site_card.action_dist_portal_invite()
        self._portal_user('taken@example.com', 'someone-else@example.com')
        site_card.partner_id.email = 'taken@example.com'
        with self.assertRaisesRegex(UserError, 'Ya existe un usuario'):
            site_card.action_dist_portal_invite()

    def test_backend_creation_ignores_employees_and_blocks_contacts_of_other_companies(self):
        employee = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Staff member', 'login': 'staff-dup-test', 'email': 'staff@example.com', 'company_id': self.company.id,
            'company_ids': [(6, 0, self.company.ids)], 'group_ids': [(6, 0, self.env.ref('base.group_user').ids)]})
        card = self._new_model().create({'name': 'Staff side business', 'email_from': 'staff@example.com'})
        self.assertNotEqual(card.partner_id, employee.partner_id)
        self.assertTrue(card.partner_id.is_company)
        self.assertFalse(employee.partner_id.sudo().distribution_profile_ids)

        vendor = self.env['res.partner'].create({'name': 'Proveedor SA', 'is_company': True, 'company_id': self.company.id})
        self.env['res.partner'].create({'name': 'Juan Proveedor', 'parent_id': vendor.id, 'email': 'juan@proveedor.example'})
        with self.assertRaisesRegex(UserError, 'contacto de Proveedor SA'):
            self._new_model().create({'name': 'Tienda López', 'email_from': 'juan@proveedor.example'})
        Customers = self.env['res.partner'].with_user(self.reviewer).with_context(dreyes_distribution_customer=True)
        with self.assertRaisesRegex(UserError, 'contacto de Proveedor SA'):
            Customers.create({'name': 'Tienda López', 'is_company': True, 'email': 'juan@proveedor.example'})
        self.assertFalse(vendor.sudo().distribution_profile_ids)

    def test_revoked_portal_access_is_not_restored_by_reviewers(self):
        customer = self.partner.with_user(self.reviewer).with_company(self.company)
        customer.action_distribution_portal_invite()
        user = self.partner._dreyes_portal_users()
        user.active = False
        customer.invalidate_recordset()
        self.assertEqual(customer.distribution_portal_state, 'revoked')
        self.assertEqual(self._card().dist_portal_state, 'revoked')
        with self.assertRaisesRegex(UserError, 'fue revocado'):
            customer.action_distribution_portal_invite()
        self.assertFalse(user.active)

    def test_reviewer_actions_that_drop_approval_withdraw_the_segment_pricelist(self):
        partner = self.partner.with_company(self.company)
        card = self._card()

        def upload_permit():
            action = card.action_dist_upload()
            card.env['dreyes.distributor.permit.upload'].create({
                'profile_id': action['context']['default_profile_id'], 'filename': 'new.pdf',
                'file': base64.b64encode(b'%PDF-1.4 new')}).action_upload()

        for name, lose_approval in (('reset', card.action_dist_reset), ('review', card.action_dist_review),
                                    ('permit', upload_permit)):
            with self.subTest(name):
                if self.profile.state != 'under_review':
                    card.action_dist_review()
                card.action_dist_mark_reviewed(); card.action_dist_approve()
                self.assertEqual(partner.specific_property_product_pricelist, self.pricelist)
                lose_approval()
                self.assertNotEqual(self.profile.state, 'approved')
                self.assertFalse(partner.specific_property_product_pricelist)

    def test_notices_are_logged_on_the_card_and_the_review_goes_to_the_salesperson(self):
        owner = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Pipeline owner', 'login': 'pipeline-owner-test', 'company_id': self.company.id,
            'company_ids': [(6, 0, [self.company.id])],
            'group_ids': [(6, 0, self.env.ref('dreyes_dist.group_distribution_reviewer').ids)]})
        card = self._card()
        self.assertEqual(len(card), 1)
        card.team_id.sudo().member_ids = [(4, owner.id)]
        card.user_id = owner
        card = card.sudo()
        activity_type = self.env.ref('dreyes_dist.mail_activity_type_profile_review')
        reviews = lambda record: self.env['mail.activity'].search([
            ('res_model', '=', record._name), ('res_id', '=', record.id), ('activity_type_id', '=', activity_type.id)])
        mails = self.env['mail.mail'].search([])
        self.profile.notify_reviewers('dreyes_dist.mail_template_review_submitted')
        log = card.message_ids[:1]
        self.assertIn('Perfil de distribuidor enviado a revisión', log.body)
        self.assertIn('Pipeline buyer LLC', log.body)
        self.assertFalse(log.notified_partner_ids)
        self.assertEqual(reviews(card).user_id, owner)
        self.assertFalse(reviews(self.profile))
        self.profile.notify_reviewers('dreyes_dist.mail_template_review_updated')
        self.assertEqual(len(reviews(card)), 1)
        self.profile.state = 'no_profile'
        self.assertFalse(reviews(card))
        # Only the reviewers who chose email notifications get one; the card log sends nothing.
        sent = (self.env['mail.mail'].search([]) - mails).recipient_ids
        self.assertTrue(sent)
        self.assertLessEqual(sent, self.profile._reviewer_partners())

    def test_review_skips_a_salesperson_who_is_not_a_reviewer(self):
        card = self._card()
        card.team_id.sudo().member_ids = [(4, self.sales.id)]
        card.user_id = self.sales
        self.company.dreyes_default_reviewer_id = self.reviewer
        activity_type = self.env.ref('dreyes_dist.mail_activity_type_profile_review')
        self.profile.notify_reviewers('dreyes_dist.mail_template_review_submitted')
        review = self.env['mail.activity'].search([
            ('res_model', '=', 'crm.lead'), ('res_id', '=', card.id), ('activity_type_id', '=', activity_type.id)])
        self.assertEqual(review.user_id, self.reviewer)

    def test_card_contact_names_live_on_a_person_of_the_company(self):
        card = self._new_model().create({'name': 'Names LLC', 'email_from': 'names-llc@example.com'})
        company = card.partner_id
        self.assertFalse(company.child_ids)
        card.write({'dist_first_name': 'Nora', 'dist_last_name': 'Names'})
        contact = company.child_ids
        self.assertEqual(len(contact), 1)
        self.assertEqual((contact.name, contact.first_name, contact.last_name, contact.email),
                         ('Nora Names', 'Nora', 'Names', 'names-llc@example.com'))
        self.assertFalse(company.first_name)
        card.write({'dist_first_name': 'Norma'})
        self.assertEqual(company.child_ids, contact)
        self.assertEqual(contact.name, 'Norma Names')
        partner = company.with_user(self.reviewer).with_company(self.company)
        self.assertEqual(partner.distribution_contact_first_name, 'Norma')
        card.action_dist_portal_invite()
        self.assertEqual(company._dreyes_portal_users().partner_id, contact)
