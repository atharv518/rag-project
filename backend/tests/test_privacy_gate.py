"""
tests/test_privacy_gate.py

Automated security tests proving that the Critical Privacy Gate enforces
data-sensitivity rules, fails closed on uncertainty, blocks config-override
bypasses, and prevents silent fallback to unpaid external AI providers.
"""

from __future__ import annotations

import pytest

from app.core.errors import PrivacyPolicyViolationError
from app.core.privacy_gate import (
    AIProviderTier,
    DataClassification,
    PrivacyGateEnforcer,
    ProviderPrivacyPolicy,
)


# 1. Public non-confidential test data
def test_1_public_non_confidential_test_data_allowed_on_free_tier() -> None:
    """Public and non-confidential test data are allowed on free tier outside org scope."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    assert enforcer.evaluate_dispatch(
        data_classification=DataClassification.PUBLIC,
        provider_name="gemini",
        model_name="gemini-2.0-flash",
    ) is True

    assert enforcer.evaluate_dispatch(
        data_classification=DataClassification.NON_CONFIDENTIAL_TEST,
        provider_name="gemini",
        model_name="gemini-2.0-flash",
        is_test_data=True,
    ) is True


# 2. Synthetic development data
def test_2_synthetic_development_data_allowed_on_free_tier() -> None:
    """Synthetic development data is permitted on free tier (and org scope if explicitly enabled)."""
    enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=False,
    )
    assert enforcer.evaluate_dispatch(
        data_classification=DataClassification.SYNTHETIC_TEST,
        provider_name="gemini",
        model_name="gemini-2.0-flash",
        is_test_data=True,
    ) is True

    org_test_enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=True,
    )
    assert org_test_enforcer.evaluate_dispatch(
        data_classification=DataClassification.SYNTHETIC_TEST,
        provider_name="gemini",
        model_name="gemini-2.0-flash",
        organization_id="org-synthetic-demo",
        is_test_data=True,
    ) is True


# 3. Sensitive personal data
def test_3_sensitive_personal_data_blocked_on_free_tier() -> None:
    """Personal sensitive data / PII MUST always be blocked on unpaid free tier."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    with pytest.raises(PrivacyPolicyViolationError) as exc_info:
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.PERSONAL_SENSITIVE,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            is_test_data=False,
        )

    assert exc_info.value.status_code == 403
    assert exc_info.value.error_code == "PRIVACY_POLICY_VIOLATION"


# 4. Confidential organizational data
@pytest.mark.parametrize(
    "classification",
    [
        DataClassification.ORGANIZATION_CONFIDENTIAL,
        DataClassification.RESTRICTED,
    ],
)
def test_4_confidential_organizational_data_blocked_on_free_tier(
    classification: DataClassification,
) -> None:
    """Confidential and restricted organizational data MUST be blocked on free tier."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    with pytest.raises(PrivacyPolicyViolationError) as exc_info:
        enforcer.evaluate_dispatch(
            data_classification=classification,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            organization_id="org-12345",
            is_test_data=False,
        )

    assert exc_info.value.status_code == 403


# 5. Organization-scoped test data with sensitive classification
@pytest.mark.parametrize(
    "classification",
    [
        DataClassification.ORGANIZATION_CONFIDENTIAL,
        DataClassification.PERSONAL_SENSITIVE,
        DataClassification.RESTRICTED,
    ],
)
def test_5_org_test_data_with_sensitive_classification_blocked(
    classification: DataClassification,
) -> None:
    """is_test_data=True MUST NEVER override a sensitive or confidential classification."""
    enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=False,
    )

    with pytest.raises(PrivacyPolicyViolationError) as exc_info:
        enforcer.evaluate_dispatch(
            data_classification=classification,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            organization_id="org-test-1",
            is_test_data=True,
        )

    assert exc_info.value.status_code == 403


# 6. Attempts to bypass the gate using configuration overrides
@pytest.mark.parametrize(
    "classification",
    [
        DataClassification.ORGANIZATION_CONFIDENTIAL,
        DataClassification.PERSONAL_SENSITIVE,
        DataClassification.RESTRICTED,
    ],
)
def test_6_config_override_cannot_bypass_sensitive_data_restriction(
    classification: DataClassification,
) -> None:
    """ALLOW_ORG_DATA_ON_FREE_TIER=True + is_test_data=True MUST NEVER allow sensitive data on free tier."""
    enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=True,
    )

    with pytest.raises(PrivacyPolicyViolationError):
        enforcer.evaluate_dispatch(
            data_classification=classification,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            organization_id="org-bypass-attempt",
            is_test_data=True,
        )


def test_6b_org_public_with_is_test_data_blocked_when_flag_disabled() -> None:
    """Even public/non-confidential org request with is_test_data=True fails when flag is False."""
    enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=False,
    )

    with pytest.raises(PrivacyPolicyViolationError):
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            organization_id="org-secret-corp",
            is_test_data=True,
        )


def test_6c_free_tier_policy_cannot_be_marked_approved_for_sensitive_data() -> None:
    """ProviderPrivacyPolicy itself rejects approving a free-tier provider for sensitive data."""
    with pytest.raises(ValueError):
        ProviderPrivacyPolicy(
            provider_name="gemini",
            tier=AIProviderTier.FREE,
            approved_for_sensitive_data=True,
        )


# 7. Missing or unknown classification / uncertain policy
@pytest.mark.parametrize("bad_classification", [None, "", "   ", "confidential_ish", "unknown"])
def test_7_missing_or_unknown_classification_fails_closed(bad_classification: str | None) -> None:
    """Missing, blank, or unknown data classifications must fail closed."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.PAID)

    with pytest.raises(PrivacyPolicyViolationError):
        enforcer.evaluate_dispatch(
            data_classification=bad_classification,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
        )


