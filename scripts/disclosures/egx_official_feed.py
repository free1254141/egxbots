"""Public EGX filing discovery, with a local durable shadow queue. No production writes."""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sqlite3
from time import monotonic
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

# Public transport used by the Exchange's own News Center disclosure tab.
EGX_NEWS_SEARCH = "https://beta.egx.com.eg/api/bff/egx/news-search"
_DISCLOSURE_SECTIONS = (3, 4, 5, 6, 7, 8, 16)
_PAGE_SIZE = 50
_MAX_SEARCH_PAGES = 16
_SEARCH_DEADLINE_SECONDS = 65
CAIRO = ZoneInfo("Africa/Cairo")
_MARKER = '"disclosureNews":'
_MAX_PAGE_BYTES = 1_500_000
_MAX_FILINGS = 35
_FILE = re.compile(r"/downloads/Bulletins/(\d{1,12}_\d{1,4}\.pdf)", re.I)
_ISIN = re.compile(r"EGS[A-Z0-9]{9}")
_TICKER = re.compile(r"\b([A-Z][A-Z0-9]{1,9})\.CA\b")


class PublicMarkup(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_script = False
        self.scripts = []
        self.parts = []
        self.links = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            self.in_script = True
            self.parts = []
        if tag == "a":
            self.links.extend(v for k, v in attrs if k == "href" and isinstance(v, str))

    def handle_data(self, data):
        if self.in_script:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.in_script:
            self.scripts.append("".join(self.parts))
            self.in_script = False


def _filing_rows(html):
    page = PublicMarkup()
    page.feed(html)
    decoder = json.JSONDecoder()
    prefix = "self.__next_f.push("
    for script in page.scripts:
        for raw_line in script.splitlines():
            line = raw_line.strip().rstrip(";")
            if not line.startswith(prefix) or not line.endswith(")"):
                continue
            try:
                packet = json.loads(line[len(prefix):-1])
                data = packet[1] if isinstance(packet, list) and len(packet) == 2 and packet[0] == 1 else ""
                if not isinstance(data, str) or _MARKER not in data:
                    continue
                start = data.index(_MARKER) + len(_MARKER)
                records, _ = decoder.raw_decode(data[start:].lstrip())
                if isinstance(records, list):
                    return records
            except (ValueError, IndexError):
                continue
    raise ValueError("official_public_list_unavailable")


def parse_public_disclosures(html, *, now=None, days=7):
    # Legacy fixture parser. A home page snapshot is not a complete discovery feed.
    return _parse_rows(_filing_rows(html), now=now, days=days)[:_MAX_FILINGS]


def _parse_rows(rows, *, now=None, days=7):
    today = ((now or datetime.now(timezone.utc)).astimezone(CAIRO)).date()
    since = today - timedelta(days=min(14, max(1, days)))
    output = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        identity = row.get("code")
        isin = str(row.get("isin") or "").strip()
        if type(identity) is not int or not 0 < identity < 10**10 or not _ISIN.fullmatch(isin):
            continue
        try:
            stamp = datetime.fromisoformat(row.get("dateStamp") or "")
            if stamp.tzinfo is None:
                # EGX's Cairo-local publication clock: the official #299650
                # page shows 4:52 PM for the raw stamp 2026-12-17T16:52:20.
                stamp = stamp.replace(tzinfo=CAIRO)
            published = stamp.astimezone(CAIRO).date()
        except (TypeError, ValueError):
            continue
        if not since <= published <= today:
            continue
        title = row.get("headingArabic") or row.get("heading") or ""
        if not isinstance(title, str) or not title.strip():
            continue
        title = title.strip()
        parts = [row.get(name) for name in ("headingArabic", "heading", "contentArabic", "content")]
        tickers = set(_TICKER.findall(" ".join(x for x in parts if isinstance(x, str))))
        if len(tickers) != 1:
            continue
        body = PublicMarkup()
        for name in ("contentArabic", "content"):
            if isinstance(row.get(name), str):
                body.feed(row[name])
        urls = []
        for href in body.links:
            try:
                split = urlsplit(href)
            except ValueError:
                continue
            if (split.scheme or split.netloc) and (split.scheme != "https" or split.netloc.lower() not in {
                "www.egx.com.eg", "egx.com.eg", "beta.egx.com.eg"
            }):
                continue
            m = _FILE.fullmatch(split.path)
            if m and not split.query and not split.fragment:
                name = m.group(1)
                candidate = "https://beta.egx.com.eg/api/news-attachments/" + name
                if candidate not in urls:
                    urls.append(candidate)
        attachments = row.get("attachments")
        for item in attachments if isinstance(attachments, list) else []:
            if not isinstance(item, dict) or str(item.get("webFlag") or "").upper() != "Y":
                continue
            name = item.get("fileName")
            if isinstance(name, str) and _FILE.fullmatch("/downloads/Bulletins/" + name):
                url = "https://beta.egx.com.eg/api/news-attachments/" + name
                if url not in urls:
                    urls.append(url)
        key = f"egx:{identity}"
        output[key] = {
            "announcement_id": key, "announcement_url": f"https://beta.egx.com.eg/ar/news/{identity}",
            "source_url": urls[0] if urls else None, "attachments": urls[:8],
            "source_mirrors": ["https://www.egx.com.eg/downloads/Bulletins/" + urls[0].rsplit("/", 1)[1]]
            if urls else [],
            "title": title[:400], "published_date": published.isoformat(),
            "allowed_symbols": list(tickers), "isin": isin,
        }
    return sorted(output.values(), key=lambda r: (r["published_date"], int(r["announcement_id"].split(":")[1])), reverse=True)


def _read_search_page(client, payload, *, deadline):
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise ValueError("official_search_deadline")
    timeout = httpx.Timeout(min(9.0, remaining), connect=min(4.0, remaining))
    with client.stream("POST", EGX_NEWS_SEARCH, json=payload,
                       headers={"accept": "application/json", "x-egx-bff-request": "1"},
                       timeout=timeout, follow_redirects=False) as response:
        if response.status_code != 200 or "application/json" not in response.headers.get("content-type", ""):
            raise ValueError("official_search_unavailable")
        data = bytearray()
        for chunk in response.iter_bytes():
            if len(data) + len(chunk) > _MAX_PAGE_BYTES or monotonic() > deadline:
                raise ValueError("official_search_page_exceeds_limit")
            data.extend(chunk)
    try:
        return json.loads(data)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("official_search_invalid_json") from exc


def _discover(client, *, now, days):
    today = now.astimezone(CAIRO).date()
    since = today - timedelta(days=days)
    deadline = monotonic() + _SEARCH_DEADLINE_SECONDS
    recorded_meta = None
    all_rows = []
    ids = set()
    for number in range(1, _MAX_SEARCH_PAGES + 1):
        page = _read_search_page(client, {
            "marketSessionNews": False, "secIds": list(_DISCLOSURE_SECTIONS),
            "interval": 50, "pageNumber": number, "pageSize": _PAGE_SIZE, "count": 50,
            "dateFrom": since.isoformat(), "dateTo": today.isoformat(),
        }, deadline=deadline)
        if not isinstance(page, dict) or page.get("success") is not True:
            raise ValueError("official_search_invalid_response")
        total, pages, size = (page.get(k) for k in ("totalCount", "totalPages", "pageSize"))
        actual = page.get("pageNumber")
        rows = page.get("data")
        if (type(actual) is not int or actual != number or type(total) is not int or total < 0
                or type(size) is not int or size != _PAGE_SIZE or type(pages) is not int
                or pages not in ({0, 1} if total == 0 else {(total + size - 1) // size})
                or not isinstance(rows, list) or len(rows) != max(0, min(size, total - (number - 1) * size))):
            raise ValueError("official_search_invalid_pagination")
        if pages > _MAX_SEARCH_PAGES:
            raise ValueError("official_search_window_exceeds_page_limit")
        meta = (total, pages, size)
        if recorded_meta is not None and meta != recorded_meta:
            raise ValueError("official_search_changed_during_pagination")
        recorded_meta = meta
        for row in rows:
            code = row.get("code") if isinstance(row, dict) else None
            if type(code) is not int or not 0 < code < 10**10 or code in ids:
                raise ValueError("official_search_invalid_or_overlapping_rows")
            ids.add(code)
            all_rows.append(row)
        if number >= pages:
            return _parse_rows(all_rows, now=now, days=days)
    raise ValueError("official_search_window_exceeds_page_limit")


def discover(*, now=None, days=7, client=None):
    """Read every page in the bounded official News Center window, never a partial snapshot."""
    if type(days) is not int or not 1 <= days <= 14:
        raise ValueError("official_search_days_out_of_range")
    now = now or datetime.now(timezone.utc)
    if client is not None:
        return _discover(client, now=now, days=days)
    with httpx.Client() as client:
        return _discover(client, now=now, days=days)


def _open_ledger(path):
    path = Path(path)
    if not path.is_absolute() or not path.parent.is_dir():
        raise ValueError("disclosure ledger requires an absolute path in an existing persistent directory")
    db = sqlite3.connect(path, timeout=5)
    db.executescript("""
        create table if not exists disclosure_shadow_days (cairo_day text primary key);
        create table if not exists disclosure_shadow_free_passes (
          cairo_day text primary key, attempts integer not null default 0
        );
        create table if not exists disclosure_live_passes (
          cairo_day text primary key, attempts integer not null, last_pass_at text not null
        );
        create table if not exists disclosure_shadow_items (
          announcement_id text primary key, payload text not null, state text not null,
          attempt_day text, outcome text
        );
    """)
    return db


def run_discovery_shadow(path, process, *, read_feed=discover, utc_now=None, prioritize_recent=False,
                         reuse_publish_retry=False, live_multi_pass=False, claim_live_phase=None, published_ids=None):
    """Shadow retains its single paid pass. Live has bounded phase retries.

    The SQLite queue is a local work scheduler, not the authoritative paid
    quota: live source claims and per-call reserves are durable in Supabase.
    """
    from contextlib import closing
    checked_at = (utc_now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day = checked_at.astimezone(CAIRO).date().isoformat()
    try:
        records = read_feed()
    except (httpx.HTTPError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, ValueError) and str(exc).startswith("official_") else type(exc).__name__
        return {"status": "shadow_official_feed_unavailable", "added": 0, "feed_error": reason[:100]}
    detected_dates = [str(x.get("published_date")) for x in records if x.get("published_date")]
    freshness = {
        "feed_checked_at": checked_at.isoformat(),
        "feed_cairo_day": day,
        "latest_discovered_date": max(detected_dates, default=None),
        "today_discovered": sum(d == day for d in detected_dates),
        # Missing official attachments are not a completed ingestion, but a
        # historical unattached notice outside the discovery window must not
        # permanently block every future day's report.
        "discovered_without_attachment": sum(not x.get("source_url") for x in records),
    }
    with closing(_open_ledger(path)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            # Only new, durable live batches carry this marker. Never reclaim a
            # legacy reservation of unknown origin or modify shadow reservations.
            if live_multi_pass and claim_live_phase is not None:
                cutoff = (checked_at - timedelta(minutes=30)).isoformat()
                db.execute("""update disclosure_shadow_items set
                    state=case when json_extract(outcome,'$.retry.reason')='publish_failed'
                               then 'publish_retry' else 'queued' end,
                    outcome=json_extract(outcome,'$.retry')
                    where state='reserved' and json_valid(outcome)
                    and json_extract(outcome,'$.live_v3_reserved_at') <= ?""", (cutoff,))
            # Do not send one PDF as an interpretation of a notice with other distinct,
            # potentially complementary documents. Same-file mirrors live separately.
            db.executemany(
                """
                insert into disclosure_shadow_items values (?, ?, ?, null, null)
                on conflict(announcement_id) do update set
                    payload = excluded.payload,
                    state = case when excluded.state = 'queued'
                                      and disclosure_shadow_items.state in ('source_unavailable','publish_retry')
                                 then disclosure_shadow_items.state else excluded.state end,
                    attempt_day = case when disclosure_shadow_items.state in ('needs_review','published','verified') then null
                                       else disclosure_shadow_items.attempt_day end,
                    outcome = case when disclosure_shadow_items.state in ('needs_review','published','verified') then null
                                   else disclosure_shadow_items.outcome end
                where disclosure_shadow_items.state in ('queued','source_unavailable','no_attachment','multiple_attachments','publish_retry')
                   or (disclosure_shadow_items.state = 'needs_review'
                       and coalesce(disclosure_shadow_items.attempt_day, '') < ?
                       and (json_extract(disclosure_shadow_items.payload, '$.source_url') is not json_extract(excluded.payload, '$.source_url')
                         or json_extract(disclosure_shadow_items.payload, '$.attachments') is not json_extract(excluded.payload, '$.attachments')))
                   or (? = 1 and disclosure_shadow_items.state in ('published','verified')
                       and (json_extract(disclosure_shadow_items.payload, '$.source_url') is not json_extract(excluded.payload, '$.source_url')
                         or json_extract(disclosure_shadow_items.payload, '$.attachments') is not json_extract(excluded.payload, '$.attachments')
                         or json_extract(disclosure_shadow_items.payload, '$.title') is not json_extract(excluded.payload, '$.title')
                         or json_extract(disclosure_shadow_items.payload, '$.published_date') is not json_extract(excluded.payload, '$.published_date')
                         or json_extract(disclosure_shadow_items.payload, '$.isin') is not json_extract(excluded.payload, '$.isin')
                         or json_extract(disclosure_shadow_items.payload, '$.allowed_symbols') is not json_extract(excluded.payload, '$.allowed_symbols')))
                """,
                [(x["announcement_id"], json.dumps(x, ensure_ascii=False),
                  "no_attachment" if not x["source_url"] else
                  "multiple_attachments" if len(x.get("attachments", [])) > 1 else "queued", day, int(live_multi_pass))
                 for x in records],
            )
            comparator = "<=" if live_multi_pass else "<"
            eligible = f"state = 'queued' or (state in ('source_unavailable','publish_retry') and coalesce(attempt_day, '') {comparator} ?)"
            # A fresh SQLite ledger may contain a whole batch of already
            # published items. Rank them last, without skipping evidence checks.
            db.execute("create temp table known_live (id text primary key)")
            if live_multi_pass and published_ids is not None:
                fresh = [r[0] for r in db.execute("""select announcement_id from disclosure_shadow_items
                    where state='queued' and attempt_day is null order by announcement_id desc limit 800""")]
                if len(fresh) > 20:
                    try:
                        present = published_ids(fresh)
                    except Exception:
                        present = ()
                    db.executemany("insert or ignore into known_live values (?)", [(k,) for k in present])
            # Reserve half the bounded daily batch for recent notices; use the
            # remaining slots for backlog. New filings cannot be starved by
            # old unavailable PDFs, and old filings still get a fair turn.
            recent = []
            if prioritize_recent:
                # The public archive can lag the current session. Reserve
                # recent prior-session work as well as same-day notices.
                # Give one slot to a previously attempted RECENT source that
                # may only now be indexed, rather than always exhaust untouched
                # rows first. This never takes the ten oldest/backlog slots.
                delayed = db.execute("""
                    select announcement_id, payload from disclosure_shadow_items
                    where state in ('source_unavailable','publish_retry') and attempt_day = ?
                      and json_extract(payload, '$.published_date') >= date(?, '-6 days')
                    order by case state when 'publish_retry' then 0 else 1 end,
                             json_extract(payload, '$.published_date') desc, announcement_id desc
                    limit 1
                """, (day, day)).fetchall() if live_multi_pass else []
                delayed_id = delayed[0][0] if delayed else ""
                today_rows = db.execute(f"""
                    select announcement_id, payload from disclosure_shadow_items
                    where ({eligible}) and json_extract(payload, '$.published_date') = ?
                      and announcement_id <> ?
                    order by announcement_id in (select id from known_live), coalesce(attempt_day, ''), announcement_id desc
                    limit 10
                """, (day, day, delayed_id)).fetchall()
                prior_rows = db.execute(f"""
                    select announcement_id, payload from disclosure_shadow_items
                    where ({eligible}) and json_extract(payload, '$.published_date') < ?
                      and json_extract(payload, '$.published_date') >= date(?, '-6 days')
                      and announcement_id <> ?
                    order by announcement_id in (select id from known_live), json_extract(payload, '$.published_date') desc,
                             coalesce(attempt_day, ''), announcement_id desc
                    limit 10
                """, (day, day, day, delayed_id)).fetchall()
                # A seven-date recent window (today + six prior Cairo calendar
                # dates) covers the normal weekend; older notices remain eligible
                # through the oldest half. Share recent slots when both buckets
                # have work, so a busy new session cannot starve yesterday.
                slots = 10 - len(delayed)
                today_take = min(len(today_rows), max(5 - len(delayed), slots - len(prior_rows)))
                prior_take = min(len(prior_rows), slots - today_take)
                today_rows = today_rows[:today_take]
                prior_rows = prior_rows[:prior_take]
                recent.extend(delayed)
                for i in range(max(len(today_rows), len(prior_rows))):
                    if i < len(today_rows):
                        recent.append(today_rows[i])
                    if i < len(prior_rows):
                        recent.append(prior_rows[i])
            exclude = " and announcement_id not in (" + ",".join("?" for _ in recent) + ")" if recent else ""
            older = db.execute(f"""
                select announcement_id, payload from disclosure_shadow_items
                where ({eligible}){exclude}
                order by announcement_id in (select id from known_live), coalesce(attempt_day, ''), json_extract(payload, '$.published_date') asc, announcement_id
                limit ?
            """, (day, *(identity for identity, _ in recent), 20 - len(recent))).fetchall()
            # Interleave rather than putting all old work at the end of the
            # time budget. Both sets are disjoint.
            candidates = []
            for i in range(max(len(recent), len(older))):
                if i < len(recent): candidates.append(recent[i])
                if i < len(older): candidates.append(older[i])
            counts = dict(db.execute("select state, count(*) from disclosure_shadow_items group by state"))
            if not candidates:
                return {"status": "shadow_no_new_documents", "discovered": len(records), "added": 0, "queue_states": counts, **freshness}
            if live_multi_pass:
                prior = db.execute("select attempts,last_pass_at from disclosure_live_passes where cairo_day=?", (day,)).fetchone()
                legacy = db.execute("select 1 from disclosure_shadow_days where cairo_day=?", (day,)).fetchone()
                reason = None
                if legacy and not prior:
                    reason = "legacy_single_pass_claimed"
                elif prior:
                    if prior[0] >= 3:
                        reason = "bounded_source_attempts_exhausted"
                    else:
                        try:
                            if checked_at - datetime.fromisoformat(prior[1]) < timedelta(minutes=30):
                                reason = "source_pass_cooldown"
                        except (ValueError, TypeError):
                            reason = "source_pass_state_invalid"
                if reason:
                    return {"status": "shadow_daily_run_already_claimed", "discovered": len(records), "added": 0,
                            "queue_states": counts, "claim_reason": reason, **freshness}
                if claim_live_phase is not None:
                    reason = claim_live_phase()
                    if type(reason) is int and 1 <= reason <= 3:
                        freshness["live_source_passes_today"] = reason
                        reason = None
                    if reason:
                        return {"status": "shadow_daily_run_already_claimed", "discovered": len(records), "added": 0,
                                "queue_states": counts, "claim_reason": reason, **freshness}
                db.execute("""insert into disclosure_live_passes values (?, 1, ?)
                    on conflict(cairo_day) do update set attempts=attempts+1,last_pass_at=excluded.last_pass_at""",
                           (day, checked_at.isoformat()))
            else:
                free_passes = db.execute("select attempts from disclosure_shadow_free_passes where cairo_day=?", (day,)).fetchone()
                if prioritize_recent and free_passes and free_passes[0] >= 3:
                    return {"status": "shadow_daily_run_already_claimed", "discovered": len(records), "added": 0,
                            "queue_states": counts, "claim_reason": "bounded_source_attempts_exhausted", **freshness}
                claim = db.execute("insert or ignore into disclosure_shadow_days values (?)", (day,))
                if not claim.rowcount:
                    return {"status": "shadow_daily_run_already_claimed", "discovered": len(records), "added": 0, "queue_states": counts, **freshness}
                if prioritize_recent:
                    db.execute("""insert into disclosure_shadow_free_passes values (?, 1)
                        on conflict(cairo_day) do update set attempts=attempts+1""", (day,))
            retries = {}
            if reuse_publish_retry:
                ids = [identity for identity, _ in candidates]
                placeholders = ",".join("?" for _ in ids)
                for identity, stored in db.execute(f"""
                    select announcement_id, outcome from disclosure_shadow_items
                    where state='publish_retry' and announcement_id in ({placeholders})
                """, ids):
                    try:
                        value = json.loads(stored)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(value, dict) and value.get("reason") == "publish_failed":
                        retries[identity] = value
            def reservation(identity):
                if not live_multi_pass or claim_live_phase is None:
                    return None
                return json.dumps({"live_v3_reserved_at": checked_at.isoformat(), "retry": retries.get(identity)})
            db.executemany("""update disclosure_shadow_items set state='reserved', attempt_day=?,
                              outcome=coalesce(?,outcome) where announcement_id=?""",
                           [(day, reservation(identity), identity) for identity, _ in candidates])
        entries = [json.loads(blob) for _, blob in candidates]
        outcomes, usage = process(entries, retries) if reuse_publish_retry else process(entries)
        # A crashed/unknown request stays reserved and must not be blindly sent again.
        with db:
            for (identity, _), value in zip(candidates, outcomes):
                state = value.get("_ledger_state") or (
                    "verified" if value.get("status") == "verified" else "needs_review"
                )
                if value.get("reason") == "source_read_failed":
                    state = "source_unavailable"  # Retry at the next bounded live phase, or next shadow day.
                elif value.get("reason") in {"budget_not_started", "related_context_unavailable", "source_claim_pending", "source_retry_waiting_day"}:
                    state = "queued"  # A later day can claim only known untouched work.
                stored = {k: v for k, v in value.items() if k != "_ledger_state"}
                if identity in retries and value.get("reason") in {
                    "source_read_failed", "budget_not_started", "related_context_unavailable", "source_claim_pending",
                }:
                    # A transient pre-model failure must not discard earlier verified
                    # work. A later attempt still has to re-read and match the source.
                    state, stored = "publish_retry", retries[identity]
                db.execute("update disclosure_shadow_items set state=?,outcome=? where announcement_id=?",
                           (state, json.dumps(stored, ensure_ascii=False), identity))
            # Only a completed, demonstrably pre-model pass may release the
            # paid-day reservation. Unknown/crashed requests keep the claim.
            # Subsequent phases can try other queued filings, not repeat the
            # same unavailable attachment on the same Cairo day.
            free_pass = (not live_multi_pass and prioritize_recent and len(outcomes) == len(candidates)
                         and isinstance(usage, dict) and type(usage.get("calls")) is int and usage["calls"] == 0
                         and all(x.get("reason") in {"source_read_failed", "budget_not_started", "related_context_unavailable", "already_published"}
                                 for x in outcomes))
            if free_pass:
                db.execute("delete from disclosure_shadow_days where cairo_day=?", (day,))
        selected_dates = [str(x.get("published_date")) for x in entries if x.get("published_date")]
        published_dates = [str(x.get("published_date")) for x, outcome in zip(entries, outcomes)
                           if x.get("published_date") and outcome.get("publish_status") in ("published", "already_published")]
        return {"status": "shadow", "added": 0, "discovered": len(records), "reviewed": len(outcomes),
                **freshness, "selected_latest_date": max(selected_dates, default=None),
                "selected_today_count": sum(d == day for d in selected_dates),
                "processed_published_latest_date": max(published_dates, default=None),
                "processed_published_today_count": sum(d == day for d in published_dates),
                "paid_claim_released": free_pass,
                **({"live_source_passes_today": db.execute("select attempts from disclosure_live_passes where cairo_day=?",
                                                          (day,)).fetchone()[0]} if live_multi_pass and "live_source_passes_today" not in freshness else {}),
                "verified": sum(x.get("status") == "verified" for x in outcomes), "usage": usage,
                "outcomes": outcomes, "queue_states": dict(db.execute("select state, count(*) from disclosure_shadow_items group by state"))}


def main():
    parser = argparse.ArgumentParser(description="Discover official EGX attachments without calling any model")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--days", type=int, default=7, help="Lookback days, 1-14")
    args = parser.parse_args()
    rows = discover(days=args.days)
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"discovered": len(rows), "with_attachment": sum(bool(r["source_url"]) for r in rows)}))


if __name__ == "__main__":
    main()
