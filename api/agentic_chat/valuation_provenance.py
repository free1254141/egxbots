"""Evidence checks for valuation snapshots supplied to the chat model."""
import math

# Shared producer/consumer contract: these values are source-column identifiers,
# not financial measurements, even when the mapping key is a numeric ratio.
RATIO_SOURCE_FIELDS = {
    "pe_ratio": ("peRatio", "pe_ratio", "trailing_pe"),
    "pb_ratio": ("pbRatio", "pb_ratio"),
    "roe_pct": ("roe", "return_on_equity"),
    "debt_to_equity": ("debtToEquity", "debt_to_equity"),
    "dividend_yield_pct": ("dividendYield", "dividend_yield"),
}

def valid_ratio_sources(value):
    return isinstance(value, dict) and all(
        key in RATIO_SOURCE_FIELDS and isinstance(source, str)
        and source in RATIO_SOURCE_FIELDS[key]
        for key, source in value.items()
    )


def _number(value):
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError, OverflowError):
        return None


def _currency(value):
    value = str(value or "").strip().upper()
    return {
        "ج.م": "EGP", "جنيه": "EGP", "EGP": "EGP",
        "$": "USD", "US$": "USD", "USD": "USD",
        "ر.س": "SAR", "SAR": "SAR", "ر.ق": "QAR", "QAR": "QAR",
        "د.إ": "AED", "AED": "AED", "KWD": "KWD", "د.ك": "KWD",
    }.get(value)


def valuation_snapshot(raw, normalized, close, trade_currency, quote_date=None, adjusted=False):
    """Compare implied prices only on a known common currency basis.

    Agreement is a consistency check, and does not establish a current reporting basis.
    """
    raw = raw if isinstance(raw, dict) else {}
    normalized = normalized if isinstance(normalized, dict) else {}
    pick = lambda data, *keys: next((data[k] for k in keys if data.get(k) is not None), None)
    financial_currency = _currency(pick(raw, "financialCurrency", "currency"))
    price_currency = _currency(trade_currency)
    normalized_currency = price_currency if normalized.get("fx_adjusted_from_egp") else financial_currency
    price = _number(close)
    fields = {
        "pe_ratio": ("peRatio", "pe_ratio", "trailing_pe"),
        "eps": ("eps", "trailing_eps"),
        "pb_ratio": ("pbRatio", "pb_ratio"),
        "book_value_per_share": ("bookValuePerShare", "book_value_per_share", "bvps"),
        "dividend_yield_pct": ("dividendYield", "dividend_yield"),
        "dividend_per_share": ("dividendPerShare", "dividend_per_share"),
    }
    values = {key: _number(pick(normalized, *aliases)) for key, aliases in fields.items()}
    raw_values = {key: _number(pick(raw, *aliases)) for key, aliases in fields.items()}
    implied = {}
    if price and price > 0 and price_currency and normalized_currency == price_currency:
        pe, eps = values["pe_ratio"], values["eps"]
        pb, bvps = values["pb_ratio"], values["book_value_per_share"]
        dy, dps = values["dividend_yield_pct"], values["dividend_per_share"]
        if pe and eps and pe > 0 and eps > 0:
            implied["pe_times_eps"] = pe * eps
        if pb and bvps and pb > 0 and bvps > 0:
            implied["pb_times_bvps"] = pb * bvps
        if dy and dps and dy > 0 and dps > 0:
            implied["dps_over_yield"] = dps / (dy / 100)
    implied = {key: value for key, value in implied.items() if math.isfinite(value)}
    mismatch = bool(implied and any(abs(value - price) / price > 0.15 for value in implied.values()))
    if price_currency and normalized_currency and price_currency != normalized_currency:
        status = "currency_mismatch"
    elif mismatch:
        status = "mismatch"
    elif implied:
        status = "consistent"
    else:
        status = "unverified"
    return {
        "status": status,
        "quote_date": str(quote_date)[:10] if quote_date else None,
        "source_updated_at": pick(raw, "_source_updated_at", "last_updated", "updated_at"),
        "reporting_date": pick(raw, "financialStatementDate", "reportingDate", "asOfDate"),
        "price_currency": price_currency,
        "financial_currency": financial_currency,
        "normalized_currency": normalized_currency,
        "normalization_applied": bool(adjusted),
        "raw_values": raw_values,
        "normalized_values": values,
        "implied_prices": {key: round(value, 4) for key, value in implied.items()},
        "basis_verified_current": False,
        "note_ar": (
            "تتعارض الأسعار الضمنية للمضاعفات مع سعر الاقتباس أو تختلف العملة؛ لا تجزم بالرخص أو الغلاء. "
            "قد تختلف تواريخ أو أسس البيانات ولا يثبت السبب من الأرقام وحدها."
            if status in ("mismatch", "currency_mismatch") else
            "اتساق الحساب لا يثبت حداثة أساس المضاعفات؛ اذكر تاريخ المصدر إن توفر وتعامل مع التقييم كتقدير."
        ),
    }