def test_7b_uncertain_tier_or_unregistered_provider_fails_closed() -> None:
    """Unknown tier, missing provider/model, or unregistered provider must fail closed."""
    bad_tier_enforcer = PrivacyGateEnforcer(default_tier="enterprise_unknown")
    with pytest.raises(PrivacyPolicyViolationError):
        bad_tier_enforcer.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
        )

    strict_registry = PrivacyGateEnforcer(
        provider_policies={
            "gemini": ProviderPrivacyPolicy(
                provider_name="gemini",
                tier=AIProviderTier.PAID,
                approved_for_sensitive_data=False,  # unapproved paid policy must fail closed
                approved_models=frozenset({"gemini-2.0-flash"}),
            )
        }
    )
    with pytest.raises(PrivacyPolicyViolationError):
        strict_registry.evaluate_dispatch(
            data_classification=DataClassification.ORGANIZATION_CONFIDENTIAL,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            organization_id="org-1",
        )

    with pytest.raises(PrivacyPolicyViolationError):
        strict_registry.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="unknown-provider",
            model_name="some-model",
        )


# 8. Provider fallback attempts
def test_8_silent_fallback_from_paid_to_free_blocked() -> None:
    """Fallback from paid provider to unpaid free provider must ALWAYS be blocked."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    with pytest.raises(PrivacyPolicyViolationError) as exc_info:
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            fallback_from_tier=AIProviderTier.PAID,
            is_fallback=True,
        )

    assert "Silent fallback" in str(exc_info.value)

    with pytest.raises(PrivacyPolicyViolationError):
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.SYNTHETIC_TEST,
            provider_name="gemini",
            model_name="gemini-2.0-flash",
            required_tier=AIProviderTier.PAID,
        )


def test_8b_approved_paid_provider_allows_confidential_org_data() -> None:
    """Explicitly approved paid provider permits confidential org data when no fallback occurs."""
    enforcer = PrivacyGateEnforcer(
        provider_policies={
            "gemini-enterprise": ProviderPrivacyPolicy(
                provider_name="gemini-enterprise",
                tier=AIProviderTier.PAID,
                approved_for_sensitive_data=True,
                approved_models=frozenset({"gemini-2.0-flash"}),
            )
        }
    )

    assert enforcer.evaluate_dispatch(
        data_classification=DataClassification.ORGANIZATION_CONFIDENTIAL,
        provider_name="gemini-enterprise",
        model_name="gemini-2.0-flash",
        organization_id="org-1",
        required_tier=AIProviderTier.PAID,
    ) is True
