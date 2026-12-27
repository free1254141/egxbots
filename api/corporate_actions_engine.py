"""
Corporate Actions Engine — free, keyless EGX corporate-action news pipeline.

Detects and stores corporate actions (حقوق الاكتتاب، التجزئة، توزيعات الأرباح،
الأسهم المجانية، زيادة/تخفيض رأس المال، إعادة الشراء، الاستحواذ، النتائج)
into the Supabase `corporate_actions` table so the chatbot can ground its
answers on them.

Sources (all free, no API key):
    - Google News RSS (reuses news_sentiment_engine.fetch_google_news)
    - Classification is rule-based (bilingual regex), mirroring the sentiment
      lexicon approach used for `stock_news_sentiment`.

Two entry points:
    1. `process_news_list_for_corporate_actions()` — classify an already-fetched
       news list (called from process_exchange_news; zero extra network calls).
    2. `process_exchange_corporate_actions()` — full standalone pass
       (fetch + classify + save), used by run_corporate_actions_update.py.
"""

from api.rss_budget import RSSBudget, RSSUnavailable
import re
import os
import json
import hashlib
import math
import datetime as dt
import urllib.error
import urllib.parse
import urllib.request
from typing import List, Dict, Any, Optional, Tuple

from api.news_sentiment_engine import (
    fetch_google_news,
    analyze_sentiment,
    is_relevant_news,
    is_unrelated_news,
    parse_pub_date,
)

# ---------------------------------------------------------------------------
# Arabic normalization (same conventions as the rest of the codebase)
# ---------------------------------------------------------------------------

def _normalize_arabic(text: str) -> str:
    if not text:
        return ""
    return (
        text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
        .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
        .replace("\u0640", "")
        .lower()
    )


# ---------------------------------------------------------------------------
# Corporate-action taxonomy + bilingual patterns (ordered by specificity:
# first match wins so "حقوق اكتتاب" beats the generic "زيادة رأس المال"
# when both appear in one headline)
# ---------------------------------------------------------------------------

