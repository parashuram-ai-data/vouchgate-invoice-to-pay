"""Per-customer configuration: tolerances, thresholds, tax, rates.

In a real FDE deployment these values come from discovery with the
customer's finance team, not from code. Keeping them in config means
the same engine deploys to the next customer by changing one file.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field


class CustomerConfig(BaseModel):
    customer_name: str
    price_tolerance_pct: float = 1.0
    price_tolerance_abs: float = 10.0
    inflated_price_red_pct: float = 10.0
    arithmetic_tolerance_abs: float = 0.05
    altered_total_red_pct: float = 5.0
    approval_thresholds: dict[str, float] = Field(
        default_factory=lambda: {"USD": 50000.0, "EUR": 46000.0, "GBP": 40000.0, "INR": 4200000.0}
    )
    expected_tax_rates: dict[str, float] = Field(
        default_factory=lambda: {"IN": 0.18, "DE": 0.19, "GB": 0.20, "US": 0.08}
    )
    duplicate_window_days: int = 30
    split_window_days: int = 3
    low_confidence_threshold: float = 0.8
    exception_rates: dict[str, float] = Field(default_factory=dict)
    roi_assumptions: dict[str, float] = Field(default_factory=dict)
    # Phase 2: human-approval controls, agreed with the customer in discovery.
    dual_approval_thresholds: dict[str, float] = Field(
        default_factory=lambda: {"USD": 100000.0, "EUR": 92000.0,
                                 "GBP": 80000.0, "INR": 8400000.0}
    )
    bank_change_cooling_off_days: int = 3
    agent_low_confidence_threshold: float = 0.7
    roles: dict[str, list[str]] = Field(default_factory=dict)
    # Phase 3: costing assumptions, agreed/printed — never hidden in code.
    # LLM token prices are stated assumptions for a GPT-4o-class Azure
    # OpenAI deployment; verify against the customer's Azure price sheet
    # at deployment time. FX rates convert invoice values to USD
    # equivalents for reporting only (modelled, labelled as such).
    cost_assumptions: dict[str, float] = Field(default_factory=dict)
    fx_to_usd: dict[str, float] = Field(
        default_factory=lambda: {"USD": 1.0, "EUR": 1.087, "GBP": 1.266,
                                 "INR": 0.0125})

    def threshold_for(self, currency: str | None) -> float:
        return self.approval_thresholds.get(currency or "USD", 50000.0)

    def dual_threshold_for(self, currency: str | None) -> float:
        return self.dual_approval_thresholds.get(currency or "USD", 100000.0)


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "northgate.json"


def load_config(path: str | Path | None = None) -> CustomerConfig:
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    return CustomerConfig.model_validate(json.loads(config_path.read_text()))
