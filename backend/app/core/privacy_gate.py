"""
app/core/privacy_gate.py

Technical enforcement for External AI Provider Data Handling (Critical Privacy Gate).

Enforces fail-closed data-sensitivity and provider-tier policies:
- Sensitive or confidential data (personal sensitive, organization confidential,
  restricted) is ALWAYS rejected on unpaid/free external providers.
- ``is_test_data`` and ``ALLOW_ORG_DATA_ON_FREE_TIER`` never override sensitive or
  confidential data classifications.
- Organization-scoped free-tier requests are permitted ONLY when explicitly
  enabled AND marked as test data AND classified as non-confidential/synthetic.
- Silent fallback from a paid/enterprise provider to an unpaid provider is blocked.
- Missing, unknown, or uncertain classifications, providers, models, or tiers
  fail closed with ``PrivacyPolicyViolationError``.
- Policy decisions are logged with audit metadata without logging prompts,
  document contents, API keys, or PII.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

import structlog

from app.core.config import settings
from app.core.errors import PrivacyPolicyViolationError

log = structlog.get_logger(__name__)


class DataClassification(str, enum.Enum):
    """Classification of data sensitivity."""

    PUBLIC = "public"
    SYNTHETIC_TEST = "synthetic_test"
    NON_CONFIDENTIAL_TEST = "non_confidential_test"
    PERSONAL_SENSITIVE = "personal_sensitive"
    ORGANIZATION_CONFIDENTIAL = "organization_confidential"
    RESTRICTED = "restricted"


SENSITIVE_CLASSIFICATIONS: frozenset[DataClassification] = frozenset(
    {
        DataClassification.PERSONAL_SENSITIVE,
        DataClassification.ORGANIZATION_CONFIDENTIAL,
        DataClassification.RESTRICTED,
    }
)


class AIProviderTier(str, enum.Enum):
    FREE = "free"
    PAID = "paid"


class Purpose(str, enum.Enum):
    EMBEDDING = "embedding"
    GENERATION = "generation"


@dataclass(frozen=True)
class ProviderPrivacyPolicy:
    """Sensitive grants are exact (model, purpose, classification) triples."""

    provider_name: str
    tier: AIProviderTier
    approved_models: frozenset[str] = frozenset()
    approved_for_sensitive_data: bool = False
    sensitive_grants: frozenset[tuple[str, Purpose, DataClassification]] = frozenset()
    review_reference: str = ""

    def __post_init__(self) -> None:
        if (self.approved_for_sensitive_data or self.sensitive_grants) and (
            self.tier != AIProviderTier.PAID or not self.review_reference.strip()
        ):
            raise ValueError("Sensitive grants require a paid provider and a recorded review.")


# The model IDs are a reviewed allowlist, independent of environment overrides.
_GEMINI_MODELS = {
    "gemini-3.6-flash": Purpose.GENERATION,
    "gemini-embedding-001": Purpose.EMBEDDING,
}


class PrivacyGateEnforcer:
    def __init__(
        self,
        *,
        provider_policies: dict[str, ProviderPrivacyPolicy] | None = None,
        allow_org_test_data_on_free_tier: bool | None = None,
        default_tier: AIProviderTier | str | None = None,
    ) -> None:
        self._policies = provider_policies
        self._tier = settings.EXTERNAL_AI_DATA_TIER if default_tier is None else default_tier
        self._allow_test = (
            settings.ALLOW_ORG_DATA_ON_FREE_TIER
            if allow_org_test_data_on_free_tier is None
            else allow_org_test_data_on_free_tier
        )

    def _policy(self, provider: str, model: str, purpose: Purpose) -> ProviderPrivacyPolicy:
        if self._policies is None:
            if provider != "gemini" or _GEMINI_MODELS.get(model) != purpose:
                raise PrivacyPolicyViolationError("Unregistered provider, model or purpose.")
            return ProviderPrivacyPolicy(provider, AIProviderTier(self._tier), frozenset({model}))
        policy = self._policies.get(provider)
        if not policy or policy.provider_name != provider or model not in policy.approved_models:
            raise PrivacyPolicyViolationError("Unapproved provider or model.")
        return policy

    def evaluate_dispatch(
        self,
        *,
        data_classification: DataClassification | str | None,
        provider_name: str,
        model_name: str,
        purpose: Purpose | str = Purpose.GENERATION,
        additional_classifications: tuple[DataClassification | str | None, ...] = (),
        organization_id: str | None = None,
        is_test_data: bool = False,
        required_tier: AIProviderTier | str | None = None,
        fallback_from_tier: AIProviderTier | str | None = None,
        is_fallback: bool = False,
    ) -> bool:
        """Check all inputs before each attempt, including history, passages and records."""
        try:
            operation = Purpose(purpose)
            labels = {
                DataClassification(v) for v in (data_classification, *additional_classifications)
            }
            if not provider_name or not model_name or not model_name.strip():
                raise PrivacyPolicyViolationError("Missing provider or model.")
            policy = self._policy(provider_name, model_name, operation)
            tier = AIProviderTier(policy.tier)
            required = AIProviderTier(required_tier) if required_tier is not None else None
            previous = (
                AIProviderTier(fallback_from_tier) if fallback_from_tier is not None else None
            )
            if tier == AIProviderTier.FREE:
                if is_fallback or previous == AIProviderTier.PAID:
                    raise PrivacyPolicyViolationError(
                        "Silent fallback to a free provider is prohibited."
                    )
                if required == AIProviderTier.PAID:
                    raise PrivacyPolicyViolationError("Paid provider required.")
                if organization_id is not None and not (
                    organization_id.strip()
                    and settings.APP_ENV in {"development", "testing"}
                    and self._allow_test is True
                    and is_test_data is True
                    and labels
                    <= {DataClassification.SYNTHETIC_TEST, DataClassification.NON_CONFIDENTIAL_TEST}
                ):
                    raise PrivacyPolicyViolationError(
                        "Free organization use requires test data approval."
                    )
            for label in labels & SENSITIVE_CLASSIFICATIONS:
                if not (
                    tier == AIProviderTier.PAID
                    and policy.approved_for_sensitive_data
                    and policy.review_reference.strip()
                    and (model_name, operation, label) in policy.sensitive_grants
                ):
                    raise PrivacyPolicyViolationError("Sensitive input lacks explicit approval.")
        except (TypeError, ValueError, AttributeError):
            log.warning("privacy_gate_decision", decision="blocked", reason="invalid metadata")
            raise PrivacyPolicyViolationError("Unknown or missing dispatch metadata.") from None
        except PrivacyPolicyViolationError as exc:
            log.warning("privacy_gate_decision", decision="blocked", reason=exc.message)
            raise

        log.info(
            "privacy_gate_decision",
            decision="approved",
            purpose=operation.value,
            tier=tier.value,
            organization_scope=organization_id is not None,
        )
        return True


privacy_gate = PrivacyGateEnforcer()
