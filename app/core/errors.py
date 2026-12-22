"""The gateway's error types.

Every failure a caller can see is a GatewayError, so each one reaches the client in
the same JSON shape with a stable machine-readable code and a readable message.
"""

from __future__ import annotations

from typing import Any


class ConfigurationError(ValueError):
    """The gateway must not start with the current settings."""

    def __init__(self, *problems: str) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


class GatewayError(Exception):
    """Base class for expected failures."""

    code = "gateway_error"
    status_code = 500
    # Worth repeating the same call, because the problem may already be over.
    retryable = False
    # Another provider could answer, because the problem is not the request itself.
    can_fall_back = False

    def __init__(
        self,
        message: str,
        *,
        provider: str | None = None,
        hint: str | None = None,
        retry_after: int | None = None,
        details: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.hint = hint
        self.retry_after = retry_after
        self.details = details

    def to_dict(self, request_id: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"code": self.code, "message": self.message}
        for key in ("provider", "hint", "retry_after", "details"):
            value = getattr(self, key)
            if value is not None:
                body[key] = value
        if request_id:
            body["request_id"] = request_id
        return {"error": body}


# --- Problems with the request itself -------------------------------------------------


class InvalidRequest(GatewayError):
    code = "invalid_request"
    status_code = 422


class NotFound(GatewayError):
    code = "not_found"
    status_code = 404


class Conflict(GatewayError):
    code = "conflict"
    status_code = 409


class AuthenticationRequired(GatewayError):
    code = "gateway_auth_required"
    status_code = 401


class GatewayRateLimited(GatewayError):
    code = "gateway_rate_limited"
    status_code = 429


# --- Problems choosing where to send the request --------------------------------------


class ProviderNotFound(GatewayError):
    code = "provider_not_found"
    status_code = 404


class ProviderDisabled(GatewayError):
    code = "provider_disabled"
    status_code = 409


class ProviderNotConfigured(GatewayError):
    code = "provider_not_configured"
    status_code = 409


class UnsupportedModel(GatewayError):
    code = "unsupported_model"
    status_code = 400
    can_fall_back = True


# --- Problems reported by, or on the way to, the provider -----------------------------


class ProviderError(GatewayError):
    code = "provider_error"
    status_code = 502


class InvalidApiKey(ProviderError):
    code = "invalid_api_key"
    status_code = 401
    can_fall_back = True


class AccessDenied(ProviderError):
    code = "access_denied"
    status_code = 403
    can_fall_back = True


class QuotaExceeded(ProviderError):
    code = "quota_exceeded"
    status_code = 402
    can_fall_back = True


class ProviderRateLimited(ProviderError):
    code = "provider_rate_limited"
    status_code = 429
    can_fall_back = True


class ProviderRejectedRequest(ProviderError):
    code = "provider_rejected_request"
    status_code = 400


class UnsupportedParameter(ProviderRejectedRequest):
    """The model does not accept a sampling setting such as temperature."""

    code = "unsupported_parameter"


class ProviderTimeout(ProviderError):
    code = "provider_timeout"
    status_code = 504
    can_fall_back = True


class ProviderUnreachable(ProviderError):
    code = "provider_unreachable"
    status_code = 502
    can_fall_back = True
    retryable = True


class ProviderUnavailable(ProviderError):
    code = "provider_unavailable"
    status_code = 503
    can_fall_back = True
    retryable = True


class EmptyResponse(ProviderError):
    code = "empty_response"
    status_code = 502


class InvalidProviderResponse(ProviderError):
    code = "invalid_provider_response"
    status_code = 502
    can_fall_back = True


class ContentFiltered(ProviderError):
    code = "content_filtered"
    status_code = 422
