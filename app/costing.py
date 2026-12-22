"""Cost per 1,000 invoices: measured compute + modelled LLM cost.

Honesty rules (documentation standard):
- Compute cost is *measured*: actual processing wall time from the load
  test multiplied by a stated compute rate from customer config.
- The deterministic provider used in the measured runs costs US$0 —
  that is a measured fact of the run, not a model.
- Azure OpenAI LLM cost is *modelled*: stated token counts per
  exception/invoice and stated per-token prices from config. It answers
  "what would this cost with a real LLM on exceptions?" without
  pretending we ran one. Verify prices against the customer's Azure
  price sheet at deployment.
- The comparison that matters: bulk-first (LLM only on amber
  exceptions, ~17% of invoices) vs LLM-on-every-invoice.
"""

from __future__ import annotations

from app.config import CustomerConfig


def _assumptions(config: CustomerConfig) -> dict[str, float]:
    defaults = {
        "compute_usd_per_hour": 0.10,
        "llm_input_usd_per_1m_tokens": 2.50,
        "llm_output_usd_per_1m_tokens": 10.00,
        "llm_input_tokens_per_exception": 1800,
        "llm_output_tokens_per_exception": 450,
        "llm_input_tokens_per_invoice_llm_everywhere": 1200,
        "llm_output_tokens_per_invoice_llm_everywhere": 300,
    }
    return {**defaults, **config.cost_assumptions}


def llm_cost_per_exception(config: CustomerConfig) -> float:
    """Modelled Azure OpenAI cost of one agent investigation."""
    a = _assumptions(config)
    return (a["llm_input_tokens_per_exception"] * a["llm_input_usd_per_1m_tokens"]
            + a["llm_output_tokens_per_exception"]
            * a["llm_output_usd_per_1m_tokens"]) / 1_000_000


def llm_cost_per_invoice_everywhere(config: CustomerConfig) -> float:
    """Modelled cost if an LLM extracted/reasoned over every invoice."""
    a = _assumptions(config)
    return (a["llm_input_tokens_per_invoice_llm_everywhere"]
            * a["llm_input_usd_per_1m_tokens"]
            + a["llm_output_tokens_per_invoice_llm_everywhere"]
            * a["llm_output_usd_per_1m_tokens"]) / 1_000_000


def cost_breakdown(n_invoices: int, amber_exceptions: int,
                   processing_seconds: float,
                   config: CustomerConfig) -> dict:
    """Cost per 1,000 invoices from a measured load-test trace."""
    a = _assumptions(config)
    compute_total = processing_seconds / 3600 * a["compute_usd_per_hour"]
    per_1k = 1000 / n_invoices if n_invoices else 0.0
    modelled_llm_total = amber_exceptions * llm_cost_per_exception(config)
    llm_everywhere_total = n_invoices * llm_cost_per_invoice_everywhere(config)
    bulk_first_per_1k = (compute_total + modelled_llm_total) * per_1k
    everywhere_per_1k = (compute_total + llm_everywhere_total) * per_1k
    return {
        "basis": {
            "n_invoices": n_invoices,
            "amber_exceptions": amber_exceptions,
            "amber_rate": round(amber_exceptions / n_invoices, 4) if n_invoices else 0.0,
            "processing_seconds_measured": round(processing_seconds, 3),
        },
        "measured": {
            "compute_total_usd": round(compute_total, 6),
            "compute_per_1k_usd": round(compute_total * per_1k, 6),
            "deterministic_llm_per_1k_usd": 0.0,
            "note": "Compute = measured processing wall time x stated rate. "
                    "Deterministic provider LLM cost is US$0 (measured run).",
        },
        "modelled_azure_openai": {
            "llm_cost_per_exception_usd": round(llm_cost_per_exception(config), 6),
            "llm_exception_total_usd": round(modelled_llm_total, 2),
            "llm_exception_per_1k_usd": round(modelled_llm_total * per_1k, 4),
            "bulk_first_total_per_1k_usd": round(bulk_first_per_1k, 4),
            "llm_everywhere_per_invoice_usd":
                round(llm_cost_per_invoice_everywhere(config), 6),
            "llm_everywhere_total_per_1k_usd": round(everywhere_per_1k, 4),
            "bulk_first_saving_vs_llm_everywhere_pct":
                round((1 - bulk_first_per_1k / everywhere_per_1k) * 100, 1)
                if everywhere_per_1k else 0.0,
            "note": "Modelled from stated token counts/prices in config "
                    "cost_assumptions; not a measured Azure bill.",
        },
        "assumptions": a,
    }
