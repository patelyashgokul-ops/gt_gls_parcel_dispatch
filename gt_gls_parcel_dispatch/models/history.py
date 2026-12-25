from hashlib import sha256
import json
from uuid import uuid4

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError
from odoo.fields import Domain

from ..services.api_base import normalize_tracking_status
from .account import ENVIRONMENTS

TRANSPORT = [('unknown', 'Unknown'), ('data', 'Data received'), ('picked', 'Picked up'),
             ('hub', 'At hub'), ('out', 'Out for delivery'), ('delivered', 'Delivered'),
             ('cancelled', 'Cancelled'), ('unrecognized', 'Unrecognized')]


class Protected(models.AbstractModel):
    _name = 'gt.gls.protected'
    _description = 'GLS workflow boundaries'
    _check_company_auto = True

    @api.model
    def default_get(self, fields):
        # Workflow rows must never inherit per-user ir.default values or RPC defaults.
        return {name: field.default(self) for name in fields
                if (field := self._fields.get(name)) and field.default}

    def _access_domain(self, operation):
        domain = super()._access_domain(operation)
        if self.env.su or domain.is_false():
            return domain
        stock = self.env['stock.picking']._access_domain('write' if operation == 'write' else 'read')
        authorized = Domain('picking_id', 'any!', stock)
        if self._name == 'gt.gls.operation':
            authorized |= Domain('picking_id', '=', False)
        return domain & authorized

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(_('Only the GLS workflow may create these records.'))

    def write(self, vals):
        raise AccessError(_('GLS history and lifecycle fields are protected.'))

    def unlink(self):
        raise AccessError(_('GLS history must be retained.'))

    def _insert(self, vals):
        # Private, workflow-generated values only. Ignore RPC defaults and preserve the initiating uid.
        model = self.with_context({}, allowed_company_ids=self.env.companies.ids).sudo()
        return super(Protected, model).create(vals).with_env(self.env)

    def _update(self, vals):
        return super(Protected, self).write(vals)


class Operation(models.Model):
    _name = 'gt.gls.operation'
    _inherit = 'gt.gls.protected'
    _description = 'GLS Operation'
    _order = 'requested_at desc, id desc'
    _rec_name = 'operation_key'

    operation_key = fields.Char(default=lambda self: uuid4().hex, required=True)
    _unique_key = models.Constraint('UNIQUE(operation_key)', 'Duplicate GLS operation.')
    account_id = fields.Many2one('gt.gls.account', required=True, ondelete='restrict', check_company=True)
    company_id = fields.Many2one(related='account_id.company_id', store=True)
    environment = fields.Selection(ENVIRONMENTS, required=True)
    shipment_id = fields.Many2one('gt.gls.shipment', ondelete='restrict', check_company=True)
    picking_id = fields.Many2one(related='shipment_id.picking_id', store=True)
    parcel_id = fields.Many2one('gt.gls.parcel', ondelete='restrict', check_company=True)
    operation_type = fields.Selection([('check', 'Connection check'), ('create', 'Create shipment'),
                                       ('cancel', 'Cancel parcel'), ('track', 'Refresh tracking'),
                                       ('reconcile', 'Reconcile booking')], required=True)
    operation_state = fields.Selection([('queued', 'Queued'), ('running', 'Running'), ('succeeded', 'Succeeded'),
                                        ('rejected', 'Rejected'), ('uncertain', 'Uncertain')],
                                       required=True, default='queued')
    request_fingerprint = fields.Char(required=True)
    attempt_count = fields.Integer()
    requested_by_id = fields.Many2one('res.users', default=lambda self: self.env.user, required=True)
    requested_at = fields.Datetime(default=fields.Datetime.now, required=True)
    started_at = fields.Datetime()
    completed_at = fields.Datetime()
    http_status = fields.Integer()
    sanitized_message = fields.Selection([('local', 'Local validation failed'), ('rejected', 'Provider rejected'),
                                          ('review', 'Outcome requires review')])
    reconciliation_required = fields.Boolean()
    next_review_at = fields.Datetime()

    @api.constrains('shipment_id', 'account_id', 'environment', 'parcel_id', 'operation_type')
    def _check_identity(self):
        for op in self:
            if (op.environment != op.account_id.environment or
                    (op.operation_type != 'check' and not op.shipment_id) or
                    (op.shipment_id and op.shipment_id.account_id != op.account_id) or
                    (op.parcel_id and op.parcel_id.shipment_id != op.shipment_id) or
                    (op.operation_type == 'cancel' and not op.parcel_id)):
                raise ValidationError(_('Inconsistent GLS operation identity.'))


class Event(models.Model):
    _name = 'gt.gls.tracking.event'
    _inherit = 'gt.gls.protected'
    _description = 'GLS Tracking Event'
    _rec_name = 'provider_status'
    _order = 'event_datetime desc, id desc'

    parcel_id = fields.Many2one('gt.gls.parcel', required=True, ondelete='restrict')
    shipment_id = fields.Many2one(related='parcel_id.shipment_id', store=True)
    picking_id = fields.Many2one(related='parcel_id.picking_id', store=True)
    company_id = fields.Many2one(related='parcel_id.company_id', store=True)
    account_id = fields.Many2one(related='parcel_id.account_id', store=True)
    environment = fields.Selection(related='parcel_id.environment', store=True)
    event_fingerprint = fields.Char(required=True)
    provider_status = fields.Char(required=True)
    normalized_status = fields.Selection(TRANSPORT, required=True)
    event_datetime = fields.Datetime(required=True)
    event_location = fields.Char()
    retrieved_at = fields.Datetime(default=fields.Datetime.now, required=True)
    _unique_event = models.Constraint('UNIQUE(parcel_id,event_fingerprint)', 'Duplicate tracking event.')

    def _append_event(self, parcel, status, timestamp, location=''):
        """Trusted normalized inputs only. Preserve unknown carrier codes."""
        timestamp = fields.Datetime.to_string(timestamp)
        key = sha256(json.dumps([status, timestamp, location]).encode()).hexdigest()
        return self._insert(dict(parcel_id=parcel.id, provider_status=status, event_datetime=timestamp,
                                 event_location=location, event_fingerprint=key,
                                 normalized_status=normalize_tracking_status(status)))