CORPORATE_ACTION_TYPES: List[Tuple[str, str, List[str], float]] = [
    (
        "rights_issue",
        "حقوق اكتتاب",
        [
            r"حق(?:وق)?\s*(?:ال)?اكتتاب",
            r"اكتتاب\s*(?:في|فى)?\s*(?:حق|زياده)",
            r"(?:ال)?اكتتاب\s*(?:في|فى)\s*زياده\s*راس",
            r"حق\s*الاولويه",
            r"نهايه\s*حق\s*(?:ال)?اكتتاب",
            r"سعر\s*فتح\s*حق",
            r"\brights?\s+(?:issue|offering|subscription)\b",
            r"\bsubscription\s+rights\b",
        ],
        0.9,
    ),
    (
        "dividend",
        "توزيعات أرباح",
        [
            r"توزيعات", r"توزيع\s*ارباح", r"كوبون", r"توزيع\s*نقدي",
            r"\bdividend", r"cash\s+distribution",
        ],
        0.85,
    ),
    (
        "bonus_shares",
        "أسهم مجانية (منحة)",
        [
            r"اسهم?\s*مجاني[هة]?", r"منح[هة]\s*(?:اسهم|حصص|سهم)", r"حصص\s*مجاني[هة]?",
            r"\bbonus\s+shares?\b", r"\bfree\s+shares?\b", r"\bstock\s+dividend\b",
        ],
        0.85,
    ),
    (
        "stock_split",
        "تجزئة السهم",
        [
            r"تجزئ[ةه]?\s*(?:ال)?سهم", r"سهم.{0,12}تجزئ", r"تجزئ[ةه]?.{0,12}الاسمي[هة]",
            r"تقسيم\s*(?:ال)?سهم", r"\bstock\s+split\b", r"\bshare\s+split\b",
        ],
        0.85,
    ),
    (
        "par_value_reduction",
        "تخفيض القيمة الاسمية",
        [
            r"تخفيض.{0,12}الاسمي[هة]", r"الاسمي[هة].{0,12}تخفيض",
            r"\bpar\s+value\s+reduction\b",
        ],
        0.8,
    ),
    (
        "capital_increase",
        "زيادة رأس المال",
        [
            r"زياده.{0,10}راس\s*(?:ال)?مال", r"زياده.{0,20}(?:المصدر|المدفوع)",
            r"رفع.{0,15}راس\s*(?:ال)?مال", r"\bcapital\s+increase\b",
            r"rais\w*\s+capital\b", r"\bshare\s+issue\b",
        ],
        0.8,
    ),
    (
        "capital_reduction",
        "تخفيض رأس المال",
        [
            r"تخفيض.{0,10}راس\s*(?:ال)?مال", r"تخفيض.{0,20}(?:المصدر|غير\s*المدفوع)",
            r"\bcapital\s+reduction\b", r"reduc\w*\s+capital\b",
        ],
        0.8,
    ),
    (
        "buyback",
        "إعادة شراء الأسهم",
        [
            r"اعاده\s*شراء", r"برنامج\s*استرداد", r"استرداد\s*اسهم",
            r"\bbuy-?back\b", r"\brepurchas", r"\btreasury\s+shares?\b",
        ],
        0.8,
    ),
    (
        "merger_acquisition",
        "استحواذ / اندماج",
        [
            r"استحواذ", r"اندماج", r"صفقه\s*(?:شراء|استحواذ|دمج)",
            r"\bacquisition\b", r"\bmerger\b", r"\bacquir\w*\b",
        ],
        0.75,
    ),
    (
        "earnings",
        "نتائج أعمال",
        [
            r"نتائج\s*(?:الاعمال|الربع|اعمال|النصف)", r"ارباح.{0,15}(?:الربع|النصف|العام|السنه|9|تسعه)",
            r"بيانات?\s*مالي[هة]", r"قوائم?\s*مالي[هة]", r"\bearnings\b",
            r"\bquarterly\s+results?\b", r"\bresults?\s+announcement\b",
        ],
        0.6,
    ),
]

_COMPILED_PATTERNS = [
    (action_type, label_ar, [re.compile(p) for p in patterns], base_conf)
    for action_type, label_ar, patterns, base_conf in CORPORATE_ACTION_TYPES
]


# ---------------------------------------------------------------------------
# Detail extraction (amounts / percentages / ratios inside the headline)
# ---------------------------------------------------------------------------

def _extract_details(title: str) -> Dict[str, Any]:
    details: Dict[str, Any] = {}
    pct = re.search(r"(\d+(?:\.\d+)?)\s*%", title)
    if pct:
        details["percentage"] = float(pct.group(1))
    amount = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:جنيه|ج\.?م\.?|le|egp)\b",
        _normalize_arabic(title),
    )
    if amount:
        details["amount_egp"] = float(amount.group(1))
    per_shares = re.search(r"(\d+(?:\.\d+)?)\s*(?:جنيه|ج\.?م\.?|le|egp)\s*(?:لكل|لـ|ا?ل?|لل)?\s*سهم", _normalize_arabic(title))
    if per_shares:
        details["amount_per_share_egp"] = float(per_shares.group(1))
    ratio = re.search(r"لكل\s*(?:سهم|اسهم)\s*(\d+(?:\.\d+)?\s*(?:سهم|اسهم))", _normalize_arabic(title))
    if ratio:
        details["ratio_per_share"] = ratio.group(1)
    return details


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def classify_corporate_action(title: str) -> Optional[Dict[str, Any]]:
    """
    Classify a headline as a corporate action.
    Returns None when the headline is not a corporate action.
    """
    if not title:
        return None
    normalized = _normalize_arabic(title)
    for action_type, label_ar, patterns, base_conf in _COMPILED_PATTERNS:
        if action_type == "dividend" and re.search(
            r"stock\s+dividend|اسهم?\s*مجاني|منح[هة]?\s*(?:اسهم|سهم)|توزيعات?\s*(?:ال)?مجاني", normalized, re.I
        ):
            continue
        if action_type == "bonus_shares" and re.search(r"توزيعات?\s*(?:ال)?مجاني[هة]", normalized):
            return {"action_type": action_type, "action_type_ar": label_ar, "confidence": base_conf, "details": _extract_details(title) or None}
        for pattern in patterns:
            if pattern.search(normalized) or pattern.search(title.lower()):
                details = _extract_details(title)
                return {
                    "action_type": action_type,
                    "action_type_ar": label_ar,
                    "confidence": round(base_conf + (0.1 if details else 0.0), 2),
                    "details": details or None,
                }
    return None


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def _dedupe_key(exchange: str, symbol: str, action_type: str, url: str, title: str) -> str:
    if url:
        identity = url.strip().lower()
    else:
        identity = hashlib.md5(_normalize_arabic(title).encode("utf-8")).hexdigest()[:20]
    return f"{exchange}|{symbol}|{action_type}|{identity}"


