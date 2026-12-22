"""Independent multi-provider translation engine (v0.3.0 M3)."""

from app.services.translation.base import (
    GlossaryEntry,
    TranslationConfigError,
    TranslationError,
    TranslationProvider,
    TranslationProviderError,
    TranslationRateLimitError,
    TranslationRequest,
    TranslationResult,
    TranslationTimeoutError,
)
from app.services.translation.factory import (
    get_translation_provider,
    get_translation_status,
)

__all__ = [
    "GlossaryEntry",
    "TranslationConfigError",
    "TranslationError",
    "TranslationProvider",
    "TranslationProviderError",
    "TranslationRateLimitError",
    "TranslationRequest",
    "TranslationResult",
    "TranslationTimeoutError",
    "get_translation_provider",
    "get_translation_status",
]
