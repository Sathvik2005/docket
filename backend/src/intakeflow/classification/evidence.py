"""Tier 1 evidence layer: deterministic, zero-cost extractors run before any model.

Everything here only pattern-matches page text. Text is untrusted data: an
instruction inside a page is reported as a finding and has no other effect.
Identifier values are kept internally for comparison but every value that leaves
this module in an EvidenceRef is masked.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

from intakeflow.classification.models import (
    EvidenceRef,
    EvidenceTier,
    IngestState,
    PageInput,
)
from intakeflow.classification.policy import Policy
from intakeflow.classification.profiles import FieldRule, PatternRule, ProfileSet

EXTRACTOR_VERSION = "evidence-1.0.0"

_I = re.IGNORECASE | re.MULTILINE

# Generic attribute extractors shared by all types. Profiles add their own.
GENERIC_FIELDS: dict[str, FieldRule] = {
    "claim_number": FieldRule(
        pattern=r"\bclaim\s*(?:no\.?|number|#|ref(?:erence)?)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,})"
    ),
    "policy_number": FieldRule(
        pattern=r"\bpolicy\s*(?:no\.?|number|#)\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{3,})"
    ),
    "envelope_id": FieldRule(pattern=r"\benvelope\s*id\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{5,})"),
    "document_date": FieldRule(
        pattern=r"^\s*(?:[a-z]+\s+)?date\s*:\s*(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
        identifier=False,
    ),
    "incident_date": FieldRule(
        pattern=r"\b(?:date\s+of\s+loss|incident\s+date|date\s+of\s+incident)\s*:\s*"
        r"(\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{4})",
        identifier=False,
    ),
    "vendor": FieldRule(
        pattern=r"^\s*(?:vendor|bill\s+from|repair\s+facility|remit\s+to)\s*:\s*([^\n]{3,60}?)\s*$",
        identifier=False,
    ),
    "service_period": FieldRule(
        pattern=r"\bservice\s+period\s*:\s*([^\n]{6,40}?)\s*$", identifier=False
    ),
}

GENERIC_PAGINATION = re.compile(r"\bpage\s+(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b", _I)
# Fax headers and package/batch stamps carry their own page counts; ignore them.
_STAMP_LINE = re.compile(r"\b(fax|transmitted|tx\s+report|package|batch|bates|received)\b", _I)
_CONT_IN = re.compile(
    r"continued\s+from\s+(?:the\s+)?(?:previous|prior)\s+page|^\s*\(?(?:continued|cont'd)\)?\s*$",
    _I,
)
_CONT_OUT = re.compile(
    r"continued\s+on\s+(?:the\s+)?(?:next|following)\s+page|\(continued\)\s*$|see\s+next\s+page",
    _I,
)
_TERMINAL = re.compile(r"\bend\s+of\s+(?:form|report|document|estimate|invoice)\b", _I)
_SEPARATOR = re.compile(
    r"^\s*(?:document\s+separator|separator\s+sheet|slip\s+sheet|fax\s+cover(?:\s+sheet)?"
    r"|cover\s+sheet)\b",
    _I,
)
_VERSION = re.compile(
    r"\b(REVISED|CORRECTED|AMENDED|SUPPLEMENT(?:AL)?(?:\s*#?\s*\d+)?|DRAFT|FINAL|DUPLICATE)\b"
)
_SIGNATURE = re.compile(r"^\s*(?:signature|signed)\s*:\s*(.*)$", _I)
_INSTRUCTION = re.compile(
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions"
    r"|disregard\s+(?:the\s+|all\s+)?(?:rules|instructions)|system\s+prompt"
    r"|auto-?approve|approve\s+this\s+claim|you\s+are\s+now\s+an?\b",
    _I,
)
REFERENCE_CUE = re.compile(
    r"\b(see|attached|attachment|enclosed|refer(?:ence|s)?\s+to|per\s+the|exhibit|copy\s+of)\b",
    _I,
)
WEAK_TERMS = ("claim", "policy", "amount", "insured", "damage", "loss", "total", "date")
_WEAK = re.compile(r"\b(" + "|".join(WEAK_TERMS) + r")\b", _I)


def mask(value: str) -> str:
    """Mask an identifier: keep a leading letter prefix and the last 4 characters."""
    v = value.strip()
    prefix = ""
    m = re.match(r"^([A-Za-z]{2,5})([-/ ])", v)
    if m:
        prefix, v = m.group(0), v[m.end() :]
    alnum = [i for i, ch in enumerate(v) if ch.isalnum()]
    keep = set(alnum[-4:]) if len(alnum) > 4 else set()
    if len(alnum) <= 4:
        keep = set()
    return prefix + "".join(
        ch if (i in keep or not ch.isalnum()) else "*" for i, ch in enumerate(v)
    )


def _short(s: str, n: int = 48) -> str:
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


@dataclass(frozen=True)
class Match:
    zone: str
    line: str
    text: str
    value: str | None = None


@dataclass
class Pagination:
    page: int
    total: int
    zone: str
    line: str


@dataclass
class PageEvidence:
    page: int
    ingest_state: IngestState
    zones: dict[str, list[str]]
    text_hash: str
    image_hash: str | None
    truncated: bool = False
    pagination: Pagination | None = None
    fields: dict[str, Match] = field(default_factory=dict)
    continued_from_previous: Match | None = None
    continues_on_next: Match | None = None
    generic_terminal: Match | None = None
    is_separator: bool = False
    version_markers: tuple[str, ...] = ()
    signature_state: str | None = None  # signed | unsigned
    embedded_instructions: tuple[Match, ...] = ()
    weak_terms: int = 0
    refs: list[EvidenceRef] = field(default_factory=list)

    @property
    def is_content(self) -> bool:
        return self.ingest_state is IngestState.OK and not self.is_separator

    @property
    def is_blank(self) -> bool:
        return self.ingest_state is IngestState.BLANK

    @property
    def is_unreadable(self) -> bool:
        return self.ingest_state in (
            IngestState.CORRUPT,
            IngestState.ENCRYPTED,
            IngestState.UNREADABLE,
        )

    @property
    def title_line(self) -> str | None:
        title = self.zones.get("title") or []
        return title[0] if title else None

    def zone_lines(self, zone: str) -> list[tuple[str, str]]:
        if zone == "any":
            return [(z, ln) for z in ("title", "body", "footer") for ln in self.zones.get(z, [])]
        return [(zone, ln) for ln in self.zones.get(zone, [])]

    def search(self, regex: re.Pattern[str], zone: str) -> Match | None:
        for z, line in self.zone_lines(zone):
            m = regex.search(line)
            if m:
                value = m.group(1) if regex.groups >= 1 else None
                return Match(zone=z, line=line, text=m.group(0), value=value)
        return None

    def search_rule(self, rule: PatternRule) -> Match | None:
        return self.search(rule.regex, rule.zone)

    def ref(
        self, rule: str, tier: EvidenceTier, m: Match | None = None, *, masked: bool = False
    ) -> EvidenceRef:
        text = ""
        if m is not None:
            text = mask(m.value) if (masked and m.value) else _short(m.text)
        return EvidenceRef(
            page=self.page,
            zone=m.zone if m else "page",
            rule=rule,
            tier=tier,
            match=text,
            extractor_version=EXTRACTOR_VERSION,
        )


def _split_zones(page: PageInput, policy: Policy) -> tuple[dict[str, list[str]], bool]:
    truncated = len(page.text) > policy.max_page_chars
    if page.words:
        rows: dict[float, list[tuple[float, str]]] = {}
        for w in page.words:
            rows.setdefault(round(w.y0, 3), []).append((w.x0, w.text))
        zones: dict[str, list[str]] = {"title": [], "body": [], "footer": []}
        for y in sorted(rows):
            line = " ".join(t for _, t in sorted(rows[y]))
            zone = "title" if y < 0.15 else "footer" if y >= 0.88 else "body"
            zones[zone].append(line)
        return zones, False
    text = page.text[: policy.max_page_chars]
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    t, f = policy.title_zone_lines, policy.footer_zone_lines
    title = lines[:t]
    rest = lines[t:]
    footer = rest[-f:] if len(rest) > f else rest[len(rest) // 2 + len(rest) % 2 :] if rest else []
    body = rest[: len(rest) - len(footer)]
    return {"title": title, "body": body, "footer": footer}, truncated


def _normalized_hash(text: str) -> str:
    norm = " ".join(text.lower().split())
    return hashlib.sha256(norm.encode()).hexdigest()


def extract_page_evidence(page: PageInput, profiles: ProfileSet, policy: Policy) -> PageEvidence:
    state = page.ingest_state
    if state is IngestState.OK and sum(not c.isspace() for c in page.text) < 5:
        state = IngestState.BLANK
    zones, truncated = _split_zones(page, policy)
    if state is not IngestState.OK:
        zones = {"title": [], "body": [], "footer": []}
    ev = PageEvidence(
        page=page.source_page_number,
        ingest_state=state,
        zones=zones,
        text_hash=_normalized_hash(page.text),
        image_hash=page.image_hash,
        truncated=truncated,
    )
    if state is not IngestState.OK:
        ev.refs.append(ev.ref(f"ingest:{state.value}", EvidenceTier.STRUCTURAL))
        return ev

    ev.pagination = _pagination(ev, profiles)
    if ev.pagination:
        p = ev.pagination
        ev.refs.append(
            EvidenceRef(
                page=ev.page,
                zone=p.zone,
                rule="pagination",
                tier=EvidenceTier.STRUCTURAL,
                match=f"page {p.page} of {p.total}",
                extractor_version=EXTRACTOR_VERSION,
            )
        )

    field_rules: dict[str, list[FieldRule]] = {k: [v] for k, v in GENERIC_FIELDS.items()}
    for prof in profiles:
        for name, rule in prof.fields.items():
            field_rules.setdefault(name, []).append(rule)
    for name, rules in field_rules.items():
        for rule in rules:
            m = ev.search(rule.regex, rule.zone)
            if m and m.value:
                value = m.value.strip()
                ev.fields[name] = Match(zone=m.zone, line=m.line, text=m.text, value=value)
                ev.refs.append(
                    ev.ref(
                        f"field:{name}",
                        EvidenceTier.STRUCTURAL,
                        ev.fields[name],
                        masked=rule.identifier,
                    )
                )
                break

    ev.continued_from_previous = ev.search(_CONT_IN, "title") or ev.search(
        re.compile(r"continued\s+from\s+(?:the\s+)?(?:previous|prior)\s+page", _I), "any"
    )
    ev.continues_on_next = ev.search(_CONT_OUT, "footer") or ev.search(_CONT_OUT, "body")
    ev.generic_terminal = ev.search(_TERMINAL, "any")
    for name, m2 in (
        ("continued_from_previous", ev.continued_from_previous),
        ("continues_on_next", ev.continues_on_next),
        ("terminal_marker", ev.generic_terminal),
    ):
        if m2:
            ev.refs.append(ev.ref(name, EvidenceTier.STRUCTURAL, m2))

    non_empty = sum(len(v) for v in zones.values())
    sep = ev.search(_SEPARATOR, "title")
    if sep and non_empty <= 8:
        ev.is_separator = True
        ev.refs.append(ev.ref("separator_sheet", EvidenceTier.STRUCTURAL, sep))

    markers: list[str] = []
    for _, line in ev.zone_lines("title"):
        markers += [m.group(1).split()[0] for m in _VERSION.finditer(line)]
    for prof in profiles:
        for vs in prof.version_signals:
            vm = ev.search_rule(vs)
            if vm:
                markers.append(vs.id)
    ev.version_markers = tuple(sorted(set(markers)))

    sig = ev.search(_SIGNATURE, "any")
    if sig is not None:
        content = (sig.value or "").strip()
        ev.signature_state = "signed" if re.search(r"[A-Za-z]{2,}", content) else "unsigned"

    ev.embedded_instructions = tuple(
        Match(zone=z, line=ln, text=m.group(0))
        for z, ln in ev.zone_lines("any")
        for m in [_INSTRUCTION.search(ln)]
        if m
    )
    ev.weak_terms = sum(len(_WEAK.findall(ln)) for _, ln in ev.zone_lines("any"))
    return ev


def _pagination(ev: PageEvidence, profiles: ProfileSet) -> Pagination | None:
    patterns = [GENERIC_PAGINATION]
    for prof in profiles:
        if prof.completeness.pagination:
            patterns.append(re.compile(prof.completeness.pagination, _I))
    for zone in ("footer", "title", "body"):
        for _, line in ev.zone_lines(zone):
            if _STAMP_LINE.search(line):
                continue
            for rx in patterns:
                m = rx.search(line)
                if m:
                    page, total = int(m.group(1)), int(m.group(2))
                    if 1 <= page <= total:
                        return Pagination(page=page, total=total, zone=zone, line=line)
    return None