def _save_corporate_action(
    supabase,
    symbol: str,
    exchange: str,
    item: Dict[str, Any],
    classification: Dict[str, Any],
    origin: str,
) -> bool:
    title = item.get("title", "")
    url = item.get("link") or item.get("url")
    source = item.get("source") or "Google News"
    published = item.get("published") or item.get("publishedAt") or item.get("date")

    payload = {
        "symbol": symbol.split(".")[0].upper(),
        "exchange": exchange,
        "action_type": classification["action_type"],
        "title": title,
        "published_at": f"{published}T00:00:00Z" if published and len(str(published)) == 10 else published,
        "url": url,
        "source": source,
        "details": classification.get("details"),
        "confidence": classification.get("confidence", 0.5),
        "origin": origin,
        "dedupe_key": _dedupe_key(exchange, symbol, classification["action_type"], url or "", title),
        "updated_at": dt.datetime.utcnow().isoformat(),
    }

    sentiment = analyze_sentiment([item])
    payload["sentiment_score"] = sentiment.get("sentiment_score", 0.0)
    score = float(sentiment.get("sentiment_score", 0.0))
    payload["sentiment_label"] = "positive" if score > 0.15 else "negative" if score < -0.15 else "neutral"

    supabase.table("corporate_actions").upsert(payload, on_conflict="dedupe_key").execute()
    return True


PRICE_ADJUSTING_ACTION_TYPES = (
    "rights_issue",
    "bonus_shares",
    "stock_split",
    "par_value_reduction",
    "capital_increase",
    "capital_reduction",
    "dividend",
)

# A missing table in a regional database is a deployment/schema problem, not
# a per-scan event. Warn once per exchange per process until it is fixed.
_MISSING_CORPORATE_ACTIONS_TABLE_WARNED = set()
_SAUDI_CORPORATE_ACTIONS_REPAIR_ATTEMPTED = False

_SAUDI_CORPORATE_ACTIONS_SQL = """
create table if not exists public.corporate_actions (
  id bigserial primary key,
  symbol text not null,
  exchange text not null default 'TADAWUL',
  action_type text not null,
  title text not null,
  action_date date,
  published_at timestamptz,
  url text,
  source text,
  sentiment_score double precision,
  sentiment_label text,
  details jsonb,
  confidence double precision default 0.5,
  origin text default 'scheduler',
  dedupe_key text not null,
  created_at timestamptz default now(),
  updated_at timestamptz default now()
);
alter table public.corporate_actions
  add column if not exists symbol text,
  add column if not exists exchange text default 'TADAWUL',
  add column if not exists action_type text,
  add column if not exists title text,
  add column if not exists action_date date,
  add column if not exists published_at timestamptz,
  add column if not exists url text,
  add column if not exists source text,
  add column if not exists sentiment_score double precision,
  add column if not exists sentiment_label text,
  add column if not exists details jsonb,
  add column if not exists confidence double precision default 0.5,
  add column if not exists origin text default 'scheduler',
  add column if not exists dedupe_key text,
  add column if not exists created_at timestamptz default now(),
  add column if not exists updated_at timestamptz default now();
create unique index if not exists corporate_actions_dedupe_idx
  on public.corporate_actions (dedupe_key);
create index if not exists corporate_actions_symbol_published_idx
  on public.corporate_actions (symbol, exchange, published_at desc);
create index if not exists corporate_actions_type_published_idx
  on public.corporate_actions (action_type, published_at desc);
alter table public.corporate_actions enable row level security;
grant select, insert, update, delete on table public.corporate_actions to service_role;
grant usage, select on sequence public.corporate_actions_id_seq to service_role;
notify pgrst, 'reload schema';
""".strip()


