from hashlib import sha256
import json
import math
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, LockError, ValidationError

from .account import OPERATOR


class Picking(models.Model):
    _inherit = 'stock.picking'

    gls_account_id = fields.Many2one(related='carrier_id.gls_account_id', groups=OPERATOR)
    gls_shipment_ids = fields.One2many('gt.gls.shipment', 'picking_id', groups=OPERATOR)
    gls_shipment_count = fields.Integer(compute='_gls_counts', groups=OPERATOR)
    gls_parcel_count = fields.Integer(compute='_gls_counts', groups=OPERATOR)
    gls_exception_count = fields.Integer(compute='_gls_counts', groups=OPERATOR)

    @api.depends('gls_shipment_ids.current_candidate', 'gls_shipment_ids.parcel_ids.operational_status')
    def _gls_counts(self):
        for picking in self:
            shipments = picking.gls_shipment_ids
            current = shipments.filtered('current_candidate')
            picking.gls_shipment_count = len(shipments)
            picking.gls_parcel_count = len(current.parcel_ids)
            picking.gls_exception_count = sum(current.mapped('exception_parcel_count'))

    def _gls_access(self, mode='write'):
        self.ensure_one()
        if not self.env.su and not self.env.user.has_group(OPERATOR):
            raise AccessError(_('GLS Dispatch Operator access is required.'))
        self.check_access(mode)

    def _gls_snapshot(self):
        self._gls_access('read')
        if self.picking_type_code != 'outgoing' or self.state == 'cancel':
            raise ValidationError(_('Select an outgoing delivery that has not been cancelled.'))
        account = self.gls_account_id
        warehouse = self.picking_type_id.warehouse_id
        if not account or not account.active or not self.carrier_id.active:
            raise ValidationError(_('Select an active shipping method with a GLS account.'))
        account.check_access('read')
        if (self.company_id != account.company_id or self.carrier_id.company_id != self.company_id
                or account.warehouse_id != warehouse or self.carrier_id.delivery_type not in ('fixed', 'base_on_rule')):
            raise ValidationError(_('Check the GLS account, delivery company and warehouse.'))
        account._validate_local()
        recipient, sender = self.partner_id, warehouse.partner_id
        for partner in (recipient, sender):
            if not partner or (partner.company_id and partner.company_id != self.company_id):
                raise ValidationError(_('Select sender and recipient addresses valid for this company.'))
        vals = dict(company_id=self.company_id.id, picking_id=self.id, account_id=account.id,
                    carrier_id=self.carrier_id.id, warehouse_id=warehouse.id, environment=account.environment,
                    recipient_phone=recipient.phone, recipient_email=recipient.email)
        for role, partner in [('sender', sender), ('recipient', recipient)]:
            vals.update({role + '_' + key: partner[key] for key in ('name', 'street', 'street2', 'zip', 'city')})
            vals[role + '_country_id'] = partner.country_id.id

        moves = self.move_ids.filtered(lambda m: m.state != 'cancel' and m.product_uom_qty > 0)
        lines = self.move_line_ids.filtered(lambda line: line.state != 'cancel' and line.quantity > 0)
        if not moves and not lines:
            raise ValidationError(_('Add goods to the delivery before preparing GLS parcels.'))
        packages = lines.result_package_id.outermost_package_id.sorted('id')
        unpacked = any(not line.result_package_id for line in lines)
        missing = any(move.uom_id.compare(move.quantity, move.product_uom_qty) < 0 for move in moves)
        mixed = bool(packages and (unpacked or missing))
        unit = self.env['product.template']._get_weight_uom_id_from_ir_config_parameter()
        kg = self.env.ref('uom.product_uom_kgm')
        estimates = packages._get_weight(self.id) if packages else {}
        weights = {}
        for package in packages:
            contents = lines.filtered(lambda l: l.result_package_id.outermost_package_id == package)
            weight = package.shipping_weight
            if not weight and all(line.product_id.weight > 0 for line in contents):
                weight = estimates.get(package, 0)
            weights[package.id] = unit._compute_quantity(weight, kg, round=False) if weight > 0 and math.isfinite(weight) else None
        if not packages:
            weights[False] = None  # manual confirmation and measured weight for loose goods
        identity = [vals, sender.id, recipient.id, account.shipper_contact_id, self.state, unit.id,
                    [(m.id, m.product_id.id, m.product_uom_qty, m.quantity, m.uom_id.id) for m in moves.sorted('id')],
                    [(l.id, l.product_id.id, l.quantity, l.uom_id.id, l.result_package_id.id,
                      l.result_package_id.outermost_package_id.id) for l in lines.sorted('id')], weights]
        vals['snapshot_hash'] = sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
        return vals, weights, mixed

    def action_gls_shipments(self):
        self._gls_access('read')
        return dict(type='ir.actions.act_window', name=_('GLS Shipments'), res_model='gt.gls.shipment',
                    views=[(False, 'list'), (False, 'form')], domain=[('picking_id', '=', self.id)])

    def action_prepare_gls(self):
        return self._prepare_gls()

    def _prepare_gls(self, refresh=None):
        self._gls_access()
        try:
            self.lock_for_update()
        except LockError as exc:
            raise ValidationError(_('Another operation is updating this delivery. Reopen it shortly.')) from exc
        Shipment = self.env['gt.gls.shipment']
        try:
            with self.env.cr.savepoint():
                current = Shipment.search([('picking_id', '=', self.id), ('current_candidate', '=', True)])
                vals, weights, mixed = self._gls_snapshot()
                if current:
                    current._guard()
                    if refresh is None:
                        return current._open()
                    if refresh != current:
                        raise ValidationError(_('Refresh the current preparation only.'))
                    current._update({'current_candidate': False})
                    current.flush_recordset(['current_candidate'])
                    current.parcel_ids.flush_recordset(['current_candidate'])
                elif refresh is not None:
                    raise ValidationError(_('This preparation has already been superseded.'))
                # Check only the existence of conflicts, including deliveries hidden by stock rules.
                package_ids = [key for key in weights if key]
                if package_ids and self.env['gt.gls.parcel'].sudo().search_count([
                    ('source_package_id', 'in', package_ids), ('current_candidate', '=', True),
                ], limit=1):
                    raise ValidationError(_('A package already belongs to another current GLS preparation.'))
                vals.update(name='S' + uuid4().hex.upper(), prepared_by_id=self.env.uid,
                            prepared_at=fields.Datetime.now(), shipping_date=fields.Date.today())
                shipment = Shipment._insert(vals)
                for seq, (package_id, weight) in enumerate(weights.items(), 1):
                    parcel = dict(name='P' + uuid4().hex.upper(), shipment_id=shipment.id,
                                  source_package_id=package_id, sequence=seq)
                    if weight:
                        parcel['weight_kg'] = weight
                    self.env['gt.gls.parcel']._insert(parcel)
                return shipment._open()
        except UniqueViolation as exc:
            if exc.diag.constraint_name == 'gt_gls_parcel_physical':
                raise ValidationError(_('A package already belongs to another current GLS preparation.')) from exc
            if exc.diag.constraint_name != 'gt_gls_shipment_candidate':
                raise
            raise ValidationError(_('Concurrent GLS preparation detected. Reopen the delivery.')) from exc
