"""Green / amber / red routing — where automation stops and humans decide.

🟢 Green: clean match, known vendor, unchanged bank details, below
threshold → touchless-ready.
🟡 Amber: a discrepancy a human must judge (price/quantity/tax/partial,
missing PO, above threshold) → payment hold, exception queue with
evidence. The agent will recommend; the human decides (Phase 2).
🔴 Red: suspected fraud or unverifiable delivery → hard stop. Never
paid automatically, ever. Admin verification required.
"""

from __future__ import annotations

from app.contracts import Finding, ReasonCode, Severity, Signal


def route(findings: list[Finding]) -> tuple[Signal, list[Finding]]:
    # Most severe finding first, so evidence packs lead with the hard stop.
    order = {Severity.RED: 0, Severity.AMBER: 1, Severity.INFO: 2}
    findings = sorted(findings, key=lambda f: order[f.severity])
    if any(f.severity is Severity.RED for f in findings):
        return Signal.RED, findings
    if findings:
        return Signal.AMBER, findings
    return Signal.GREEN, [Finding(
        reason=ReasonCode.CLEAN_MATCH, severity=Severity.INFO,
        evidence="3-way match within tolerance; vendor and bank details verified; "
                 "below approval threshold.")]