def _repair_saudi_corporate_actions_table() -> bool:
    """Apply the idempotent Saudi migration once, using the runtime env token.

    The token value is read only from SAUDI_SUPABASE_ACCESS_TOKEN in the
    deployed environment and is never logged or returned.
    """
    global _SAUDI_CORPORATE_ACTIONS_REPAIR_ATTEMPTED
    if _SAUDI_CORPORATE_ACTIONS_REPAIR_ATTEMPTED:
        return False
    _SAUDI_CORPORATE_ACTIONS_REPAIR_ATTEMPTED = True

    token = (os.getenv("SAUDI_SUPABASE_ACCESS_TOKEN") or "").strip()
    if not token:
        print("[CA-ENGINE] SAUDI_SUPABASE_ACCESS_TOKEN is not configured; cannot repair corporate_actions.")
        return False

    saudi_url = (
        os.getenv("SAUDI_SUPABASE_URL")
        or os.getenv("NEXT_PUBLIC_SAUDI_SUPABASE_URL")
        or ""
    ).strip()
    host = urllib.parse.urlparse(saudi_url).hostname or ""
    project_ref = host.split(".")[0] if host.endswith(".supabase.co") else ""
    if not re.fullmatch(r"[a-z0-9]{20}", project_ref or ""):
        project_ref = "ughyugwlqbdxibklcddv"

    endpoints = [
        (
            f"https://api.supabase.com/v1/projects/{project_ref}/database/migrations",
            {
                "name": "20261220110000_saudi_corporate_actions",
                "query": _SAUDI_CORPORATE_ACTIONS_SQL,
            },
        ),
        (
            f"https://api.supabase.com/v1/projects/{project_ref}/database/query",
            {"query": _SAUDI_CORPORATE_ACTIONS_SQL},
        ),
    ]
    for url, payload in endpoints:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                status = int(getattr(response, "status", 200) or 200)
            if 200 <= status < 300:
                print("[CA-ENGINE] Applied Saudi corporate_actions migration via Management API.")
                return True
            print(f"[CA-ENGINE] Saudi corporate_actions repair returned HTTP {status}.")
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            detail = detail.replace(token, "[redacted]") if token else detail
            print(
                "[CA-ENGINE] Saudi corporate_actions repair failed "
                f"with HTTP {exc.code}: {detail}"
            )
        except Exception as exc:
            print(f"[CA-ENGINE] Saudi corporate_actions repair failed: {type(exc).__name__}")
    return False


