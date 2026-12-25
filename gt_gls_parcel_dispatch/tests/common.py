import os
from unittest.mock import patch

from odoo import Command
from odoo.tests.common import TransactionCase, new_test_user

from ..models.account import OPERATOR, MANAGER

URLS = {'GT_GLS_DE_TEST_SHIPMENT_URL': 'https://fixture.invalid.gls-group.eu/synthetic',
        'GT_GLS_DE_TEST_TRACKING_URL': 'https://fixture.invalid.gls-group.eu/synthetictrack'}


def make_delivery(env, account, carrier, customer, product, count=1, loose=False, kind='out'):
    warehouse = account.warehouse_id
    picking_type = warehouse[kind + '_type_id']
    picking = env['stock.picking'].with_company(account.company_id).create({
        'picking_type_id': picking_type.id, 'partner_id': customer.id, 'carrier_id': carrier.id,
        'location_id': picking_type.default_location_src_id.id or warehouse.lot_stock_id.id,
        'location_dest_id': picking_type.default_location_dest_id.id or warehouse.lot_stock_id.id,
    })
    values = dict(picking_id=picking.id, product_id=product.id, uom_id=product.uom_id.id,
                  location_id=picking.location_id.id, location_dest_id=picking.location_dest_id.id,
                  company_id=account.company_id.id)
    move = env['stock.move'].with_company(account.company_id).create(dict(values, product_uom_qty=count + int(loose)))
    for i in range(count + int(loose)):
        package = env['stock.package'].create({'shipping_weight': i + 1.5}) if i < count else False
        env['stock.move.line'].with_company(account.company_id).create(
            dict(values, move_id=move.id, quantity=1, result_package_id=package and package.id))
    return picking


class DispatchCase(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(patch.dict(os.environ, URLS))
        env = cls.env
        cls.a = env.company
        cls.b = env['res.company'].create({'name': 'Dispatch Test B', 'country_id': env.ref('base.de').id})
        cls.address = dict(street='Testweg 1', city='Berlin', zip='10115', country_id=env.ref('base.de').id)
        cls.customer = env['res.partner'].create(dict(cls.address, name='Test Recipient'))
        cls.product = env['product.product'].create(dict(name='Box', weight=1))

        cls.accounts, cls.carriers = {}, {}
        for company in (cls.a, cls.b):
            service = env['product.product'].with_company(company).create(dict(name='Transport', type='service', company_id=company.id))
            warehouse = env['stock.warehouse'].search([('company_id', '=', company.id)], limit=1)
            warehouse.partner_id.write(cls.address)
            vals = dict(name='Test GLS', company_id=company.id, warehouse_id=warehouse.id,
                        shipper_contact_id='SYNTHETIC', shipment_endpoint=URLS['GT_GLS_DE_TEST_SHIPMENT_URL'],
                        tracking_endpoint=URLS['GT_GLS_DE_TEST_TRACKING_URL'],
                        allowed_destination_country_ids=[Command.set([env.ref('base.de').id])])
            cls.accounts[company] = env['gt.gls.account'].with_company(company).create(vals)
            cls.carriers[company] = env['delivery.carrier'].with_company(company).create(
                dict(name='Local delivery', delivery_type='fixed', product_id=service.id,
                     company_id=company.id, gls_account_id=cls.accounts[company].id))
            if company == cls.a:
                cls.vals = vals

        def user(login, group, companies):
            return new_test_user(env, login=login, groups=group, company_id=companies[0].id,
                                 company_ids=[Command.set([c.id for c in companies])])

        cls.operator = user('dispatch_a', OPERATOR, [cls.a])
        cls.manager = user('manager_a', MANAGER, [cls.a])
        cls.other = user('dispatch_b', OPERATOR, [cls.b])
        cls.multi = user('manager_ab', MANAGER, [cls.a, cls.b])

    def delivery(self, count=1, loose=False, kind='out', company=None):
        company = company or self.a
        return make_delivery(self.env, self.accounts[company], self.carriers[company], self.customer,
                             self.product, count, loose, kind).with_user(
                                 self.operator if company == self.a else self.other).with_context(
                                     allowed_company_ids=[company.id])

    def prepare(self, delivery):
        return delivery.env['gt.gls.shipment'].browse(delivery.action_prepare_gls()['res_id'])

