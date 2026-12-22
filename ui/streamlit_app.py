"""Streamlit approval queue + executive dashboard (Phase 3).

The approval queue is the human side of human-in-the-loop; the executive
dashboard section renders the saved 100k load-test summary
(evals/scale_summary_100k.json) through app.roi.dashboard_data so every
number is unit-tested without rendering.

Run: ``.venv/bin/streamlit run ui/streamlit_app.py``

The approver sees invoice vs purchase order vs goods receipt side by
side, the agent's recommendation with confidence and cited evidence, and
decides with one click. All rules are enforced by VouchGateService;
this file is presentation only.
"""

from __future__ import annotations

import streamlit as st

from app.config import load_config
from app.contracts import HumanAction, Role, Signal, User
from app.generator import generate_dataset
from app.roi import dashboard_data
from app.service import VouchGateService


@st.cache_resource
def get_service() -> VouchGateService:
    return VouchGateService(generate_dataset(seed=42, n_invoices=300), load_config())


def executive_dashboard() -> None:
    """Phase 3 executive view: scale, authenticity, cost, ROI.

    Reads the saved load-test summary; if it does not exist yet, tells
    the user the exact command instead of inventing numbers.
    """
    import json
    from pathlib import Path

    st.header("📊 Executive dashboard — 100k scale run")
    summary_path = (Path(__file__).resolve().parent.parent
                    / "evals" / "scale_summary_100k.json")
    if not summary_path.exists():
        st.info("No scale summary yet. Run: "
                "`.venv/bin/python -m app.cli load-test --invoices 100000`")
        return
    summary = json.loads(summary_path.read_text())
    data = dashboard_data(summary, load_config())
    headline = data["headline"]
    cols = st.columns(4)
    cols[0].metric("Invoices", f"{headline['invoices']:,}")
    cols[1].metric("Touchless rate", f"{headline['touchless_rate']:.1%}")
    cols[2].metric("Throughput/min",
                   f"{headline['throughput_per_minute']:,}")
    cols[3].metric("Latency p50/p95 ms",
                   f"{headline['latency_p50_ms']} / {headline['latency_p95_ms']}")
    cols = st.columns(4)
    cols[0].metric("Malicious blocked/escalated",
                   f"{headline['malicious_blocked_or_escalated']:,}/"
                   f"{headline['malicious_injected']:,}")
    cols[1].metric("Malicious green (must be 0)", headline["malicious_green"])
    cols[2].metric("Value blocked (USD equiv)",
                   f"${headline['value_blocked_usd_equiv']:,.0f}")
    cols[3].metric("Cost/1k bulk-first vs LLM-everywhere",
                   f"${headline['cost_per_1k_bulk_first_usd']:.2f} vs "
                   f"${headline['cost_per_1k_llm_everywhere_usd']:.2f}")
    st.caption("Cost/1k: measured compute + modelled Azure OpenAI on "
               "exceptions only; deterministic provider measured at US$0. "
               "ROI below is modelled with assumptions printed.")
    st.subheader("Signals")
    st.table(data["signal_rows"])
    st.subheader("Malicious invoices filtered out, by type")
    st.table(data["malicious_rows"])
    st.subheader("Counts by reason (drill-down filter)")
    reason_filter = st.selectbox(
        "Filter examples by outcome/reason",
        ["all"] + [row["reason"] for row in data["reason_rows"]])
    st.table(data["reason_rows"])
    examples = (data["examples"]["accepted"]
                + data["examples"]["rejected_by_reason"]
                + data["examples"]["malicious_by_type"])
    for example in examples:
        codes = [r["code"] for r in example["reasons"]]
        if reason_filter != "all" and reason_filter not in codes:
            continue
        st.write(f"**{example['invoice_number']}** · {example['vendor']} · "
                 f"{example['amount']} → {example['signal'].upper()} · "
                 f"{', '.join(codes)}")
        for reason in example["reasons"]:
            st.caption(f"{reason['code']}: {reason['evidence']}")
    st.subheader("ROI — modelled, assumptions printed")
    st.json({"assumptions": data["assumptions"],
             "measured_in_run": data["roi"]["measured_in_run"],
             "modelled_annual": data["roi"]["modelled_annual"],
             "cost_decomposition_per_invoice_usd":
                 data["roi"]["cost_decomposition_per_invoice_usd"]})


def main() -> None:
    st.set_page_config(page_title="VouchGate approval queue", layout="wide")
    st.title("🛡️ VouchGate — approval queue")
    st.caption("Simulated customer: Northgate Manufacturing · agent recommends, "
               "human decides · red is a hard stop for every role")

    view = st.sidebar.radio("View", ["Approval queue", "Executive dashboard"])
    if view == "Executive dashboard":
        executive_dashboard()
        return
    service = get_service()
    with st.sidebar:
        name = st.text_input("Your name", value="priya.ap")
        role = st.selectbox("Role", [r.value for r in Role], index=1)
        user = User(name=name, role=Role(role))
        st.metric("Audit events", len(service.audit))
        st.metric("Postings", len(service.erp.postings))

    signal = st.radio("Queue", [s.value for s in Signal], index=1, horizontal=True)
    try:
        rows = service.queue(user, Signal(signal))
    except Exception as exc:  # role denial shown plainly
        st.error(str(exc))
        return
    st.write(f"{len(rows)} invoice(s) in the {signal} queue")
    if not rows:
        return
    labels = {f"{r['invoice_number']} · {r['vendor']} · "
              f"{r['amount']:,.2f} {r['currency']} · {','.join(r['reasons'])}":
              r["submission_id"] for r in rows}
    chosen = st.selectbox("Invoice", list(labels))
    submission_id = labels[chosen]

    if st.button("Run agent investigation"):
        try:
            service.investigate(user, submission_id)
        except Exception as exc:
            st.error(str(exc))

    pack = service.evidence_pack(user, submission_id)
    col_invoice, col_po, col_receipt = st.columns(3)
    with col_invoice:
        st.subheader("Invoice")
        st.json(pack["invoice"])
    with col_po:
        st.subheader("Purchase order")
        st.json(pack["purchase_order"] or {"detail": "No PO on invoice"})
    with col_receipt:
        st.subheader("Goods receipt")
        st.json(pack["goods_receipt"] or {"detail": "No receipt recorded"})

    recommendation = pack["recommendation"]
    if recommendation:
        st.subheader("Agent recommendation")
        st.write(f"**{recommendation['action']}** · confidence "
                 f"{recommendation['confidence']:.0%}"
                 + (" · ⚠️ escalated (low confidence)"
                    if recommendation["escalated"] else ""))
        st.write(recommendation["explanation"])
        for item in recommendation["evidence"]:
            st.write(f"- [{item['source']}] {item['citation']}: {item['detail']}")
        with st.expander("Draft vendor message (sent only by a human)"):
            st.text(recommendation["draft_vendor_message"])

    reason = st.text_input("Decision reason", value="")
    col_approve, col_reject, col_hold = st.columns(3)
    for column, action in ((col_approve, HumanAction.APPROVE),
                           (col_reject, HumanAction.REJECT),
                           (col_hold, HumanAction.HOLD)):
        with column:
            if st.button(action.value.capitalize(), key=action.value):
                try:
                    result = service.decide(user, submission_id, action, reason)
                    st.success(f"Status: {result['status']}")
                    if result["posting"]:
                        st.json(result["posting"])
                except Exception as exc:
                    st.error(str(exc))

    with st.expander("Audit trail for this invoice"):
        st.json(pack["audit_trail"])


if __name__ == "__main__":
    main()
