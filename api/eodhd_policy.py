"""EODHD is inventory-only for Egyptian securities; other explicit markets retain their providers."""
EGX_ALIASES = frozenset({"EG", "EGX", "CA", "CC", "CAIRO", "EGYPT", "EGYPTIAN EXCHANGE"})


def is_egx_instrument(symbol="", exchange=None):
    s = str(symbol or "").strip().upper()
    hint = str(exchange or "").strip().upper()
    suffix = s.rsplit(".", 1)[-1] if "." in s else ""
    prefix, _, base = s.partition(":")
    name = (base if base else s).split(".")[0]
    return (hint in EGX_ALIASES or suffix in EGX_ALIASES
            or (bool(base) and prefix in EGX_ALIASES)
            or name.startswith("EGX") and (not suffix or suffix == "INDX")
            )


def allow_eodhd_market_data(symbol="", exchange=None):
    """No paid fallback for Egypt or a ticker with no market identity."""
    if is_egx_instrument(symbol, exchange) or str(symbol or "").upper().split(".")[0] in {"USDEGP", "EGPUSD", "EGP=X"}:
        return False
    s = str(symbol or "").strip()
    hint = str(exchange or "").strip().upper()
    return bool((hint and hint not in {"AUTO", "UNKNOWN", "NONE", "ALL"}) or "." in s or ":" in s)


def egx_ticker(symbol):
    s = str(symbol or "").strip().upper()
    return s.split(":")[-1].split(".")[0] + ".EGX"
