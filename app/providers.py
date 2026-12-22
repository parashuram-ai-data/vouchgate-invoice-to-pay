"""LLM provider interface: deterministic offline default, Azure OpenAI optional.

Why a provider interface: the agent's reasoning step should be swappable
without touching guardrails, tools, or the human gate. The deterministic
provider is the default because it runs offline with no API keys and makes
evals perfectly reproducible. The Azure OpenAI provider sits behind the
same interface for the Phase 3 comparison eval (same prompts, measured
side by side) and is only used when explicitly configured via environment.

Guardrail: every prompt passes through ``redact`` first. Bank account
numbers, tax ids, and email addresses never leave the system in a prompt,
even to a customer-approved Azure deployment.
"""

from __future__ import annotations

import os
import re
from typing import Protocol

_BANK_RE = re.compile(r"\b\d{8,18}\b")
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_TAX_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z]\d[A-Z]\d\b|\bDE\d{9}\b|\bGB\d{9}\b")


def redact(text: str) -> str:
    """Mask bank accounts, tax ids, and emails before any provider call."""
    text = _EMAIL_RE.sub("[email-redacted]", text)
    text = _TAX_RE.sub("[tax-id-redacted]", text)
    text = _BANK_RE.sub(lambda m: f"****{m.group(0)[-4:]}", text)
    return text


class Provider(Protocol):
    name: str

    def explain(self, prompt: str) -> str:
        """Return a plain-language explanation for an evidence summary."""
        ...


class DeterministicProvider:
    """Offline rule-based explainer: reproducible, zero cost, no keys.

    It does not invent facts — it restates the evidence it was given in
    plain language. That is the honest baseline the Azure OpenAI provider
    must beat in the Phase 3 comparison eval.
    """

    name = "deterministic-offline"

    def explain(self, prompt: str) -> str:
        prompt = redact(prompt)
        lines = [line.strip() for line in prompt.splitlines() if line.strip()]
        return " ".join(lines)


class AzureOpenAIProvider:
    """Azure OpenAI provider, env-gated. Never used unless configured.

    Required env: AZURE_OPENAI_ENDPOINT, AZURE_OPENAI_API_KEY,
    AZURE_OPENAI_DEPLOYMENT. Uses stdlib HTTP so no extra SDK dependency
    is needed for the interface; Phase 3 measures it against the
    deterministic baseline on the same labelled exceptions.
    """

    name = "azure-openai"

    def __init__(self) -> None:
        self.endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT", "")
        self.api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")
        self.deployment = os.environ.get("AZURE_OPENAI_DEPLOYMENT", "")
        if not (self.endpoint and self.api_key and self.deployment):
            raise RuntimeError(
                "Azure OpenAI provider not configured: set AZURE_OPENAI_ENDPOINT, "
                "AZURE_OPENAI_API_KEY and AZURE_OPENAI_DEPLOYMENT, or use the "
                "deterministic offline provider (default)."
            )

    def explain(self, prompt: str) -> str:  # pragma: no cover - needs live Azure
        import json
        import urllib.request

        url = (f"{self.endpoint.rstrip('/')}/openai/deployments/{self.deployment}"
               f"/chat/completions?api-version=2024-10-21")
        body = json.dumps({
            "messages": [
                {"role": "system", "content": "You explain invoice discrepancies "
                 "to accounts-payable approvers in plain language, citing only "
                 "the evidence given. Never recommend paying a red-flag invoice."},
                {"role": "user", "content": redact(prompt)},
            ],
            "temperature": 0,
        }).encode()
        request = urllib.request.Request(
            url, data=body, method="POST",
            headers={"Content-Type": "application/json", "api-key": self.api_key})
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read())
        return payload["choices"][0]["message"]["content"].strip()


def get_provider(name: str | None = None) -> Provider:
    chosen = (name or os.environ.get("VOUCHGATE_PROVIDER", "deterministic")).lower()
    if chosen in ("azure", "azure-openai", "azure_openai"):
        return AzureOpenAIProvider()
    return DeterministicProvider()
