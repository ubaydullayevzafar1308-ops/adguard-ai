"""Rule engine for FIN rules (fin_rules.yaml).

    evaluate(text) -> [{rule_code, status, quote, explanation, confidence}]

`quote` is always an exact substring of `text` (checked before returning).
"""

import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, TypedDict

import yaml

RULES_PATH = Path(__file__).with_name("fin_rules.yaml")
LANGS = ("ru", "uz_latn", "uz_cyrl")
QUOTE_MAX_LINE = 200

# One-to-one character replacements, so positions in the normalized text
# are the same as in the original one.
_NORMALIZE = str.maketrans(
    {
        "ʻ": "'", "’": "'", "‘": "'", "`": "'", "ʼ": "'", "´": "'",
        "ö": "o", "Ö": "O", "ş": "s", "Ş": "S", "ç": "c", "Ç": "C",
        "ğ": "g", "Ğ": "G", "ё": "е", "Ё": "Е",
    }
)  # fmt: skip


class FindingDict(TypedDict):
    rule_code: str
    status: str
    severity: str
    quote: str
    explanation: str
    confidence: float


@dataclass(frozen=True)
class Group:
    name: str
    patterns: tuple[re.Pattern[str], ...]


@dataclass(frozen=True)
class Rule:
    code: str
    title: str
    severity: str
    status: str
    confidence: float
    legal_basis: str
    explanation: str
    condition: str
    patterns: tuple[re.Pattern[str], ...]
    absent: tuple[re.Pattern[str], ...] = ()
    required: tuple[Group, ...] = ()
    enabled: bool = True
    severity_by_advertiser: tuple[tuple[str, str], ...] = ()
    advertiser_note: tuple[tuple[str, str], ...] = ()


def normalize(text: str) -> str:
    return text.translate(_NORMALIZE)


def _compile(by_lang: dict[str, list[str]] | None) -> tuple[re.Pattern[str], ...]:
    by_lang = by_lang or {}
    unknown = set(by_lang) - set(LANGS)
    if unknown:
        raise ValueError(f"unknown languages in rules: {sorted(unknown)}")
    return tuple(
        re.compile(p, re.IGNORECASE) for lang in LANGS for p in by_lang.get(lang) or []
    )


def _parse(raw: dict[str, Any]) -> Rule:
    cond = raw.get("condition") or {"type": "any"}
    ctype = cond["type"]
    if ctype not in ("any", "any_without", "trigger_missing"):
        raise ValueError(f"{raw['code']}: unknown condition {ctype!r}")
    patterns = raw.get("patterns") or {}
    return Rule(
        code=raw["code"],
        title=raw["title"],
        severity=raw["severity"],
        status=raw["status"],
        confidence=float(raw["confidence"]),
        legal_basis=" ".join(str(raw["legal_basis"]).split()),
        explanation=" ".join(str(raw["explanation"]).split()),
        condition=ctype,
        patterns=_compile(patterns),
        absent=_compile(cond.get("absent_patterns")),
        required=tuple(
            Group(name=g["name"], patterns=_compile(g["patterns"]))
            for g in cond.get("required") or []
        ),
        enabled=bool(raw.get("enabled", True)),
        severity_by_advertiser=tuple(
            (str(k), str(v))
            for k, v in (raw.get("severity_by_advertiser") or {}).items()
        ),
        advertiser_note=tuple(
            (str(k), " ".join(str(v).split()))
            for k, v in (raw.get("advertiser_note") or {}).items()
        ),
    )


@dataclass(frozen=True)
class Advertisers:
    bank_name: re.Pattern[str]
    banks: frozenset[str]
    not_banks: frozenset[str]

    def is_bank(self, site: str | None) -> bool:
        """`site`: domain or Telegram channel of the advertiser."""
        if not site:
            return False
        site = site.lower().removeprefix("www.")
        if any(site == d or site.endswith("." + d) for d in self.not_banks):
            return False
        if any(site == d or site.endswith("." + d) for d in self.banks):
            return True
        return bool(self.bank_name.search(site))


@cache
def get_advertisers(path: Path = RULES_PATH) -> Advertisers:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")).get("advertisers") or {}
    return Advertisers(
        bank_name=re.compile(raw.get("bank_name_pattern") or r"(?!)", re.I),
        banks=frozenset(raw.get("banks") or []),
        not_banks=frozenset(raw.get("not_banks") or []),
    )


def load_rules(path: Path = RULES_PATH) -> list[Rule]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    rules = [_parse(r) for r in data["rules"]]
    codes = [r.code for r in rules]
    if len(codes) != len(set(codes)):
        raise ValueError("duplicate rule codes")
    return rules


@cache
def get_rules() -> tuple[Rule, ...]:
    return tuple(load_rules())


def get_rule(code: str) -> Rule | None:
    return next((r for r in get_rules() if r.code == code), None)


def _first(patterns: tuple[re.Pattern[str], ...], norm: str) -> re.Match[str] | None:
    """Earliest match of any pattern."""
    best: re.Match[str] | None = None
    for rx in patterns:
        m = rx.search(norm)
        if m and m.group(0).strip() and (best is None or m.start() < best.start()):
            best = m
    return best


def _quote(text: str, start: int, end: int) -> str:
    """The line with the match if it is short, otherwise the match itself."""
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end == -1:
        line_end = len(text)
    line = text[line_start:line_end].strip()
    if 0 < len(line) <= QUOTE_MAX_LINE:
        return line
    return text[start:end].strip()


def _check(rule: Rule, norm: str) -> tuple[re.Match[str], list[str]] | None:
    """(trigger match, missing items) if the rule fires."""
    m = _first(rule.patterns, norm)
    if m is None:
        return None
    if rule.condition == "any_without":
        if _first(rule.absent, norm):
            return None
    if rule.condition == "trigger_missing":
        missing = [g.name for g in rule.required if not _first(g.patterns, norm)]
        if not missing:
            return None
        return m, missing
    return m, []


def evaluate(
    text: str, rules: tuple[Rule, ...] | None = None, site: str | None = None
) -> list[FindingDict]:
    """Apply all enabled rules to `text`; at most one finding per rule.

    `site`: advertiser's domain or Telegram channel (bank or not changes severity).
    """
    if not text:
        return []
    norm = normalize(text)
    out: list[FindingDict] = []
    for rule in rules if rules is not None else get_rules():
        if not rule.enabled:
            continue
        hit = _check(rule, norm)
        if hit is None:
            continue
        m, missing = hit
        quote = _quote(text, m.start(), m.end())
        if not quote or quote not in text:  # quote must be an exact substring
            continue
        confidence = rule.confidence
        if rule.condition == "trigger_missing" and len(missing) == len(rule.required):
            confidence = min(confidence + 0.1, 0.95)
        severity = rule.severity
        explanation = rule.explanation.format(
            quote=quote, legal_basis=rule.legal_basis, missing=", ".join(missing)
        )
        if rule.severity_by_advertiser:
            kind = "bank" if get_advertisers().is_bank(site) else "other"
            severity = dict(rule.severity_by_advertiser).get(kind, severity)
            note = dict(rule.advertiser_note).get(kind)
            if note:
                explanation = f"{explanation} {note}"
        out.append(
            FindingDict(
                rule_code=rule.code,
                status=rule.status,
                severity=severity,
                quote=quote,
                explanation=explanation,
                confidence=round(confidence, 2),
            )
        )
    return out
