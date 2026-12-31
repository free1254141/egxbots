"""Deterministic evidence checks for structured market tool results."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple

from api.agentic_chat.deterministic_calc import validate_symbol_returned
from api.agentic_chat.valuation_provenance import valid_ratio_sources


_SYMBOL_SUFFIX_RE = re.compile(r"\.(?:CA|SR|SA|DU|AD|QA|KW|BH|OM)$", re.IGNORECASE)
_NUMBER_TEXT_RE = re.compile(r"^[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_FINANCIAL_NUMBER_FIELDS = frozenset({
    "close", "price", "last", "current_price", "open", "high", "low",
    "change", "change_pct", "volume", "market_cap", "vwap_20",
    "ema_50", "ema_200", "sma_20", "rsi_14", "pe_ratio", "pb_ratio",
    "eps", "book_value", "support_1", "support_2", "resistance_1",
    "resistance_2", "stop_loss", "target_1", "target_2", "pivot_point",
    "entry_price", "target_price", "fair_value", "dividend", "roe", "roa",
    "atr_14", "entry_zone_low", "entry_zone_high", "king_ai_score", "fund_score",
})


def _normalize_sym_for_dedupe(raw_sym: Any) -> str:
    txt = str(raw_sym or "").strip()
    if not txt:
        return ""
    try:
        from api.stock_aliases import resolve_stock_symbol

        resolved = resolve_stock_symbol(txt)
        if resolved:
            return str(resolved).strip().upper().replace(".CA", "")
    except Exception:
        pass
    return txt.upper().replace(".CA", "")


_INVALID_NUMBER_MESSAGE = "\u0627\u0644\u0642\u064a\u0645\u0629 \u0627\u0644\u0645\u0627\u0644\u064a\u0629 \u0627\u0644\u0648\u0627\u0631\u062f\u0629 \u063a\u064a\u0631 \u0635\u0627\u0644\u062d\u0629."
_INVALID_RESULT_MESSAGE = "\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u0623\u062f\u0627\u0629 \u063a\u064a\u0631 \u0645\u0643\u062a\u0645\u0644\u0629 \u0623\u0648 \u063a\u064a\u0631 \u0635\u0627\u0644\u062d\u0629."
_MISSING_EVIDENCE_MESSAGE = "\u0644\u0645 \u062a\u064f\u0631\u062c\u0650\u0639 \u0627\u0644\u0623\u062f\u0627\u0629 \u062f\u0644\u064a\u0644\u064b\u0627 \u0643\u0627\u0641\u064a\u064b\u0627 \u0639\u0646 \u0627\u0644\u0633\u0647\u0645 \u0627\u0644\u0645\u0637\u0644\u0648\u0628."
_HISTORY_UNAVAILABLE_MESSAGE = "\u062a\u0639\u0630\u0631 \u0627\u0644\u0648\u0635\u0648\u0644 \u0625\u0644\u0649 \u0627\u0644\u0628\u064a\u0627\u0646\u0627\u062a \u0627\u0644\u062a\u0627\u0631\u064a\u062e\u064a\u0629 \u0627\u0644\u0645\u0637\u0644\u0648\u0628\u0629."
_HISTORY_ARGS_MESSAGE = "\u062a\u0639\u0630\u0631 \u0625\u0643\u0645\u0627\u0644 \u0627\u0644\u062d\u0633\u0627\u0628 \u0628\u0627\u0644\u0645\u0639\u0644\u0648\u0645\u0627\u062a \u0627\u0644\u0645\u062a\u0627\u062d\u0629. "

def _number_error(value: Any, path: str) -> Optional[str]:
    if isinstance(value, bool):
        return _INVALID_NUMBER_MESSAGE
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except (OverflowError, ValueError):
            return _INVALID_NUMBER_MESSAGE
    elif isinstance(value, str):
        text = value.strip()
        if not _NUMBER_TEXT_RE.fullmatch(text):
            return _INVALID_NUMBER_MESSAGE
        try:
            number = float(text.replace(",", ""))
        except (OverflowError, ValueError):
            return _INVALID_NUMBER_MESSAGE
    else:
        return _INVALID_NUMBER_MESSAGE
    if not math.isfinite(number):
        return _INVALID_NUMBER_MESSAGE
    if path.rsplit(".", 1)[-1] in {"close", "price", "last", "current_price", "open", "high", "low", "support_1", "support_2", "resistance_1", "resistance_2"} and number <= 0:
        return "\u0627\u0644\u0633\u0639\u0631 \u0623\u0648 \u0627\u0644\u0645\u0633\u062a\u0648\u0649 \u0627\u0644\u0648\u0627\u0631\u062f \u063a\u064a\u0631 \u0635\u0627\u0644\u062d."
    return None

def _validate_financial_numbers(value: Any, path: str = "result") -> Optional[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key).lower()
            child_path = f"{path}.{key}"
            if child is None:
                continue
            if key_text == "ratio_sources":
                # Schema-defined provenance labels are not numbers. Reject any
                # other shape/alias; never silently skip a malformed subobject.
                if not valid_ratio_sources(child):
                    return _INVALID_RESULT_MESSAGE
                continue
            if key_text in _FINANCIAL_NUMBER_FIELDS:
                if isinstance(child, dict) and key_text == "fair_value":
                    continue
                if isinstance(child, (dict, list)):
                    return _INVALID_NUMBER_MESSAGE
                error = _number_error(child, child_path)
                if error:
                    return error
            elif isinstance(child, (dict, list)):
                error = _validate_financial_numbers(child, child_path)
                if error:
                    return error
    elif isinstance(value, list):
        for index, child in enumerate(value):
            error = _validate_financial_numbers(child, f"{path}[{index}]")
            if error:
                return error
    return None


def _validate_tool_results_before_synthesis(
    prepared_calls: List[Tuple[int, str, Dict[str, Any]]],
    tool_results: List[Any],
    active_args_by_idx: Dict[int, Dict[str, Any]],
) -> Optional[str]:
    """Reject failed, misidentified, or numerically invalid tool evidence."""
    if len(prepared_calls) != len(tool_results):
        return _INVALID_RESULT_MESSAGE
    for (call_idx, fn_name, fn_args), result in zip(prepared_calls, tool_results):
        if fn_name in ("get_stock", "get_stock_levels") and not isinstance(result, dict):
            return _INVALID_RESULT_MESSAGE
        if isinstance(result, Exception):
            if fn_name in ("get_price_history", "get_market_sma_screen"):
                return _HISTORY_UNAVAILABLE_MESSAGE
            return _INVALID_RESULT_MESSAGE
        if not isinstance(result, dict):
            continue
        if str(result.get("status") or "").startswith("already_included"):
            continue
        if result.get("status") == "error" or (
            fn_name == "manage_portfolio" and result.get("status") == "uncertain"
        ):
            if fn_name in ("get_price_history", "get_market_sma_screen"):
                if result.get("error_code") == "read_invalid_history_args":
                    return _HISTORY_ARGS_MESSAGE + str(result.get("message") or "")
                return _HISTORY_UNAVAILABLE_MESSAGE
            if (fn_name == "optimize_portfolio" and result.get("portfolioRotation") is True
                    and (result.get("rotationBlocked") or result.get("cashFloorInfeasible"))):
                from api.agentic_chat.output_guard import render_verified_portfolio_rotation
                return render_verified_portfolio_rotation([result]) or _INVALID_RESULT_MESSAGE
            return f"تعذر تنفيذ أداة {fn_name}: {result.get('message') or 'خطأ غير محدد'}"

        if fn_name not in ("get_stock", "get_stock_levels"):
            continue
        number_error = _validate_financial_numbers(result)
        if number_error:
            return number_error

        eff_args = active_args_by_idx.get(call_idx, fn_args or {})
        raw_requested: List[str] = []
        if isinstance(eff_args.get("symbol"), str):
            raw_requested.append(eff_args["symbol"])
        if isinstance(eff_args.get("symbols"), list):
            raw_requested.extend(str(s) for s in eff_args["symbols"])
        raw_items = result.get("stocks" if fn_name == "get_stock" else "levels")
        if not isinstance(raw_items, list):
            raw_items = result.get("stocks") or result.get("levels")
        if raw_requested and (not isinstance(raw_items, list) or not raw_items):
            return _MISSING_EVIDENCE_MESSAGE

        returned_syms: List[str] = []
        for item in raw_items if isinstance(raw_items, list) else []:
            if not isinstance(item, dict):
                return _INVALID_RESULT_MESSAGE
            sym = str(item.get("symbol") or "").strip().upper()
            if not sym:
                return _INVALID_RESULT_MESSAGE
            returned_syms.append(_SYMBOL_SUFFIX_RE.sub("", sym) or sym)
            if item.get("status") not in ("missing", "error"):
                quote_fields = ("close", "price", "last", "current_price", "high", "low")
                level_fields = ("support_1", "support_2", "resistance_1", "resistance_2")
                evidence_fields = quote_fields if fn_name == "get_stock" else quote_fields + level_fields
                if not any(item.get(field) is not None for field in evidence_fields):
                    return _MISSING_EVIDENCE_MESSAGE

        requested_norm: List[str] = []
        for req_raw in raw_requested:
            norm_req = _normalize_sym_for_dedupe(req_raw)
            norm_req = _SYMBOL_SUFFIX_RE.sub("", norm_req)
            if norm_req and norm_req.isascii():
                requested_norm.append(norm_req)
        if requested_norm:
            is_valid, error_msg = validate_symbol_returned(requested_norm, returned_syms)
            if not is_valid:
                return error_msg
            if set(returned_syms) - set(requested_norm):
                return _INVALID_RESULT_MESSAGE
        elif raw_requested and not returned_syms:
            return _MISSING_EVIDENCE_MESSAGE
    return None
