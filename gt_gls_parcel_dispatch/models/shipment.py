import math

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from .account import ENVIRONMENTS, MANAGER

PREPARATION = [('draft', 'Draft'), ('ready', 'Ready')]
STATUS = PREPARATION + [('pending', 'Submission pending'), ('booked', 'Booked'),
                        ('cancelling', 'Cancellation pending'), ('cancelled', 'Cancelled'),
                        ('transit', 'In transit'), ('delivered', 'Delivered'), ('exception', 'Exception')]


class Shipment(models.Model):
    _name = 'gt.gls.shipment'
    _inherit = 'gt.gls.protected'
    _description = 'GLS Shipment'
    _order = 'id desc'

    name = fields.Char(required=True, string='Shipment reference')
    _reference = models.Constraint('UNIQUE(name)', 'Duplicate shipment reference.')
    _candidate = models.UniqueIndex('(picking_id) WHERE current_candidate', 'This delivery already has a GLS preparation.')
    current_candidate = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True)
    picking_id = fields.Many2one('stock.picking', required=True, check_company=True, ondelete='restrict', index=True)
    account_id = fields.Many2one('gt.gls.account', required=True, check_company=True, ondelete='restrict')
    carrier_id = fields.Many2one('delivery.carrier', required=True, check_company=True, ondelete='restrict')
    warehouse_id = fields.Many2one('stock.warehouse', required=True, check_company=True, ondelete='restrict')
    environment = fields.Selection(ENVIRONMENTS, required=True)
    snapshot_hash = fields.Char(required=True)
    remote_shipment_identifier = fields.Char()
    sender_name = fields.Char()
    sender_street = fields.Char()
    sender_street2 = fields.Char()
    sender_city = fields.Char()
    sender_zip = fields.Char()
    sender_country_id = fields.Many2one('res.country', ondelete='restrict')
    recipient_name = fields.Char()
    recipient_street = fields.Char()
    recipient_street2 = fields.Char()
    recipient_city = fields.Char()
    recipient_zip = fields.Char()
    recipient_country_id = fields.Many2one('res.country', ondelete='restrict')
    recipient_phone = fields.Char()
    recipient_email = fields.Char()
    prepared_by_id = fields.Many2one('res.users', required=True)
    prepared_at = fields.Datetime(required=True)
    shipping_date = fields.Date(required=True)
    parcel_ids = fields.One2many('gt.gls.parcel', 'shipment_id')
    operation_ids = fields.One2many('gt.gls.operation', 'shipment_id', groups=MANAGER)
    event_ids = fields.One2many('gt.gls.tracking.event', 'shipment_id')
    preparation_state = fields.Selection(PREPARATION, required=True, default='draft')
    validation_issue = fields.Char(compute='_issues')
    derived_shipment_state = fields.Selection(STATUS + [('partial', 'Partially cancelled')], compute='_summary', store=True)
    total_weight_kg = fields.Float(compute='_summary', store=True)
    parcel_count = fields.Integer(compute='_summary', store=True)
    active_parcel_count = fields.Integer(compute='_summary', store=True)
    cancelled_parcel_count = fields.Integer(compute='_summary', store=True)
    pending_cancellation_count = fields.Integer(compute='_summary', store=True)
    exception_parcel_count = fields.Integer(compute='_summary', store=True)

    @api.depends('parcel_ids.operational_status', 'parcel_ids.cancellation_state', 'parcel_ids.weight_kg',
                 'operation_ids.operation_state', 'operation_ids.reconciliation_required', 'operation_ids.operation_type',
                 'preparation_state')
    def _summary(self):
        for shipment in self:
            parcels = shipment.parcel_ids
            statuses = parcels.mapped('operational_status')
            cancellations = parcels.mapped('cancellation_state')
            shipment.parcel_count = len(parcels)
            shipment.total_weight_kg = sum(parcels.mapped('weight_kg'))
            shipment.cancelled_parcel_count = cancellations.count('confirmed')
            shipment.active_parcel_count = len(parcels) - shipment.cancelled_parcel_count
            shipment.pending_cancellation_count = sum(c in ('requested', 'pending', 'uncertain') for c in cancellations)
            shipment.exception_parcel_count = statuses.count('exception')
            ops = shipment.operation_ids
            if 'exception' in statuses or any(o.operation_state in ('uncertain', 'rejected') or o.reconciliation_required for o in ops):
                state = 'exception'
            elif shipment.pending_cancellation_count:
                state = 'cancelling'
            elif 'pending' in statuses or any(o.operation_type == 'create' and o.operation_state in ('queued', 'running') for o in ops):
                state = 'pending'
            elif shipment.cancelled_parcel_count:
                state = 'partial' if shipment.active_parcel_count else 'cancelled'
            elif statuses and set(statuses) == {'delivered'}:
                state = 'delivered'
            elif set(statuses) & {'transit', 'delivered'}:
                state = 'transit'
            elif 'booked' in statuses:
                state = 'booked'
            else:
                state = shipment.preparation_state
            shipment.derived_shipment_state = state

    def _open(self):
        self.ensure_one()
        return dict(type='ir.actions.act_window', res_model=self._name, res_id=self.id, views=[(False, 'form')])

    def _guard(self, draft=False):
        self.ensure_one()
        self.check_access('write')
        self.picking_id._gls_access()
        self.lock_for_update()
        # Only test existence. Operators cannot read the audit trail.
        if (not self.current_candidate or (draft and self.preparation_state != 'draft')
                or self.sudo().operation_ids or any(p.booking_state not in ('draft', 'ready') or
                p.cancellation_state != 'none' for p in self.parcel_ids)):
            raise ValidationError(_('This preparation is locked. Open the current unsubmitted draft.'))

    def write(self, vals):
        # Inline editing permits updates to existing child weights only.
        if set(vals) != {'parcel_ids'}:
            raise AccessError(_('Use the GLS preparation actions.'))
        self._guard(draft=True)
        for cmd in vals['parcel_ids']:
            if len(cmd) != 3 or cmd[0] != fields.Command.UPDATE or cmd[1] not in self.parcel_ids.ids:
                raise AccessError(_('Only existing parcel weights can be edited.'))
            self.env['gt.gls.parcel'].browse(cmd[1]).write(cmd[2])
        return True

    def _validate_ready(self):
        self.ensure_one()
        if not self.current_candidate:
            raise ValidationError(_('Superseded preparation. Open the latest shipment.'))
        vals, weights, mixed = self.picking_id._gls_snapshot()
        if vals['snapshot_hash'] != self.snapshot_hash:
            raise ValidationError(_('Shipment preparation is outdated. Refresh from the delivery.'))
        for role in ('recipient', 'sender'):
            for key, label in [('name', 'name'), ('street', 'street'), ('city', 'city'), ('zip', 'postal code'), ('country_id', 'country')]:
                value = self[role + '_' + key]
                if not value or (isinstance(value, str) and not value.strip()):
                    raise ValidationError(_('%(role)s %(field)s is missing.', role=role.title(), field=label))
        if self.sender_country_id != self.account_id.origin_country_id:
            raise ValidationError(_('The warehouse sender must be in Germany.'))
        if self.recipient_country_id not in self.account_id.allowed_destination_country_ids:
            raise ValidationError(_('Destination country is not enabled for this account.'))
        if mixed:
            raise ValidationError(_('Unpacked goods remain. Finish packing all quantities and refresh.'))
        if len(weights) != len(self.parcel_ids) or set(weights) != {p.source_package_id.id for p in self.parcel_ids}:
            raise ValidationError(_('Incomplete package coverage. Refresh the preparation.'))
        for parcel in self.parcel_ids:
            if not math.isfinite(parcel.weight_kg) or parcel.weight_kg <= 0:
                raise ValidationError(_('Parcel %s requires a measured weight in kg.', parcel.sequence))

    @api.depends('current_candidate', 'parcel_ids.weight_kg', 'picking_id.state', 'picking_id.carrier_id',
                 'picking_id.carrier_id.gls_account_id', 'picking_id.move_ids.product_uom_qty',
                 'picking_id.move_line_ids.quantity', 'picking_id.move_line_ids.result_package_id',
                 'picking_id.move_line_ids.result_package_id.shipping_weight',
                 'picking_id.partner_id.write_date', 'warehouse_id.partner_id.write_date',
                 'account_id.active', 'account_id.allowed_destination_country_ids')
    def _issues(self):
        for shipment in self:
            try:
                shipment._validate_ready()
                shipment.validation_issue = False
            except ValidationError as exc:
                shipment.validation_issue = str(exc)

    def action_ready(self):
        self._guard(draft=True)
        self._validate_ready()
        self._update({'preparation_state': 'ready'})
        self.parcel_ids._update({'booking_state': 'ready'})
        self.invalidate_recordset(['validation_issue'])
        return self._open()

    def action_refresh(self):
        self.ensure_one()
        self.check_access('write')
        return self.picking_id._prepare_gls(refresh=self)
