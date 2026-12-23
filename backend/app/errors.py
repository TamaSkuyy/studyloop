"""Domain errors mapped to HTTP responses by the M3 middleware.

Messages are safe to return to clients: no credentials, stack traces, or raw
provider payloads.
"""

from collections.abc import Mapping


class ServiceError(Exception):
    """Base class for expected service failures."""

    status_code = 500

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.headers: dict[str, str] = dict(headers or {})
        if status_code is not None:
            self.status_code = status_code


class BadRequestError(ServiceError):
    status_code = 400


class NotFoundError(ServiceError):
    status_code = 404


class InputError(ServiceError):
    status_code = 422


class PayloadTooLargeError(InputError):
    status_code = 413


class NoSourcesError(InputError):
    status_code = 422


class ConflictError(ServiceError):
    status_code = 409


class NotReadyError(ServiceError):
    status_code = 409


class ProviderFailure(ServiceError):
    status_code = 502


class UsageLedgerError(ServiceError):
    """The provider-call ledger could not be read; budget checks fail closed."""

    status_code = 503


class GroundedAnswerError(ServiceError):
    status_code = 502


class AuthenticationError(ServiceError):
    status_code = 401


class RateLimitError(ServiceError):
    status_code = 429


class SpendCapError(ServiceError):
    status_code = 429


class InvalidStudyOutput(ValueError):
    """A model response for study material or grading failed validation.

    Internal only: generation and grading catch this to retry once and then
    raise ``ProviderFailure``. It never maps directly to an HTTP response.
    """
