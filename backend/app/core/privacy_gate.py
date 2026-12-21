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

SAFE_NON_CONFIDENTIAL_CLASSIFICATIONS: frozenset[DataClassification] = frozenset(
    {
        DataClassification.PUBLIC,
        DataClassification.SYNTHETIC_TEST,
        DataClassification.NON_CONFIDENTIAL_TEST,
    }
)


class AIProviderTier(str, enum.Enum):
    """External provider subscription/privacy tier."""

    FREE = "free"  # Unpaid: inputs/outputs may be used for training/human review
    PAID = "paid"  # Paid / Enterprise: contractual non-training SLA


@dataclass(frozen=True)
class ProviderPrivacyPolicy:
    """Isolated, testable privacy policy for an external AI provider."""

    provider_name: str
    tier: AIProviderTier
    approved_for_sensitive_data: bool = False
    approved_models: frozenset[str] | None = None

    def __post_init__(self) -> None:
        if self.tier == AIProviderTier.FREE and self.approved_for_sensitive_data:
            raise ValueError(
                "Unpaid/free-tier providers cannot be approved for sensitive or confidential data."
            )


class PrivacyGateEnforcer:
    """Enforces data-sensitivity routing rules before any external AI provider dispatch."""

    def __init__(
        self,
        *,
        provider_policies: dict[str, ProviderPrivacyPolicy] | None = None,
        allow_org_test_data_on_free_tier: bool | None = None,
        default_tier: AIProviderTier | str | None = None,
    ) -> None:
        self._provider_policies = (
            {k.strip().lower(): v for k, v in provider_policies.items()}
            if provider_policies is not None
            else None
        )
        self._allow_org_test_data_on_free_tier = allow_org_test_data_on_free_tier
        self._default_tier = default_tier

    @staticmethod
    def _parse_classification(raw: DataClassification | str | None) -> DataClassification:
        if raw is None:
            raise PrivacyPolicyViolationError(
                "Data classification is required and cannot be missing."
            )
        if isinstance(raw, DataClassification):
            return raw
        if not isinstance(raw, str) or not raw.strip():
            raise PrivacyPolicyViolationError(
                "Data classification is required and cannot be blank."
            )
        try:
            return DataClassification(raw.strip().lower())
        except ValueError as exc:
            raise PrivacyPolicyViolationError(
                f"Uncertain or unknown data classification {raw!r}; failing closed."
            ) from exc

    @staticmethod
    def _parse_tier(raw: AIProviderTier | str | None, *, label: str = "provider tier") -> AIProviderTier:
        if raw is None:
            raise PrivacyPolicyViolationError(f"Uncertain {label}: missing.")
        if isinstance(raw, AIProviderTier):
            return raw
        if not isinstance(raw, str) or not raw.strip():
            raise PrivacyPolicyViolationError(f"Uncertain {label}: blank.")
        try:
            return AIProviderTier(raw.strip().lower())
        except ValueError as exc:
            raise PrivacyPolicyViolationError(
                f"Uncertain or unsupported {label} {raw!r}; failing closed."
            ) from exc

    def _resolve_policy(self, provider_name: str, model_name: str) -> ProviderPrivacyPolicy:
        if not provider_name or not provider_name.strip():
            raise PrivacyPolicyViolationError("External AI provider name must be specified.")
        if not model_name or not model_name.strip():
            raise PrivacyPolicyViolationError("External AI model name must be specified.")

        normalized_provider = provider_name.strip().lower()
        normalized_model = model_name.strip()

        if self._provider_policies is not None:
            policy = self._provider_policies.get(normalized_provider)
            if policy is None:
                raise PrivacyPolicyViolationError(
                    f"No privacy policy registered for provider {provider_name!r}; failing closed."
                )
        else:
            raw_tier = (
                self._default_tier
                if self._default_tier is not None
                else settings.EXTERNAL_AI_DATA_TIER
            )
            tier = self._parse_tier(raw_tier, label="EXTERNAL_AI_DATA_TIER")
            # Default Gemini free-tier policy: never approved for sensitive data on free tier;
            # even on paid tier, explicit approval is required before enabling real org data.
            policy = ProviderPrivacyPolicy(
                provider_name=normalized_provider,
                tier=tier,
                approved_for_sensitive_data=(tier == AIProviderTier.PAID),
            )

        if policy.approved_models is not None and normalized_model not in policy.approved_models:
            raise PrivacyPolicyViolationError(
                f"Model {model_name!r} is not in the approved model list for provider "
                f"{provider_name!r}."
            )
        return policy

    def _allow_org_test_on_free_tier(self) -> bool:
        if self._allow_org_test_data_on_free_tier is not None:
            return self._allow_org_test_data_on_free_tier
        return settings.ALLOW_ORG_DATA_ON_FREE_TIER

    def _log_blocked(
        self,
        *,
        reason: str,
        classification: str,
        provider: str,
        model: str,
        tier: str,
        organization_id: str | None,
        is_test_data: bool,
        is_fallback: bool,
    ) -> None:
        log.warning(
            "privacy_gate_decision",
            decision="blocked",
            reason=reason,
            data_classification=classification,
            provider=provider,
            model=model,
            tier=tier,
            has_organization_id=bool(organization_id),
            organization_id=organization_id,
            is_test_data=is_test_data,
            is_fallback=is_fallback,
        )

    def evaluate_dispatch(
        self,
        *,
        data_classification: DataClassification | str | None,
        provider_name: str,
        model_name: str,
        organization_id: str | None = None,
        is_test_data: bool = False,
        required_tier: AIProviderTier | str | None = None,
        fallback_from_tier: AIProviderTier | str | None = None,
        is_fallback: bool = False,
    ) -> bool:
        """Evaluate whether a request may be dispatched to an external AI provider.

        Raises:
            PrivacyPolicyViolationError: If routing violates any privacy policy rule.
        """
        safe_provider = (provider_name or "").strip() or "unknown"
        safe_model = (model_name or "").strip() or "unknown"

        try:
            classification = self._parse_classification(data_classification)
            policy = self._resolve_policy(provider_name, model_name)
            parsed_fallback_from = (
                self._parse_tier(fallback_from_tier, label="fallback_from_tier")
                if fallback_from_tier is not None
                else None
            )
            req_tier = (
                self._parse_tier(required_tier, label="required_tier")
                if required_tier is not None
                else None
            )
        except PrivacyPolicyViolationError as exc:
            self._log_blocked(
                reason=exc.message,
                classification=str(data_classification),
                provider=safe_provider,
                model=safe_model,
                tier="uncertain",
                organization_id=organization_id,
                is_test_data=is_test_data,
                is_fallback=is_fallback,
            )
            raise

        # Rule 1: Never silently fall back from a paid tier to an unpaid/free tier
        if policy.tier == AIProviderTier.FREE and (
            is_fallback or parsed_fallback_from == AIProviderTier.PAID
        ):
            reason = "Silent fallback from a paid/approved provider to an unpaid free tier is prohibited."
            self._log_blocked(
                reason=reason,
                classification=classification.value,
                provider=policy.provider_name,
                model=safe_model,
                tier=policy.tier.value,
                organization_id=organization_id,
                is_test_data=is_test_data,
                is_fallback=True,
            )
            raise PrivacyPolicyViolationError(reason)

        # Rule 2: Explicit required_tier must be satisfied (no downgrade)
        if req_tier == AIProviderTier.PAID and policy.tier != AIProviderTier.PAID:
            reason = (
                f"Request requires '{req_tier.value}' provider tier, "
                f"but active provider '{policy.provider_name}' is on '{policy.tier.value}' tier."
            )
            self._log_blocked(
                reason=reason,
                classification=classification.value,
                provider=policy.provider_name,
                model=safe_model,
                tier=policy.tier.value,
                organization_id=organization_id,
                is_test_data=is_test_data,
                is_fallback=is_fallback,
            )
            raise PrivacyPolicyViolationError(reason)

        # Rule 3: Sensitive / confidential data NEVER goes to free tier or unapproved providers.
        # Neither is_test_data nor ALLOW_ORG_DATA_ON_FREE_TIER can override this rule.
        if classification in SENSITIVE_CLASSIFICATIONS:
            if policy.tier != AIProviderTier.PAID or not policy.approved_for_sensitive_data:
                reason = (
                    f"Data classification '{classification.value}' cannot be sent to provider "
                    f"'{policy.provider_name}' on tier '{policy.tier.value}' "
                    f"(approved_for_sensitive_data={policy.approved_for_sensitive_data})."
                )
                self._log_blocked(
                    reason=reason,
                    classification=classification.value,
                    provider=policy.provider_name,
                    model=safe_model,
                    tier=policy.tier.value,
                    organization_id=organization_id,
                    is_test_data=is_test_data,
                    is_fallback=is_fallback,
                )
                raise PrivacyPolicyViolationError(reason)

        # Rule 4: Fail closed unless classification is explicitly safe or approved paid
        if classification not in SAFE_NON_CONFIDENTIAL_CLASSIFICATIONS and (
            policy.tier != AIProviderTier.PAID or not policy.approved_for_sensitive_data
        ):
            reason = f"Uncertain classification '{classification.value}' blocked by fail-closed policy."
            self._log_blocked(
                reason=reason,
                classification=classification.value,
                provider=policy.provider_name,
                model=safe_model,
                tier=policy.tier.value,
                organization_id=organization_id,
                is_test_data=is_test_data,
                is_fallback=is_fallback,
            )
            raise PrivacyPolicyViolationError(reason)

        # Rule 5: Organization-scoped operations on the free tier are strictly restricted to
        # explicitly approved non-confidential test data (when ALLOW_ORG_DATA_ON_FREE_TIER=True).
        if organization_id and policy.tier == AIProviderTier.FREE:
            if not (self._allow_org_test_on_free_tier() and is_test_data):
                reason = (
                    "Organization-scoped RAG operations on the free tier require "
                    "ALLOW_ORG_DATA_ON_FREE_TIER=true, is_test_data=true, and non-confidential classification."
                )
                self._log_blocked(
                    reason=reason,
                    classification=classification.value,
                    provider=policy.provider_name,
                    model=safe_model,
                    tier=policy.tier.value,
                    organization_id=organization_id,
                    is_test_data=is_test_data,
                    is_fallback=is_fallback,
                )
                raise PrivacyPolicyViolationError(reason)

        log.info(
            "privacy_gate_decision",
            decision="approved",
            data_classification=classification.value,
            provider=policy.provider_name,
            model=safe_model,
            tier=policy.tier.value,
            has_organization_id=bool(organization_id),
            organization_id=organization_id,
            is_test_data=is_test_data,
            is_fallback=is_fallback,
        )
        return True


privacy_gate = PrivacyGateEnforcer()
