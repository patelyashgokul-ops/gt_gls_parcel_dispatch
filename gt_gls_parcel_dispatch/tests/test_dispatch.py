from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import AccessError, ValidationError, UserError
from odoo.tests import tagged

from ..services import api_base as api
from ..services.exceptions import UnsupportedCapability
from .common import DispatchCase


@tagged('post_install', '-at_install')
class TestDispatch(DispatchCase):
    def test_07_11_17_19_single(self):
        picking = self.delivery()
        shipment = self.prepare(picking)
        self.assertEqual(shipment.preparation_state, 'draft')
        self.assertEqual(shipment.parcel_ids.source_package_id, picking.move_line_ids.result_package_id)
        self.assertEqual(shipment.parcel_ids.weight_kg, 1.5)
        self.assertEqual(self.prepare(picking), shipment)
        self.assertEqual(picking.gls_shipment_count, 1)
        shipment.action_ready()
        self.assertEqual(shipment.derived_shipment_state, 'ready')
        self.assertEqual(shipment.parcel_ids.booking_state, 'ready')
        with self.assertRaises(ValidationError):
            shipment.parcel_ids.write({'weight_kg': 2})

    def test_01_35_registry(self):
        self.assertTrue(self.env.ref('gt_gls_parcel_dispatch.menu_shipment').action)
        for name in ('account', 'parcel', 'shipment', 'tracking.event', 'operation'):
            self.env['gt.gls.' + name].with_user(self.manager).get_view(view_type='form')

    def test_02_03_04_05_06_accounts(self):
        accounts = self.env['gt.gls.account'].with_user(self.manager)
        account = accounts.create(self.vals)
        self.assertEqual(account.environment, 'test')
        self.assertEqual(account.configuration_state, 'valid')
        for invalid in [{'connect_timeout': 0}, {'read_timeout': 121}, {'origin_country_id': self.env.ref('base.fr').id},
                        {'warehouse_id': self.accounts[self.b].warehouse_id.id},
                        {'shipment_endpoint': 'http://fixture.invalid.gls-group.eu/synthetic'},
                        {'tracking_endpoint': 'https://user@example.invalid'}, {'shipment_endpoint': 'https://127.0.0.1'},
                        {'shipment_endpoint': 'https://other.gls-group.eu/path'}]:
            with self.subTest(invalid=invalid), self.assertRaises((UserError, AccessError)), self.env.cr.savepoint():
                accounts.create(dict(self.vals, **invalid))
        with self.assertRaises(ValueError), self.env.cr.savepoint():
            accounts.create(dict(self.vals, api_profile='unsupported'))

    def test_08_09_10_invalid_pickings(self):
        for kind in ('in', 'int', 'out'):
            picking = self.delivery(kind=kind)
            if kind == 'out':
                picking.sudo().action_cancel()
            with self.assertRaises(ValidationError):
                picking.action_prepare_gls()

    def test_12_34_three(self):
        picking = self.delivery(3)
        shipment = self.prepare(picking)
        self.assertEqual(shipment.parcel_count, 3)
        self.assertEqual(shipment.active_parcel_count, 3)
        self.assertEqual(shipment.total_weight_kg, 7.5)
        self.assertEqual(shipment.parcel_ids.source_package_id, picking.move_line_ids.result_package_id)
        self.assertEqual(len(set(shipment.parcel_ids.mapped('name'))), 3)
        self.assertFalse(shipment.exception_parcel_count + shipment.pending_cancellation_count + shipment.cancelled_parcel_count)
        shipment.action_ready()
        self.assertEqual(picking.gls_parcel_count, 3)

    def test_13_16_unpacked(self):
        shipment = self.prepare(self.delivery(0, True))
        parcel = shipment.parcel_ids
        self.assertEqual(len(parcel), 1)
        self.assertFalse(parcel.source_package_id)
        with self.assertRaises(ValidationError):
            shipment.action_ready()
        for weight in (0, -1, float('inf'), -float('inf'), float('nan')):
            with self.assertRaises(ValidationError):
                parcel.write({'weight_kg': weight})
        shipment.write({'parcel_ids': [Command.update(parcel.id, {'weight_kg': 2.25})]})
        shipment.action_ready()
        self.assertEqual(shipment.total_weight_kg, 2.25)

    def test_14_mixed(self):
        shipment = self.prepare(self.delivery(1, True))
        with self.assertRaisesRegex(ValidationError, 'Unpacked'):
            shipment.action_ready()

    def test_15_postcode(self):
        self.customer.zip = False
        shipment = self.prepare(self.delivery())
        with self.assertRaisesRegex(ValidationError, 'postal code'):
            shipment.action_ready()

    def test_20_stale(self):
        picking = self.delivery()
        shipment = self.prepare(picking)
        self.customer.street = 'Changed'
        with self.assertRaisesRegex(ValidationError, 'outdated'):
            shipment.action_ready()
        refreshed = shipment.browse(shipment.action_refresh()['res_id'])
        self.assertFalse(shipment.current_candidate)
        self.assertEqual(refreshed.recipient_street, 'Changed')
        picking.sudo().move_line_ids.quantity = 2
        with self.assertRaisesRegex(ValidationError, 'outdated'):
            refreshed.action_ready()
