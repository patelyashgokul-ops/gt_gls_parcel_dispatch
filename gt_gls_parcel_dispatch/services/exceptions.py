class ShipITError(Exception):
    summary = 'GLS operation failed.'


class ConfigurationError(ShipITError):
    summary = 'Invalid local configuration.'


class AuthenticationError(ShipITError):
    summary = 'Authentication failed.'


class RequestValidationError(ShipITError):
    summary = 'Invalid submission.'


class TransportError(ShipITError):
    summary = 'Transport failed before transmission.'


class ProviderRejection(ShipITError):
    summary = 'GLS rejected the request.'


class AmbiguousOutcome(ShipITError):
    summary = 'Remote outcome requires review.'


class UnsupportedCapability(ShipITError):
    summary = 'External GLS services are disabled.'


class ResponseMappingError(ShipITError):
    summary = 'Unable to match the provider response.'
