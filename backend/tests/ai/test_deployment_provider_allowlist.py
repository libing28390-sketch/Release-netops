from __future__ import annotations

from ai.api import security as security_api
from ai.security.gateway import AISecurityGateway, SecurityPolicy
from api.knowledge_contracts import SecurityPolicyUpdateRequest
from core.config import settings


def test_persisted_provider_policy_cannot_expand_deployment_allowlist(isolated_db, monkeypatch):
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "EXTERNAL_AI_ENABLED", True)
    monkeypatch.setattr(settings, "AI_KILL_SWITCH", False)
    monkeypatch.setattr(settings, "AI_PROVIDER_ALLOWLIST", "deepseek")

    gateway = AISecurityGateway(enforce_deployment_flags=True)
    monkeypatch.setattr(security_api, "ai_security_gateway", gateway)
    payload = SecurityPolicyUpdateRequest(
        external_ai_enabled=True,
        allowed_provider_types=["deepseek", "openai"],
    )
    user = {"username": "policy-test", "tenant_id": "tenant-default"}

    security_api.update_security_policy(payload, user=user)

    # Read back the active DB policy as a new worker would, then assert the
    # deployment allowlist still caps it at request time.
    gateway.install_policy(SecurityPolicy())
    security_api.load_persisted_security_policy()
    assert gateway.policy.allowed_provider_types == ("deepseek", "openai")
    assert gateway.effective_policy().allowed_provider_types == ("deepseek",)