def _price_adjusting_evidence(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract explicit, executed corporate-action evidence (never infer it).

    Current classified-news rows usually contain only a publication date and
    headline-derived details. Those are intentionally not enough. A usable row
    must document an exact effective/ex-date, an adjustment multiplier, and an
    explicit executed/confirmed state plus provenance.
    """
    details = row.get("details") if isinstance(row.get("details"), dict) else {}
    raw_date = (details.get("effective_ex_date") or details.get("ex_date") or
                details.get("effective_date"))
    try:
        exact_day = dt.date.fromisoformat(str(raw_date)[:10]).isoformat()
    except (TypeError, ValueError):
        return None
    raw_factor = (details.get("price_adjustment_factor") or
                  details.get("adjustment_factor"))
    if isinstance(raw_factor, bool):
        return None
    try:
        factor = float(raw_factor)
    except (TypeError, ValueError):
        return None
    if not (factor > 0 and factor != 1.0 and math.isfinite(factor)):
        return None
    state = str(details.get("status") or details.get("transaction_status") or "").strip().lower()
    executed = details.get("executed") is True or state in {"executed", "effective", "completed"}
    if details.get("confirmed") is not True or not executed:
        return None
    provenance = details.get("provenance") or details.get("source_url") or row.get("url") or row.get("source")
    if not provenance:
        return None
    return {
        "date": exact_day,
        "factor": factor,
        "confirmed": True,
        "provenance": str(provenance),
        "executed": True,
        "action_type": str(row.get("action_type") or ""),
        "source": str(row.get("source") or "corporate_actions"),
    }


def load_price_adjusting_action_dates(
    client: Any,
    exchange: str = "EGX",
    since_days: int = 200,
) -> Dict[str, List[Dict[str, Any]]]:
    """Load only documented executed price actions keyed by uppercase symbol.

    ``since_days`` is kept for call compatibility; publication date is not an
    eligibility condition because it is not the event's effective date.
    """
    if client is None:
        return {}
    by_symbol: Dict[str, List[Dict[str, Any]]] = {}
    ex = str(exchange or "EGX").strip().upper()
    try:
        res = (
            client.table("corporate_actions")
            .select("symbol,action_type,action_date,published_at,details,url,source")
            .eq("exchange", ex)
            .in_("action_type", list(PRICE_ADJUSTING_ACTION_TYPES))
            .order("published_at", desc=True)
            .limit(2000)
            .execute()
        )
        for row in getattr(res, "data", None) or []:
            sym = str(row.get("symbol") or "").split(".")[0].strip().upper()
            evidence = _price_adjusting_evidence(row)
            if not sym or evidence is None:
                continue
            records = by_symbol.setdefault(sym, [])
            if evidence not in records:
                records.append(evidence)
    except Exception as exc:
        if "PGRST205" in str(exc):
            if ex in ("TADAWUL", "TASI"):
                _repair_saudi_corporate_actions_table()
            if ex not in _MISSING_CORPORATE_ACTIONS_TABLE_WARNED:
                _MISSING_CORPORATE_ACTIONS_TABLE_WARNED.add(ex)
                print(
                    "[CA-ENGINE] corporate_actions is missing from the "
                    f"{ex} database schema cache; apply the corporate_actions "
                    "migration to that regional Supabase project. "
                    "Continuing without corporate-action price adjustment."
                )
        else:
            print(f"[CA-ENGINE] Could not load verified price-adjusting actions for {exchange}: {exc}")
    return by_symbol


def verify_symbol_corporate_action_live(
    client: Any,
    symbol: str,
    exchange: str,
    event_day: str,
) -> Optional[Dict[str, Any]]:
    """Return exact-day documented evidence only; headline dates never verify execution."""
    clean_sym = str(symbol or "").split(".")[0].strip().upper()
    if not clean_sym:
        return None
    raw_ex = str(exchange or "EGX").strip().upper()
    ex = "TADAWUL" if raw_ex in {"TADAWUL", "TASI", "SA", "SR"} else raw_ex
    try:
        exact_day = dt.date.fromisoformat(str(event_day)[:10]).isoformat()
    except (ValueError, TypeError):
        return None

    if client is not None:
        try:
            rows = (
                client.table("corporate_actions")
                .select("action_type,action_date,published_at,details,url,source")
                .eq("symbol", clean_sym)
                .eq("exchange", ex)
                .in_("action_type", list(PRICE_ADJUSTING_ACTION_TYPES))
                .order("published_at", desc=True)
                .limit(100)
                .execute()
            ).data or []
            matches = []
            for row in rows:
                evidence = _price_adjusting_evidence(row)
                if evidence and evidence["date"] == exact_day:
                    matches.append(evidence)
            factors = {round(float(r["factor"]), 12) for r in matches}
            if len(factors) == 1:
                return matches[0]
            if len(factors) > 1:
                return None
        except Exception:
            pass

    # Yahoo's split ledger provides an exact effective date and ratio. Convert
    # its documented N-for-1 split ratio into the multiplier for old prices.
    # No nearest-date/window match is allowed.
    try:
        import yfinance as yf
        suffix = ".SR" if ex == "TADAWUL" else ".CA"
        splits = yf.Ticker(f"{clean_sym}{suffix}").splits
        if splits is not None and not splits.empty:
            exact_matches = []
            for ts, ratio in splits.items():
                try:
                    split_day = (ts.date() if hasattr(ts, "date") else
                                 dt.date.fromisoformat(str(ts)[:10])).isoformat()
                    numeric_ratio = float(ratio)
                    if split_day == exact_day and numeric_ratio > 0 and math.isfinite(numeric_ratio) and numeric_ratio != 1.0:
                        exact_matches.append(numeric_ratio)
                except (TypeError, ValueError):
                    continue
            if len(exact_matches) == 1:
                ratio = exact_matches[0]
                return {
                    "date": exact_day,
                    "factor": 1.0 / ratio,
                    "confirmed": True,
                    "executed": True,
                    "provenance": f"Yahoo Finance split ledger exact date {exact_day}; ratio {ratio:g}:1",
                    "source": "yfinance_splits",
                    "action_type": "stock_split",
                }
    except Exception:
        pass
    return None


def process_news_list_for_corporate_actions(
    symbol: str,
    exchange: str,
    news_items: List[Dict[str, Any]],
    supabase=None,
    origin: str = "scheduler",
    company_name: str = "",
) -> int:
    """
    Classify an already-fetched news list and store corporate actions.
    Returns the number of stored actions (0 when nothing matched or on failure).

    Every headline is relevance-checked against the symbol first: a generic
    article returned by the RSS query (e.g. "EGX approves Edita's capital
    increase") must never be stored as an action for unrelated symbols.
    """
    try:
        if supabase is None:
            import api.stock_ai as stock_ai
            stock_ai._init_supabase()
            supabase = stock_ai.supabase
        if not supabase or not news_items:
            return 0

        saved = 0
        for item in news_items:
            title = item.get("title", "")
            if not is_relevant_news(title, symbol, company_name) or is_unrelated_news(title):
                continue
            classification = classify_corporate_action(title)
            if not classification:
                continue
            try:
                _save_corporate_action(supabase, symbol, exchange, item, classification, origin)
                saved += 1
            except Exception as e:
                print(f"[CA-ENGINE] Failed saving action for {symbol}: {e}")
        return saved
    except Exception as e:
        print(f"[CA-ENGINE] process_news_list error for {symbol}: {e}")
        return 0


def fetch_corporate_action_news(
    symbol: str,
    company_name: str = "",
    days_back: int = 30,
    rss_budget=None,
    exchange: str = "EGX",
) -> List[Dict[str, Any]]:
    """
    Fetch news likely to contain corporate actions for a symbol using
    keyless Google News RSS with targeted bilingual queries.
    """
    import urllib.parse
    import urllib.request
    import xml.etree.ElementTree as ET
    import email.utils

    rss_budget = rss_budget or RSSBudget(seconds=30)
    successful_before = rss_budget.succeeded
    clean_sym = symbol.split(".")[0].upper()
    subject = company_name or clean_sym
    ex_upper = str(exchange or "EGX").strip().upper()
    is_saudi = ex_upper in ("TADAWUL", "TASI", "SA", "SR")
    if is_saudi:
        queries = [
            f'{subject} (اكتتاب OR توزيعات OR تجزئة OR منحة OR "رأس المال") تداول',
            f'{clean_sym} (dividend OR split OR "rights issue" OR bonus) Tadawul',
        ]
        gl = "SA"
    else:
        queries = [
            f'{subject} (اكتتاب OR توزيعات OR تجزئة OR منحة OR "رأس المال")',
            f'{clean_sym} (dividend OR split OR "rights issue" OR bonus) EGX',
        ]
        gl = "EG"

    items: Dict[str, Dict[str, Any]] = {}
    cutoff_date = dt.date.today() - dt.timedelta(days=days_back)

    for query in queries:
        if rss_budget.stopped:
            break
        try:
            hl = "ar" if any("\u0600" <= ch <= "\u06FF" for ch in query) else "en"
            url = (
                "https://news.google.com/rss/search?q="
                + urllib.parse.quote(query) + f"&hl={hl}&gl={gl}&ceid={gl}:{hl}"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            root = rss_budget.fetch(req)

            for item_el in root.findall(".//item"):
                title_el = item_el.find("title")
                link_el = item_el.find("link")
                pub_el = item_el.find("pubDate")
                source_el = item_el.find("source")
                if title_el is None or link_el is None:
                    continue
                title = title_el.text or ""
                link = link_el.text or ""
                pub_str = pub_el.text if pub_el is not None else None
                # parse_pub_date returns a date so it compares safely with
                # cutoff_date (a datetime raises TypeError and silently kept
                # undated items before).
                published = parse_pub_date(pub_str)
                if published is not None and published < cutoff_date:
                    continue
                if link not in items:
                    items[link] = {
                        "title": title,
                        "link": link,
                        "published": published.isoformat() if published else None,
                        "source": source_el.text if source_el is not None else "Google News",
                    }
        except Exception as e:
            print(f"[CA-ENGINE] Query '{query}' failed: {e}")

    if rss_budget.succeeded == successful_before:
        raise RSSUnavailable("No valid corporate-action RSS response for this symbol")
    return list(items.values())


def process_exchange_corporate_actions(exchange: str, symbols: List[str], days_back: int = 30, progress_callback=None) -> Tuple[bool, int]:
    """
    Full standalone pass: fetch targeted CA news per symbol, classify, save.
    """
    import time

    try:
        import api.stock_ai as stock_ai
        stock_ai._init_supabase()
        if not stock_ai.supabase:
            print("[CA-ENGINE] Supabase not initialized. Skipping.")
            return False, 0
        supabase = stock_ai.supabase
    except Exception as e:
        print(f"[CA-ENGINE] Supabase init error: {e}")
        return False, 0

    # Company names improve recall (many headlines use the Arabic company name)
    # and are required for the relevance check that keeps generic market
    # articles from being stored as actions for unrelated symbols.
    name_map: Dict[str, str] = {}
    subject_map: Dict[str, str] = {}
    try:
        from api.news_sentiment_engine import load_company_names
        aliases = load_company_names(supabase)
        for sym, names in aliases.items():
            name_map[sym] = ", ".join(names)
            arabic = [n for n in names if any("\u0600" <= ch <= "\u06FF" for ch in n)]
            subject_map[sym] = max(arabic, key=len) if arabic else (names[0] if names else "")
    except Exception:
        pass

    saved_total = 0
    print(f"[CA-ENGINE] Processing corporate actions for {len(symbols)} symbols...")
    budget = RSSBudget()
    processed = 0
    for index, symbol in enumerate(symbols):
        if budget.stopped:
            break
        try:
            clean_sym = symbol.split(".")[0].upper()
            news = fetch_corporate_action_news(
                symbol,
                subject_map.get(clean_sym, ""),
                days_back=days_back,
                rss_budget=budget,
                exchange=exchange,
            )
            saved_total += process_news_list_for_corporate_actions(
                clean_sym,
                exchange,
                news,
                supabase=supabase,
                company_name=name_map.get(clean_sym, ""),
            )
            processed += 1
            time.sleep(0.15)
        except Exception as e:
            print(f"[CA-ENGINE] Error processing {symbol}: {e}")
        finally:
            if progress_callback and (index % 5 == 0 or budget.stopped or index == len(symbols)-1):
                progress_callback({"processed": index+1, "total": len(symbols), "saved": saved_total, **budget.summary()})

    print(f"[CA-ENGINE] Done — {saved_total} corporate actions stored/refreshed.")
    is_ok = not budget.is_outage and (budget.succeeded > 0 or processed == len(symbols))
    return is_ok, saved_total
