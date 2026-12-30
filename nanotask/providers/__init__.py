"""Layer 1: LLM providers."""

from nanotask.providers.anthropic import AnthropicProvider
from nanotask.providers.antigravity import AntigravityProvider
from nanotask.providers.base import (
    ProviderAuthError,
    ProviderCapabilities,
    ProviderRateLimitError,
    ProviderStallError,
    ProviderTransportError,
    encode_image_part,
)
from nanotask.providers.factory import (
    ProviderKind,
    ReasoningEffort,
    create_provider,
    detect_provider_kind,
    probe_provider,
)
from nanotask.providers.gateway import (
    GatewayProvider,
    decode_complete_request,
    decode_provider_response,
    encode_complete_request,
    encode_provider_response,
)
from nanotask.providers.model_limits import ModelLimits, lookup_model_limits
from nanotask.providers.openai import OpenAIProvider, infer_api_surface
from nanotask.providers.transport import HTTPTransport, SSEMessage

__all__ = [
    "AnthropicProvider",
    "AntigravityProvider",
    "GatewayProvider",
    "HTTPTransport",
    "ModelLimits",
    "OpenAIProvider",
    "ProviderAuthError",
    "ProviderCapabilities",
    "ProviderKind",
    "ProviderRateLimitError",
    "ProviderStallError",
    "ProviderTransportError",
    "ReasoningEffort",
    "SSEMessage",
    "create_provider",
    "decode_complete_request",
    "decode_provider_response",
    "detect_provider_kind",
    "encode_complete_request",
    "encode_image_part",
    "encode_provider_response",
    "infer_api_surface",
    "lookup_model_limits",
    "probe_provider",
]
