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

    def test_21_reference(self):
        secret = self.env['gt.gls.account.secret'].with_user(self.manager).create({
            'account_id': self.accounts[self.a].id, 'reference': 'GT_GLS_SECRET_FIXTURE'})
        secret.write({'reference': 'GT_GLS_SECRET_ROTATED'})
        with self.assertRaises(AccessError):
            secret.with_user(self.operator).read(['reference'])
        with self.assertRaises(AccessError):
            self.accounts[self.a].with_user(self.operator).read(['secret_ids'])
        with self.assertRaises(AccessError):
            self.accounts[self.a].with_user(self.operator).write({'active': False})

    def test_22_23_protection(self):
        picking = self.delivery().with_context(default_remote_track_id='fake', default_booking_state='booked')
        shipment = self.prepare(picking)
        parcel = shipment.parcel_ids
        self.assertFalse(parcel.remote_track_id)
        self.assertEqual(parcel.booking_state, 'draft')
        for record, vals in [(parcel, {'remote_track_id': 'fake'}), (parcel, {'booking_state': 'booked'}),
                             (parcel, {'cancellation_state': 'confirmed'}), (shipment, {'preparation_state': 'ready'}),
                             (shipment, {'parcel_ids': [Command.unlink(parcel.id)]})]:
            with self.assertRaises(AccessError):
                record.with_context(gls_internal=True).write(vals)
        with self.assertRaises(AccessError):
            parcel.create({'remote_track_id': 'fake', 'shipment_id': shipment.id})
        with self.assertRaises(AccessError):
            parcel.event_ids.create({'provider_status': 'fake'})
        with self.assertRaises(AccessError):
            shipment.unlink()
        event = self.env['gt.gls.tracking.event']._append_event(parcel.sudo(), 'NEW', fields.Datetime.now())
        self.assertEqual(event.normalized_status, 'unrecognized')
        with self.assertRaises(AccessError):
            event.with_user(self.manager).write({'provider_status': 'edited'})

    def test_24_audit(self):
        shipment = self.prepare(self.delivery())
        op = self.env['gt.gls.operation']._insert(dict(operation_type='create', account_id=shipment.account_id.id,
            environment='test', shipment_id=shipment.id, request_fingerprint='a' * 64))
        self.assertEqual(op.with_user(self.manager).read(['operation_state'])[0]['operation_state'], 'queued')
        with self.assertRaises(AccessError):
            op.with_user(self.operator).read()
        for user in (self.operator, self.manager):
            with self.assertRaises(AccessError):
                op.with_user(user).write({'operation_state': 'succeeded'})
            with self.assertRaises(AccessError):
                op.with_user(user).unlink()
        with self.assertRaises(ValidationError):
            shipment.action_ready()

    def test_25_26_companies(self):
        shipment = self.prepare(self.delivery(company=self.b))
        for record in (shipment, shipment.parcel_ids, self.accounts[self.b]):
            for user in (self.operator, self.manager, self.multi):
                limited = record.with_user(user).with_context(allowed_company_ids=[self.a.id])
                with self.assertRaises(AccessError):
                    limited.read(['name'])
                self.assertFalse(limited.search([('id', '=', record.id)]))
            both = record.with_user(self.multi).with_context(allowed_company_ids=[self.b.id, self.a.id])
            self.assertTrue(both.read(['name']))
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.carriers[self.a].write({'gls_account_id': self.accounts[self.b].id})
        with self.assertRaises(AccessError):
            shipment.picking_id.with_user(self.operator).with_context(allowed_company_ids=[self.a.id]).action_prepare_gls()

    def test_27_28_attachment(self):
        parcel = self.prepare(self.delivery()).parcel_ids
        attachment = self.env['ir.attachment'].create(dict(name='access-test.pdf', raw=b'%PDF-test',
            res_model=parcel._name, res_id=parcel.id, company_id=self.b.id, mimetype='application/pdf'))
        with self.assertRaises(AccessError):
            parcel.write({'label_attachment_id': attachment.id})
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            parcel.sudo()._update({'label_attachment_id': attachment.id})
        attachment.company_id = self.a
        for user in (self.operator, self.manager, self.other):
            file = attachment.with_user(user)
            with self.assertRaises(AccessError):
                file.read(['raw'])
            with self.assertRaises(AccessError):
                file.write({'public': True})
            self.assertFalse(file.search([('id', '=', file.id)]))

    def test_29_identity(self):
        shipment = self.prepare(self.delivery())
        with self.assertRaises(ValidationError):
            shipment.account_id.with_user(self.manager).write({'environment': 'production'})
        self.assertEqual(shipment.environment, 'test')

    def test_30_31_stock(self):
        picking = self.delivery(3)
        def snapshot():
            return (picking.state, picking.move_ids.read(['quantity', 'product_uom_qty', 'state', 'picked']),
                    picking.move_line_ids.read(['quantity', 'picked', 'result_package_id', 'state']))
        before = snapshot()
        with patch('requests.sessions.Session.request', side_effect=AssertionError('Unexpected HTTP')):
            shipment = self.prepare(picking)
            shipment.action_ready()
        self.assertFalse(shipment.sudo().operation_ids or shipment.event_ids)
        self.assertEqual(snapshot(), before)

    def test_32_unrelated(self):
        picking = self.delivery()
        self.carriers[self.a].gls_account_id = False
        self.assertFalse(picking.gls_account_id)
        self.assertEqual(picking.carrier_id.delivery_type, 'fixed')
        with self.assertRaises(ValidationError):
            picking.action_prepare_gls()
        self.assertFalse(picking.gls_shipment_ids)

    def test_33_offline(self):
        for method, args in [(api.authenticate, (None,)), (api.create_shipment, (None,)),
                             (api.cancel_parcel, (None,)), (api.get_parcel_details, (None,)),
                             (api.find_parcels, (None, None)), (api.parse_shipment_response, (None, None))]:
            with self.assertRaises(UnsupportedCapability):
                method(*args)
        self.assertNotIn('sensitive', api.sanitize_error(Exception('sensitive')))

    def test_picking_rule_propagates(self):
        picking = self.delivery()
        shipment = self.prepare(picking)
        parcel = shipment.parcel_ids
        event = self.env['gt.gls.tracking.event']._append_event(parcel.sudo(), 'UNKNOWN', fields.Datetime.now())
        self.env['ir.access'].create({
            'name': 'Fixture restriction', 'model_id': self.env.ref('stock.model_stock_picking').id,
            'operation': 'crud', 'domain': repr([('id', '!=', picking.id)]),
        })
        for record in (picking, shipment, parcel, event.with_user(self.operator)):
            self.assertFalse(record.search([('id', '=', record.id)]))
            with self.assertRaises(AccessError):
                record.read(['id', 'display_name'])
        with self.assertRaises(AccessError):
            picking.action_prepare_gls()

    def test_weight_conversion(self):
        self.env['ir.config_parameter'].set_str('product.weight_in_lbs', '1')
        picking = self.delivery()
        picking.sudo().move_line_ids.result_package_id.shipping_weight = 10
        self.assertAlmostEqual(self.prepare(picking).parcel_ids.weight_kg, 4.5359237, places=4)

    def test_destination_and_draft_changes(self):
        self.customer.country_id = self.env.ref('base.fr')
        shipment = self.prepare(self.delivery())
        with self.assertRaisesRegex(ValidationError, 'Destination'):
            shipment.action_ready()
        self.assertEqual(shipment.preparation_state, 'draft')
        with self.assertRaises(AccessError):
            shipment.write({'parcel_ids': [Command.update(shipment.parcel_ids.id, {'remote_track_id': 'fake'})]})

    def test_18_candidate_indexes(self):
        # Real overlapping transactions also run in .test/gt177/race.py outside TransactionCase.
        self.env.cr.execute("""SELECT indexname, indexdef FROM pg_indexes WHERE
                            indexname IN ('gt_gls_shipment_candidate', 'gt_gls_parcel_source')""")
        indexes = dict(self.env.cr.fetchall())
        self.assertIn('WHERE current_candidate', indexes['gt_gls_shipment_candidate'])
        self.assertIn('COALESCE(source_package_id', indexes['gt_gls_parcel_source'])
        self.assertTrue(all('UNIQUE INDEX' in sql for sql in indexes.values()))

    def test_cancellation_dimensions(self):
        shipment = self.prepare(self.delivery(3))
        first, second, third = shipment.parcel_ids.sudo()
        first._update({'cancellation_state': 'confirmed'})
        self.assertEqual(shipment.derived_shipment_state, 'partial')
        second._update({'cancellation_state': 'pending'})
        self.assertEqual(shipment.derived_shipment_state, 'cancelling')
        third._update({'booking_state': 'uncertain'})
        self.assertEqual(shipment.derived_shipment_state, 'exception')
        self.assertEqual((shipment.cancelled_parcel_count, shipment.active_parcel_count,
                          shipment.pending_cancellation_count, shipment.exception_parcel_count), (1, 2, 1, 1))
        with self.assertRaises(AccessError):
            first.with_user(self.manager).write({'cancellation_state': 'none'})
        with self.assertRaises(ValidationError):
            shipment.action_refresh()

    def test_missing_product_mass(self):
        picking = self.delivery()
        self.product.weight = 0
        picking.sudo().move_line_ids.result_package_id.shipping_weight = 0
        shipment = self.prepare(picking)
        self.assertTrue(shipment.validation_issue)
        with self.assertRaises(ValidationError):
            shipment.action_ready()
        shipment.parcel_ids.write({'weight_kg': 3})
        self.assertFalse(shipment.validation_issue)
        shipment.action_ready()

    def test_wrong_operation_identity(self):
        shipment = self.prepare(self.delivery())
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self.env['gt.gls.operation']._insert(dict(operation_type='create', account_id=self.accounts[self.b].id,
                environment='test', shipment_id=shipment.id, request_fingerprint='b' * 64))

    def test_package_in_two_deliveries(self):
        first = self.delivery()
        second = self.delivery()
        second.sudo().move_line_ids.result_package_id = first.move_line_ids.result_package_id
        self.prepare(first)
        with self.assertRaisesRegex(ValidationError, 'another current'):
            self.prepare(second)
        self.assertFalse(second.gls_shipment_ids)
