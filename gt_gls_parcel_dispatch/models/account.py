import re

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

from ..services.api_base import validate_configuration
from ..services.exceptions import ConfigurationError

OPERATOR = 'gt_gls_parcel_dispatch.group_operator'
MANAGER = 'gt_gls_parcel_dispatch.group_manager'
ENVIRONMENTS = [('test', 'Test'), ('production', 'Production')]


class Account(models.Model):
    _name = 'gt.gls.account'
    _description = 'GLS Account'
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    warehouse_id = fields.Many2one('stock.warehouse', required=True, check_company=True, ondelete='restrict')
    environment = fields.Selection(ENVIRONMENTS, required=True, default='test')
    api_profile = fields.Selection([('de_web', 'Germany · ShipIT webbackend')], required=True, default='de_web')
    shipment_endpoint = fields.Char(required=True)
    tracking_endpoint = fields.Char(required=True)
    shipper_contact_id = fields.Char(required=True, string='GLS ContactID')
    origin_country_id = fields.Many2one('res.country', required=True, default=lambda self: self.env.ref('base.de'))
    allowed_destination_country_ids = fields.Many2many('res.country', string='Destinations')
    label_format = fields.Selection([('pdf', 'PDF')], required=True, default='pdf')
    connect_timeout = fields.Integer(default=5, required=True)
    read_timeout = fields.Integer(default=30, required=True)
    secret_ids = fields.One2many('gt.gls.account.secret', 'account_id', groups=MANAGER)
    configuration_state = fields.Selection([('valid', 'Locally valid'), ('invalid', 'Check configuration')],
                                           compute='_configuration')
    configuration_message = fields.Char(compute='_configuration')

    @api.depends('warehouse_id', 'company_id', 'api_profile', 'origin_country_id', 'environment',
                 'shipment_endpoint', 'tracking_endpoint', 'label_format', 'shipper_contact_id',
                 'allowed_destination_country_ids', 'connect_timeout', 'read_timeout')
    def _configuration(self):
        for account in self:
            try:
                account._validate_local()
                account.configuration_state = 'valid'
                account.configuration_message = _('Local checks only. Authentication has not been tested.')
            except ValidationError as exc:
                account.configuration_state = 'invalid'
                account.configuration_message = str(exc)

    def _validate_local(self):
        self.ensure_one()
        if self.warehouse_id.company_id != self.company_id:
            raise ValidationError(_('Select a warehouse in the GLS account company.'))
        try:
            validate_configuration(self)
        except ConfigurationError as exc:
            raise ValidationError(str(exc)) from exc

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record in records:
            record._validate_local()
        return records

    def write(self, vals):
        self.check_access('write')
        protected = {'company_id', 'warehouse_id', 'environment', 'api_profile', 'shipper_contact_id',
                     'origin_country_id', 'shipment_endpoint', 'tracking_endpoint'}
        if protected.intersection(vals):
            # Check existence across picking rules without disclosing operational details.
            if ('company_id' in vals or self.env['gt.gls.shipment'].sudo().search_count(
                    [('account_id', 'in', self.ids)], limit=1) or self.env['gt.gls.operation'].sudo().search_count(
                    [('account_id', 'in', self.ids)], limit=1)):
                raise ValidationError(_('Create a new account to change company or a used GLS identity.'))
        result = super().write(vals)
        for record in self.filtered('active'):
            record._validate_local()
        self.invalidate_recordset(['configuration_state', 'configuration_message'])
        return result


class AccountSecret(models.Model):
    _name = 'gt.gls.account.secret'
    _description = 'GLS Deployment Reference'
    _rec_name = 'reference'
    _check_company_auto = True

    account_id = fields.Many2one('gt.gls.account', check_company=True, required=True, ondelete='restrict')
    company_id = fields.Many2one(related='account_id.company_id', store=True)
    reference = fields.Char(required=True, help='Deployment key name only. Never enter a password or token.')
    _one_per_account = models.Constraint('UNIQUE(account_id)', 'Rotate the existing reference.')

    @api.constrains('reference')
    def _check_reference(self):
        for record in self:
            if not re.fullmatch(r'GT_GLS_SECRET_[A-Z0-9_]{1,60}', record.reference):
                raise ValidationError(_('Use a GT_GLS_SECRET_ deployment key name.'))

    def write(self, vals):
        if set(vals) - {'reference'}:
            raise AccessError(_('Only reference rotation is allowed.'))
        return super().write(vals)


class Carrier(models.Model):
    _inherit = 'delivery.carrier'

    gls_account_id = fields.Many2one('gt.gls.account', string='GLS Account', ondelete='restrict',
                                     groups=OPERATOR, copy=False)

    @api.constrains('gls_account_id', 'company_id', 'delivery_type')
    def _check_gls_account(self):
        for carrier in self:
            account = carrier.sudo().gls_account_id  # read only the protected association for consistency
            if account and (carrier.company_id != account.company_id or
                            carrier.delivery_type not in ('fixed', 'base_on_rule')):
                raise ValidationError(_('GLS requires a fixed or rule-based method in the account company.'))

    def _authorize_gls_link(self, account_id):
        if not self.env.su and not self.env.user.has_group(MANAGER):
            raise AccessError(_('Only GLS managers may assign accounts.'))
        if account_id:
            self.env['gt.gls.account'].browse(account_id).check_access('read')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if value := vals.get('gls_account_id', self.env.context.get('default_gls_account_id')):
                self._authorize_gls_link(value)
        return super().create(vals_list)

    def write(self, vals):
        if 'gls_account_id' in vals:
            self._authorize_gls_link(vals['gls_account_id'])
        return super().write(vals)
