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
    Purpose,
)


# 1. Public non-confidential test data
def test_1_public_non_confidential_test_data_allowed_on_free_tier() -> None:
    """Public and non-confidential test data are allowed on free tier outside org scope."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    assert (
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
        )
        is True
    )

    assert (
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.NON_CONFIDENTIAL_TEST,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
            is_test_data=True,
        )
        is True
    )


# 2. Synthetic development data
def test_2_synthetic_development_data_allowed_on_free_tier() -> None:
    """Synthetic development data is permitted on free tier (and org scope if explicitly enabled)."""
    enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=False,
    )
    assert (
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.SYNTHETIC_TEST,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
            is_test_data=True,
        )
        is True
    )

    org_test_enforcer = PrivacyGateEnforcer(
        default_tier=AIProviderTier.FREE,
        allow_org_test_data_on_free_tier=True,
    )
    assert (
        org_test_enforcer.evaluate_dispatch(
            data_classification=DataClassification.SYNTHETIC_TEST,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
            organization_id="org-synthetic-demo",
            is_test_data=True,
        )
        is True
    )


# 3. Sensitive personal data
def test_3_sensitive_personal_data_blocked_on_free_tier() -> None:
    """Personal sensitive data / PII MUST always be blocked on unpaid free tier."""
    enforcer = PrivacyGateEnforcer(default_tier=AIProviderTier.FREE)

    with pytest.raises(PrivacyPolicyViolationError) as exc_info:
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.PERSONAL_SENSITIVE,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
        )


def test_7b_uncertain_tier_or_unregistered_provider_fails_closed() -> None:
    """Unknown tier, missing provider/model, or unregistered provider must fail closed."""
    bad_tier_enforcer = PrivacyGateEnforcer(default_tier="enterprise_unknown")
    with pytest.raises(PrivacyPolicyViolationError):
        bad_tier_enforcer.evaluate_dispatch(
            data_classification=DataClassification.PUBLIC,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
        )

    strict_registry = PrivacyGateEnforcer(
        provider_policies={
            "gemini": ProviderPrivacyPolicy(
                provider_name="gemini",
                tier=AIProviderTier.PAID,
                approved_for_sensitive_data=False,  # unapproved paid policy must fail closed
                approved_models=frozenset({"gemini-3.6-flash"}),
            )
        }
    )
    with pytest.raises(PrivacyPolicyViolationError):
        strict_registry.evaluate_dispatch(
            data_classification=DataClassification.ORGANIZATION_CONFIDENTIAL,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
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
            model_name="gemini-3.6-flash",
            fallback_from_tier=AIProviderTier.PAID,
            is_fallback=True,
        )

    assert "Silent fallback" in str(exc_info.value)

    with pytest.raises(PrivacyPolicyViolationError):
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.SYNTHETIC_TEST,
            provider_name="gemini",
            model_name="gemini-3.6-flash",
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
                approved_models=frozenset({"gemini-3.6-flash"}),
                review_reference="synthetic-review",
                sensitive_grants=frozenset(
                    {
                        (
                            "gemini-3.6-flash",
                            Purpose.GENERATION,
                            DataClassification.ORGANIZATION_CONFIDENTIAL,
                        ),
                    }
                ),
            )
        }
    )

    assert (
        enforcer.evaluate_dispatch(
            data_classification=DataClassification.ORGANIZATION_CONFIDENTIAL,
            provider_name="gemini-enterprise",
            model_name="gemini-3.6-flash",
            organization_id="org-1",
            required_tier=AIProviderTier.PAID,
        )
        is True
    )


@pytest.mark.parametrize("tier", ["free", "paid"])
@pytest.mark.parametrize(
    "model,purpose", [("gemini-embedding-001", "embedding"), ("gemini-3.6-flash", "generation")]
)
def test_mixed_inputs_require_approval_for_every_label(tier, model, purpose):
    gate = PrivacyGateEnforcer(default_tier=tier, allow_org_test_data_on_free_tier=True)
    args = {
        "provider_name": "gemini",
        "model_name": model,
        "purpose": purpose,
        "data_classification": "synthetic_test",
        "is_test_data": True,
        "organization_id": "org",
    }
    assert gate.evaluate_dispatch(**args)
    for extra in ["personal_sensitive", "organization_confidential", "restricted", None, "unknown"]:
        with pytest.raises(PrivacyPolicyViolationError):
            gate.evaluate_dispatch(**args, additional_classifications=(extra,))


@pytest.mark.parametrize(
    "provider,model,purpose",
    [
        ("unknown", "gemini-3.6-flash", "generation"),
        ("gemini", "unknown", "generation"),
        ("gemini", "gemini-embedding-001", "generation"),
        ("gemini", "gemini-3.6-flash", "embedding"),
        ("gemini", "gemini-3.6-flash", "unregistered"),
    ],
)
def test_default_policy_rejects_unknown_dispatch(provider, model, purpose):
    with pytest.raises(PrivacyPolicyViolationError):
        PrivacyGateEnforcer(default_tier="paid").evaluate_dispatch(
            provider_name=provider, model_name=model, purpose=purpose, data_classification="public"
        )


def test_review_cannot_be_reused_for_a_different_purpose_or_label():
    policy = ProviderPrivacyPolicy(
        "test",
        AIProviderTier.PAID,
        frozenset({"a", "b"}),
        True,
        frozenset({("a", Purpose.GENERATION, DataClassification.PERSONAL_SENSITIVE)}),
        "example-review",
    )
    gate = PrivacyGateEnforcer(provider_policies={"test": policy})
    args = {"provider_name": "test", "model_name": "a", "data_classification": "personal_sensitive"}
    assert gate.evaluate_dispatch(**args)
    for override in [
        {"purpose": "embedding"},
        {"model_name": "b"},
        {"additional_classifications": ("restricted",)},
    ]:
        with pytest.raises(PrivacyPolicyViolationError):
            gate.evaluate_dispatch(**(args | override))


def test_untrusted_labels_are_not_logged():
    from structlog.testing import capture_logs

    with capture_logs() as logs, pytest.raises(PrivacyPolicyViolationError):
        PrivacyGateEnforcer().evaluate_dispatch(
            provider_name="gemini",
            model_name="gemini-3.6-flash",
            data_classification="secret text",
            organization_id="private-company",
        )
    assert logs[0]["decision"] == "blocked"
    assert "secret text" not in str(logs) and "private-company" not in str(logs)
