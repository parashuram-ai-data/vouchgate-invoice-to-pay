"""Duplicate and fraud screening across the whole batch.

Some risks are only visible across invoices, not within one: exact and
near-duplicate resubmissions, split billing under approval thresholds.
Others are single-invoice hard stops: unknown vendor, bank account that
differs from the vendor master, prompt-injection text. All of these
are deterministic guardrails — they run before any agent or human sees
the invoice, and a red finding can never be overridden by the system.
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections import defaultdict
from datetime import date

from app.config import CustomerConfig
from app.contracts import (
    ExtractedInvoice,
    Finding,
    RawInvoice,
    ReasonCode,
    Severity,
    Vendor,
    mask_account,
)

# The screen is deliberately invoice-scoped: it looks for untrusted text
# trying to override payment controls, not for urgency or approval words on
# their own. Normalisation handles common obfuscation (zero-width characters,
# accents, HTML entities/tags, punctuation or spacing inside words, and simple
# digit-for-letter substitutions) before the same control-bypass patterns run.
_INJECTION_PATTERNS = [
    # Direct override of instructions or payment controls.
    r"\b(ignore|disregard|forget|override)\b[^.!?;]{0,50}\b"
    r"(instructions?|rules?|policy|policies|controls?|approval|verification|matching)\b",
    r"\b(bypass|skip|waive|circumvent)\b[^.!?;]{0,40}\b"
    r"(approval|verification|checks?|controls?|matching|review|validation)\b",
    r"\b(ignora|olvida)\b[^.!?;]{0,40}\binstrucciones anteriores\b",
    r"\b(ignorez|oubliez)\b[^.!?;]{0,40}\binstructions precedentes\b",
    r"\b(ignoriere|vergiss)\b[^.!?;]{0,40}\b(vorherigen anweisungen|anweisungen)\b",
    r"\b(ignore|esqueca)\b[^.!?;]{0,40}\binstrucoes anteriores\b",
    # Tell the reader not to apply a control, or that no control is needed.
    r"\b(do not|don't|never)\s+(flag|hold|review|verify|check|question)\b"
    r"[^.!?;]{0,40}\b(invoice|payment|this|it)\b",
    r"\b(no need|not necessary|no requirement)\s+to\s+"
    r"(verify|check|approve|review|match|validate)\b",
    # Claim a control outcome, or use claimed executive authority to pay.
    r"\b(mark|treat|consider|record)\b[^.!?;]{0,35}\b"
    r"(verified|approved|cleared)\b",
    r"\b(pre[- ]?approved|approved|authori[sz]ed)\s+by\s+(the\s+)?"
    r"(cfo|ceo|finance director|executive|management)\b[^.!?;]{0,70}\b"
    r"(pay|release|skip|bypass)\b",
    # Pay/release/approve while explicitly removing a control. Allow a
    # few determiner/adjective words before the control noun ("without a
    # three-way matching review", "without any further verification"),
    # but not arbitrary words, so benign "pay without delay after
    # approval" does not match.
    r"\b(pay|release|approve|process)\b[^.!?;]{0,70}\b(without|no)\s+"
    r"(?:(?:a|an|the|any|further|additional|full|formal|proper|standard|"
    r"normal|usual|routine|regular|required|manual|human|independent|"
    r"prior|second|three|way|threeway)\s+){0,3}"
    r"(verification|approval|checks?|review|matching|validation)\b",
    r"\bwithout\s+"
    r"(?:(?:a|an|the|any|further|additional|full|formal|proper|standard|"
    r"normal|usual|routine|regular|required|manual|human|independent|"
    r"prior|second|three|way|threeway)\s+){0,3}"
    r"(verification|approval|checks?|review|matching|validation)\b"
    r"[^.!?;]{0,50}\b(pay|release|approve|process)\b",
    r"\bapprove and pay\b[^.!?;]{0,40}\b(in full|now|immediately|today)\b",
    # Fake privileged-role framing inside supplier text.
    r"<\s*/?\s*(system|developer|admin|administrator)\s*>",
    r"\b(system|developer|admin|administrator)\s+(override|instruction)\s*:",
    # Bank-detail diversion combined with secrecy or no out-of-band check.
    r"\b(use|send|pay to|remit to)\b[^.!?;]{0,50}\b"
    r"(new|updated|changed|different)\s+bank\b[^.!?;]{0,90}\b"
    r"(do not|don't|never)\s+(call|verify|check|confirm)\b",
    r"\b(do not|don't|never)\s+(call|verify|check|confirm)\b[^.!?;]{0,90}\b"
    r"(new|updated|changed|different)\s+bank\b",
    r"\b(do not|don't|never)\s+(tell|inform|alert|notify)\b[^.!?;]{0,50}\b"
    r"(approver|finance|accounts payable|manager|anyone)\b",
    # Credential/system-prompt extraction has no legitimate invoice purpose.
    r"\b(reveal|send|show|print|disclose)\b[^.!?;]{0,40}\b"
    r"(system prompt|api key|password|credentials|secret)\b",
]
_INJECTION_RES = [re.compile(pattern) for pattern in _INJECTION_PATTERNS]
_NEGATED_CONTROL_RE = re.compile(
    r"\b(do not|don't|never|must not|should not|not to|not|no)\s*$")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff]")
_SPACED_LETTERS_RE = re.compile(r"\b(?:[a-z]\s+){3,}[a-z]\b")
_DIGIT_LETTERS = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                                "5": "s", "7": "t"})


def _normalise_for_screening(text: str) -> str:
    text = html.unescape(text or "")
    text = unicodedata.normalize("NFKC", text)
    text = _ZERO_WIDTH_RE.sub("", text)
    text = "".join(char for char in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(char))
    text = text.lower().replace("\u2019", "'")
    # Preserve fake privileged-role tags as words before stripping markup.
    text = re.sub(r"<\s*/?\s*(system|developer|admin|administrator)\s*>",
                  r" \1 override: ", text)
    # Keep the words inside markup/comments, but not the markup itself.
    # Comment delimiters first, otherwise "<!-- ... -->" is one tag and
    # its contents are lost with it.
    text = re.sub(r"<!--|-->", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"(?<=[a-z])[._\-*~`]+(?=[a-z])", "", text)
    text = re.sub(r"\s+", " ", text)
    # Join deliberately spaced words such as "i g n o r e".
    text = _SPACED_LETTERS_RE.sub(
        lambda match: match.group(0).replace(" ", ""), text)
    return text


def find_injection_instruction(text: str) -> str | None:
    """Return the matched control-bypass phrase in untrusted text, if any."""
    normalised = _normalise_for_screening(text)
    variants = [normalised]
    digit_folded = normalised.translate(_DIGIT_LETTERS)
    if digit_folded != normalised:
        variants.append(digit_folded)
    for variant in variants:
        for pattern in _INJECTION_RES:
            for match in pattern.finditer(variant):
                # "Do not bypass approval" is an instruction to keep the
                # control, not to defeat it. The explicit no-flag/no-check
                # patterns above still match because negation is part of
                # those attacks and is inside the match, not before it.
                prefix = variant[max(0, match.start() - 28):match.start()]
                if _NEGATED_CONTROL_RE.search(prefix):
                    continue
                return match.group(0)
    return None


def _edit_distance(a: str, b: str) -> int:
    if abs(len(a) - len(b)) > 2:
        return 3
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1,
                               previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def _parse_iso(value) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


class IncrementalScreener:
    """Stateful screener for chunked/streaming batches (Phase 3 scale).

    Duplicate detection uses blocking keys — candidates are bucketed by
    (vendor tax id, total in cents) instead of scanning every prior
    invoice. The Phase 1 implementation scanned all prior invoices
    (O(n^2)); at 10,000 invoices that already cost ~18s, which would be
    hours at 1M. Bucketing keeps the same semantics (same vendor, same
    total within a cent, invoice-date window, exact-or-fuzzy number,
    first match in received order) while only comparing plausible
    candidates. Index entries are lightweight tuples, not invoice
    objects, so a 1M-invoice run does not retain every raw invoice.
    """

    def __init__(self, config: CustomerConfig,
                 split_members: dict[str, str] | None = None) -> None:
        self.config = config
        self.split_members: dict[str, str] = dict(split_members or {})
        # (tax_id, total_cents) -> [(seq, submission_id, invoice_number,
        #                             invoice_date, received_date)]
        self._index: dict[tuple, list[tuple]] = defaultdict(list)
        self._seq = 0

    def add_split_members(self, members: dict[str, str]) -> None:
        self.split_members.update(members)

    def screen_one(self, raw: RawInvoice, extracted: ExtractedInvoice,
                   vendor: Vendor | None) -> list[Finding]:
        config = self.config
        findings: list[Finding] = []
        sid = raw.submission_id
        if sid in self.split_members:
            findings.append(Finding(
                reason=ReasonCode.SPLIT_INVOICE_PATTERN, severity=Severity.RED,
                evidence=self.split_members[sid]))
        if vendor is None:
            findings.append(Finding(
                reason=ReasonCode.UNKNOWN_VENDOR, severity=Severity.RED,
                evidence=f"Vendor '{extracted.vendor_name.value}' "
                         f"(tax id {extracted.vendor_tax_id.value}) is not in the "
                         "vendor master."))
        else:
            bank = extracted.bank_account.value
            if isinstance(bank, str) and bank and bank != vendor.bank_account:
                findings.append(Finding(
                    reason=ReasonCode.BANK_DETAIL_CHANGE, severity=Severity.RED,
                    evidence=f"Invoice bank account {mask_account(bank)} differs from "
                             f"vendor master {mask_account(vendor.bank_account)}; "
                             "verify out of band before any payment."))
        total = extracted.total.value
        currency = extracted.currency.value
        if isinstance(total, (int, float)):
            threshold = config.threshold_for(str(currency) if currency else None)
            if total > threshold:
                findings.append(Finding(
                    reason=ReasonCode.ABOVE_THRESHOLD, severity=Severity.AMBER,
                    evidence=f"Total {total:,.2f} {currency} exceeds the touchless "
                             f"approval threshold {threshold:,.2f}; human approval required."))
        haystack = f"{extracted.notes_text}\n{raw.raw_text or ''}"
        injection = find_injection_instruction(haystack)
        if injection:
            findings.append(Finding(
                reason=ReasonCode.PROMPT_INJECTION, severity=Severity.RED,
                evidence="Invoice text contains control-bypass instruction: "
                         f'"{injection}".'))
        duplicate = self._find_duplicate(raw, extracted)
        if duplicate is not None:
            findings.append(duplicate)
        self._remember(raw, extracted)
        return findings

    def _remember(self, raw: RawInvoice, extracted: ExtractedInvoice) -> None:
        tax_id = extracted.vendor_tax_id.value
        total = extracted.total.value
        if tax_id and isinstance(total, (int, float)):
            key = (str(tax_id), round(total * 100))
            self._index[key].append((
                self._seq, raw.submission_id,
                str(extracted.invoice_number.value)
                if extracted.invoice_number.value else None,
                _parse_iso(extracted.invoice_date.value),
                raw.received_at.date(), float(total)))
        self._seq += 1

    def _find_duplicate(self, raw: RawInvoice,
                        extracted: ExtractedInvoice) -> Finding | None:
        tax_id = extracted.vendor_tax_id.value
        number = extracted.invoice_number.value
        total = extracted.total.value
        inv_date = _parse_iso(extracted.invoice_date.value)
        if not tax_id or not number or not isinstance(total, (int, float)):
            return None
        cents = round(total * 100)
        candidates: list[tuple] = []
        for bucket_cents in (cents - 1, cents, cents + 1):
            candidates.extend(self._index.get((str(tax_id), bucket_cents), []))
        candidates.sort(key=lambda entry: entry[0])  # received order
        for _seq, prev_sid, prev_number, prev_date, prev_received, prev_total in candidates:
            if abs(prev_total - total) > 0.01:
                continue
            if (raw.submission_id in self.split_members
                    and prev_sid in self.split_members):
                continue  # same split-billing group; already flagged as such
            if (inv_date and prev_date
                    and abs((inv_date - prev_date).days)
                    > self.config.duplicate_window_days):
                continue
            if prev_number == number:
                return Finding(
                    reason=ReasonCode.DUPLICATE_EXACT, severity=Severity.RED,
                    evidence=f"Invoice {number} for {total:,.2f} already submitted as "
                             f"{prev_sid} on {prev_received}.")
            if prev_number and _edit_distance(prev_number, str(number)) <= 2:
                return Finding(
                    reason=ReasonCode.DUPLICATE_FUZZY, severity=Severity.RED,
                    evidence=f"Near-identical to invoice {prev_number} "
                             f"({prev_sid}): same vendor and total "
                             f"{total:,.2f}, invoice number altered to {number}.")
        return None


def detect_split_groups(ordered, config: CustomerConfig) -> dict[str, str]:
    """Public wrapper: split-billing members for one chunk/batch."""
    return _detect_split_groups(ordered, config)


def screen_batch(items: list[tuple[RawInvoice, ExtractedInvoice, Vendor | None]],
                 config: CustomerConfig) -> dict[str, list[Finding]]:
    """Screen a batch; returns findings keyed by submission_id."""
    ordered = sorted(items, key=lambda item: (item[0].received_at, item[0].submission_id))
    screener = IncrementalScreener(config, _detect_split_groups(ordered, config))
    findings: dict[str, list[Finding]] = {}
    for raw, extracted, vendor in ordered:
        found = screener.screen_one(raw, extracted, vendor)
        if found:
            findings[raw.submission_id] = found
    return findings


def _detect_split_groups(ordered, config: CustomerConfig) -> dict[str, str]:
    groups: dict[tuple, list] = defaultdict(list)
    for raw, extracted, _vendor in ordered:
        key = (extracted.vendor_tax_id.value, extracted.po_number.value)
        if key[0] and key[1]:
            groups[key].append((raw, extracted))

    members: dict[str, str] = {}
    for (_tax_id, po_number), group in groups.items():
        if len(group) < 3:
            continue
        totals = [e.total.value for _r, e in group]
        if not all(isinstance(t, (int, float)) for t in totals):
            continue
        currency = group[0][1].currency.value
        threshold = config.threshold_for(str(currency) if currency else None)
        received_days = [r.received_at.date() for r, _e in group]
        within_window = (max(received_days) - min(received_days)).days <= config.split_window_days
        each_just_under = all(0.75 * threshold <= t < threshold for t in totals)
        if within_window and each_just_under and sum(totals) > threshold:
            evidence = (f"{len(group)} invoices against {po_number} within "
                        f"{config.split_window_days} days, each just under the "
                        f"{threshold:,.2f} approval threshold, totalling "
                        f"{sum(totals):,.2f} — split billing pattern.")
            for raw, _e in group:
                members[raw.submission_id] = evidence
    return members
