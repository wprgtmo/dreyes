from types import SimpleNamespace
from unittest.mock import patch

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.dreyes_client.controllers.main import DreyesClientPortal
from odoo.tests import tagged


@tagged('post_install', '-at_install')
class TestHomeTotals(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.website = cls.env['website'].create({'name': 'Totals site', 'company_id': cls.company.id})
        cls.customer = cls.env['res.partner'].create({'name': 'Totals customer', 'is_company': True})
        cls.buyer = cls.env['res.partner'].create({'name': 'Totals buyer', 'parent_id': cls.customer.id})
        cls.user = cls.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Totals portal', 'login': 'totals-portal@example.test', 'partner_id': cls.buyer.id,
            'company_id': cls.company.id, 'company_ids': [(6, 0, cls.company.ids)],
            'group_ids': [(6, 0, cls.env.ref('base.group_portal').ids)]})
        cls.product = cls.env['product.product'].create({'name': 'Totals product', 'list_price': 100.0, 'taxes_id': [(5, 0, 0)]})
        cls.eur = cls.setup_other_currency('EUR')  # 1 USD = 2 EUR since 2017

    def _order(self, state='sale', price=100.0, company=None, **vals):
        company = company or self.company
        order = self.env['sale.order'].sudo().with_company(company).create(dict({
            'partner_id': self.buyer.id, 'company_id': company.id,
            'order_line': [(0, 0, {'product_id': self.product.id, 'product_uom_qty': 1, 'price_unit': price, 'tax_ids': [(5, 0, 0)]})],
        }, **vals))
        self.assertEqual(order.amount_total, price)
        if state != 'draft':
            order.write({'state': state})
        return order

    def _invoice(self, move_type='out_invoice', amount=100.0, post=True):
        move = self.init_invoice(move_type, partner=self.buyer, amounts=[amount], taxes=[], post=post)
        self.assertEqual(move.amount_total, amount)
        return move

    def _values(self):
        env = self.env(user=self.user)
        fake = SimpleNamespace(env=env, website=self.website.with_env(env))
        with patch('odoo.addons.dreyes_client.controllers.main.request', fake):
            return DreyesClientPortal()._prepare_home_portal_values([])

    def test_totals_use_every_confirmed_record_of_the_site_company(self):
        confirmed = [self._order() for _i in range(4)]
        eur_pricelist = self.env['product.pricelist'].sudo().create({'name': 'EUR', 'currency_id': self.eur.id, 'company_id': self.company.id})
        confirmed.append(self._order(price=200.0, pricelist_id=eur_pricelist.id))   # 100 USD
        cart = self._order(state='draft', price=1000.0)  # draft quotation or cart
        quote = self._order(state='sent', price=500.0)
        self._order(state='cancel', price=700.0)
        other = self.env['res.company'].sudo().create({'name': 'Other totals company', 'currency_id': self.company.currency_id.id})
        self._order(price=900.0, company=other)

        invoices = [self._invoice() for _i in range(4)]
        self._invoice('out_refund', 50.0)
        draft_invoice = self._invoice(amount=999.0, post=False)

        values = self._values()
        currency = self.company.currency_id
        self.assertEqual(values['dreyes_client_total_sales_text'], DreyesClientPortal()._format_currency(currency, 500.0))
        self.assertEqual(values['dreyes_client_total_due_text'], DreyesClientPortal()._format_currency(currency, 350.0))
        recent_orders = values['dreyes_client_recent_orders']
        self.assertEqual(len(recent_orders), 3)
        self.assertNotIn(cart, recent_orders)
        self.assertTrue(set(recent_orders.mapped('state')) <= {'sent', 'sale'})
        self.assertIn(quote, recent_orders)
        recent_invoices = values['dreyes_client_recent_invoices']
        self.assertEqual(len(recent_invoices), 3)
        self.assertNotIn(draft_invoice, recent_invoices)
        self.assertEqual(set(recent_invoices.mapped('state')), {'posted'})
        self.assertEqual(len(confirmed) + len(invoices), 9)

    def test_paid_invoices_do_not_count_as_due(self):
        invoice = self._invoice(amount=300.0)
        self.env['account.payment.register'].with_context(active_model='account.move', active_ids=invoice.ids).create({
            'amount': 120.0}).action_create_payments()
        self.assertEqual(self._values()['dreyes_client_total_due_text'],
                         DreyesClientPortal()._format_currency(self.company.currency_id, 180.0))
