"""Claim-scoped validation for support and resistance numbers in portfolio replies."""

from __future__ import annotations

import re
from typing import List, Mapping, Tuple

_SUPPORT_CUE = re.compile(r"(?:دعم|support)", re.IGNORECASE)
_RESISTANCE_CUE = re.compile(r"(?:مقاوم|resistance)", re.IGNORECASE)
_LEVEL_CUE = re.compile(r"(?:دعم|مقاوم|support|resistance)", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![\w.])([0-9٠-٩۰-۹][0-9٠-٩۰-۹,٬]*(?:[.٫][0-9٠-٩۰-۹]+)?)(?![\w])")
_SYMBOL = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{2,7})(?![A-Za-z0-9])")
_STOPWORDS = {"EGX", "TASI", "SUPPORT", "RESISTANCE", "USD", "EGP", "SAR", "EMA", "SMA", "RSI",
              "AND", "THE", "FOR", "WITH", "FROM", "THIS", "THAT", "NOT", "ARE"}
_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹٬٫", "01234567890123456789,.")


def _number_value(raw: str) -> float | None:
    try:
        return float(raw.translate(_AR_DIGITS).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _kind(cue: str) -> str:
    return "support" if _SUPPORT_CUE.search(cue) else "resistance"


def _matches_evidence(value: float, symbol: str | None, kind: str,
                      levels: Mapping[str, Mapping[str, float]]) -> bool:
    if not symbol or symbol not in levels:
        return False
    keys = ("support_1", "support_2") if kind == "support" else ("resistance_1", "resistance_2")
    return any(
        key in levels[symbol]
        and abs(value - float(levels[symbol][key])) <= max(1e-6, abs(float(levels[symbol][key])) * 1e-5)
        for key in keys
    )


def _symbol_for(text: str) -> str | None:
    matches = [s for s in _SYMBOL.findall(text.upper()) if s not in _STOPWORDS]
    unique = list(dict.fromkeys(matches))
    return unique[0] if len(unique) == 1 else None


def _symbol_for_cue(text: str, cue_start: int, value_end: int) -> str | None:
    matches = [(m.group(1).upper(), m.start(), m.end()) for m in _SYMBOL.finditer(text)
               if m.group(1).upper() not in _STOPWORDS]
    preceding = [item for item in matches if item[2] <= cue_start]
    if preceding:
        return preceding[-1][0]
    following = [item for item in matches if item[1] >= value_end]
    return following[0][0] if following else None


def _claim_number_spans(text: str, cue: re.Match[str]) -> List[re.Match[str]]:
    """Find level values adjacent to a label, excluding counts/quotes in other clauses."""
    count_words = re.compile(r"(?:مركز|مراكز|position|positions|center|centers|shares|أسهم)", re.IGNORECASE)
    unavailable = re.compile(r"(?:غير\s+متاح|غير\s+متاحة|unavailable|not\s+available)", re.IGNORECASE)
    next_cue = _LEVEL_CUE.search(text, cue.end())
    boundary = re.search(r"[;؛،؟?!]|\.(?!\d)", text[cue.end():])
    stop = min(cue.end() + 48,
               next_cue.start() if next_cue else len(text),
               cue.end() + boundary.start() if boundary else len(text))
    if unavailable.search(text[cue.end():stop]):
        return []
    after = []
    for match in _NUMBER.finditer(text, cue.end(), stop):
        trailing = text[match.end():min(stop, match.end() + 20)]
        if not count_words.search(trailing):
            after.append(match)
    if after:
        return after
    # Accept an explicitly reversed construction ("95 هو الدعم") only when
    # the number is directly bound to the label and no count noun intervenes.
    before = [m for m in _NUMBER.finditer(text, max(0, cue.start() - 24), cue.start())]
    if before:
        match = before[-1]
        gap = text[match.end():cue.start()]
        if not re.search(r"[;؛،؟?!]|\.(?!\d)", gap) and not count_words.search(gap):
            return [match]
    return []


def guard_unsupported_level_claims(
    reply: str, tool_levels: Mapping[str, Mapping[str, float]],
) -> Tuple[str, List[str]]:
    """Replace unsupported numeric level claims in place, retaining other analysis."""
    if not _LEVEL_CUE.search(reply or ""):
        return reply or "", []
    warnings: List[str] = []
    out: List[str] = []
    table_headers: List[str] = []
    for line in (reply or "").splitlines():
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if any(_LEVEL_CUE.search(c) for c in cells):
                table_headers = cells
                out.append(line)
                continue
            if table_headers and len(cells) == len(table_headers):
                symbol = _symbol_for(" ".join(cells))
                changed = False
                for i, (header, cell) in enumerate(zip(table_headers, cells)):
                    cue = _LEVEL_CUE.search(header)
                    if not cue:
                        continue
                    kind = _kind(cue.group(0))
                    for match in _NUMBER.finditer(cell):
                        value = _number_value(match.group(1))
                        if value is not None and not _matches_evidence(value, symbol, kind, tool_levels):
                            cells[i] = "غير متاح"
                            changed = True
                            warnings.append("portfolio_levels_without_stock_evidence")
                            break
                out.append("| " + " | ".join(cells) + " |" if changed else line)
                continue
            out.append(line)
            continue

        table_headers = []

        chunks = re.split(r"([;؛])", line)
        for index in range(0, len(chunks), 2):
            chunk = chunks[index]
            edits: List[Tuple[int, int]] = []
            for cue in _LEVEL_CUE.finditer(chunk):
                for number in _claim_number_spans(chunk, cue):
                    symbol = _symbol_for_cue(chunk, cue.start(), number.end())
                    value = _number_value(number.group(1))
                    if value is not None and not _matches_evidence(value, symbol, _kind(cue.group(0)), tool_levels):
                        edits.append((number.start(1), number.end(1)))
                        warnings.append("portfolio_levels_without_stock_evidence")
            for start, end in sorted(set(edits), reverse=True):
                chunk = chunk[:start] + "غير متاح" + chunk[end:]
            chunks[index] = chunk
        out.append("".join(chunks))

    return "\n".join(out), ["portfolio_levels_without_stock_evidence"] if warnings else []
