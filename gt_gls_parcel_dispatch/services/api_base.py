"""Offline DE ShipIT webbackend contract. No HTTP client or credential retrieval."""
import os
import re
from urllib.parse import urlsplit

from . import exceptions as errors


def validate_configuration(account):
    if (account.api_profile != 'de_web' or account.origin_country_id.code != 'DE'
            or account.label_format != 'pdf' or account.environment not in ('test', 'production')):
        raise errors.ConfigurationError('Select Germany and the PDF ShipIT webbackend profile.')
    if not (1 <= account.connect_timeout <= 30 and 1 <= account.read_timeout <= 120):
        raise errors.ConfigurationError('Use 1–30 seconds to connect and 1–120 seconds to read.')
    if not (account.shipper_contact_id or '').strip() or not account.allowed_destination_country_ids:
        raise errors.ConfigurationError('Enter a shipper ContactID and enable at least one destination.')
    for kind in ('shipment', 'tracking'):
        url = account[kind + '_endpoint'] or ''
        approved = os.getenv(f'GT_GLS_DE_{account.environment.upper()}_{kind.upper()}_URL')
        if not re.fullmatch(r'https://[a-z0-9.-]+(?:/[A-Za-z0-9_/-]*)?', url) or url != approved:
            raise errors.ConfigurationError('Use the exact deployment-approved HTTPS URL for each service.')
        host = urlsplit(url).hostname
        if not re.fullmatch(r'(?:[a-z0-9][a-z0-9-]*\.)+gls-group\.(?:eu|com)', host):
            raise errors.ConfigurationError('Only approved GLS-hosted services are supported.')


def authenticate(account):
    """Resolve the restricted reference privately and authenticate."""
    raise errors.UnsupportedCapability()


def create_shipment(operation):
    """Submit one durable, frozen operation."""
    raise errors.UnsupportedCapability()


def cancel_parcel(operation):
    """Request cancellation of exactly one verified parcel identity."""
    raise errors.UnsupportedCapability()


def get_parcel_details(parcel):
    raise errors.UnsupportedCapability()


def find_parcels(account, reference):
    raise errors.UnsupportedCapability()


def parse_shipment_response(operation, response):
    """Match identifiers and labels by verified keys, never by list position."""
    raise errors.UnsupportedCapability()


def normalize_tracking_status(code):
    # Preserve the original code on the event until contract mappings are verified.
    return 'unrecognized' if code else 'unknown'


def sanitize_error(exc):
    return type(exc).summary if isinstance(exc, errors.ShipITError) and type(exc).__module__ == errors.__name__ else errors.ShipITError.summary
