import math

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from .history import TRANSPORT
from .shipment import PREPARATION, STATUS


class Parcel(models.Model):
    _name = 'gt.gls.parcel'
    _inherit = 'gt.gls.protected'
    _description = 'GLS Parcel'
    _order = 'shipment_id desc, sequence'

    name = fields.Char(required=True, string='Parcel reference')
    shipment_id = fields.Many2one('gt.gls.shipment', required=True, ondelete='restrict', index=True)
    company_id = fields.Many2one(related='shipment_id.company_id', store=True)
    picking_id = fields.Many2one(related='shipment_id.picking_id', store=True)
    account_id = fields.Many2one(related='shipment_id.account_id', store=True)
    environment = fields.Selection(related='shipment_id.environment', store=True)
    source_package_id = fields.Many2one('stock.package', check_company=True, ondelete='restrict')
    sequence = fields.Integer(required=True)
    weight_kg = fields.Float(string='Weight (kg)', help='Enter a measured weight when no reliable shipping weight is available.')
    preparation_state = fields.Selection(related='shipment_id.preparation_state', store=True)
    current_candidate = fields.Boolean(related='shipment_id.current_candidate', store=True)
    booking_state = fields.Selection(PREPARATION + [('pending', 'Submission pending'), ('booked', 'Booked'),
                                                   ('rejected', 'Rejected'), ('uncertain', 'Uncertain')],
                                     required=True, default='draft')
    cancellation_state = fields.Selection([('none', 'None'), ('requested', 'Requested'), ('pending', 'Pending'),
                                           ('confirmed', 'Confirmed'), ('rejected', 'Rejected'), ('uncertain', 'Uncertain')],
                                          required=True, default='none')
    transport_state = fields.Selection(TRANSPORT, required=True, default='unknown')
    operational_status = fields.Selection(STATUS, compute='_status', store=True)
    remote_track_id = fields.Char(string='TrackID')
    remote_parcel_number = fields.Char()
    remote_global_unit_id = fields.Char()
    label_attachment_id = fields.Many2one('ir.attachment', ondelete='restrict', groups='base.group_system')
    replaces_parcel_id = fields.Many2one('gt.gls.parcel', ondelete='restrict', check_company=True)
    replacement_parcel_ids = fields.One2many('gt.gls.parcel', 'replaces_parcel_id')
    cancellation_reason = fields.Char()
    cancellation_requested_at = fields.Datetime()
    cancellation_confirmed_at = fields.Datetime()
    exception_message = fields.Char()
    event_ids = fields.One2many('gt.gls.tracking.event', 'parcel_id')

    _reference = models.Constraint('UNIQUE(name)', 'Duplicate parcel reference.')
    _source = models.UniqueIndex('(shipment_id, COALESCE(source_package_id, 0))', 'Duplicate package candidate.')
    _physical = models.UniqueIndex('(source_package_id) WHERE current_candidate AND source_package_id IS NOT NULL',
                                   'This physical package already belongs to a current GLS preparation.')
    _track = models.Constraint('UNIQUE(account_id, environment, remote_track_id)', 'Duplicate GLS TrackID.')
    _weight = models.Constraint("CHECK(weight_kg IS NULL OR (weight_kg > 0 AND weight_kg < 'Infinity'::float8))",
                                'Weight must be finite and positive.')

    @api.constrains('source_package_id', 'shipment_id', 'replaces_parcel_id')
    def _identity(self):
        for parcel in self:
            packages = parcel.picking_id.move_line_ids.result_package_id.outermost_package_id
            if (parcel.source_package_id and parcel.source_package_id not in packages) or (packages and not parcel.source_package_id):
                raise ValidationError(_('Package does not belong to this delivery.'))
            if parcel.replaces_parcel_id:
                raise ValidationError(_('Replacement requires a future verified cancellation workflow.'))

    @api.constrains('label_attachment_id')
    def _label(self):
        for parcel in self:
            label = parcel.label_attachment_id
            if label and (label.res_model != self._name or label.res_id != parcel.id or label.public or
                          label.access_token or label.company_id != parcel.company_id or label.type != 'binary'
                          or label.mimetype != 'application/pdf' or label.res_field):
                raise ValidationError(_('Only a private PDF owned by this parcel and company is allowed.'))

    @api.depends('booking_state', 'transport_state', 'cancellation_state', 'exception_message')
    def _status(self):
        for parcel in self:
            if (parcel.exception_message or parcel.booking_state in ('uncertain', 'rejected')
                    or parcel.cancellation_state in ('uncertain', 'rejected')):
                status = 'exception'
            elif parcel.cancellation_state == 'confirmed':
                status = 'cancelled'
            elif parcel.cancellation_state in ('pending', 'requested'):
                status = 'cancelling'
            elif parcel.transport_state == 'delivered':
                status = 'delivered'
            elif parcel.transport_state in ('picked', 'hub', 'out'):
                status = 'transit'
            else:
                status = parcel.booking_state
            parcel.operational_status = status

    def write(self, vals):
        if set(vals) != {'weight_kg'}:
            raise AccessError(_('Only draft parcel weights can be edited.'))
        self.check_access('write')
        for shipment in self.shipment_id:
            shipment._guard(draft=True)
        weight = float(vals['weight_kg'] or 0)
        if not math.isfinite(weight) or weight <= 0:
            raise ValidationError(_('Enter a positive finite parcel weight in kilograms.'))
        self.shipment_id.invalidate_recordset(['validation_issue'])
        return self._update({'weight_kg': weight})
