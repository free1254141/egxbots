"""Fetch approved public filings, preserve page evidence, and stage preview records."""
from __future__ import annotations

import asyncio
import io
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import requests
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from scripts.disclosures.grounded_agent import (
    BudgetExhausted, TABLE_VERSION, analyze_document, full_trade_transition_matches, source_hash as document_source_hash,
)

_SOURCE_HOSTS = {"egx.com.eg", "www.egx.com.eg", "beta.egx.com.eg", "apigateway.adx.ae"}
_MAX_PDF = 8 * 1024 * 1024
_MAX_PAGES = 32
# Approved read-only mirror used only when the official EGX attachment route fails.
_MIRROR_HOST = "foudalens.com"
_MIRROR_INDEXES = (
    "https://foudalens.com/en/disclosures/{symbol}.CA",
    "https://foudalens.com/ar/disclosures/{symbol}.CA",
)
_MIRROR_MAX_INDEX_BYTES = 2 * 1024 * 1024


def official_url(url):
    if not isinstance(url, str) or not url or len(url) > 1000:
        return False
    try:
        u = urlsplit(url)
    except ValueError:
        return False
    if u.scheme != "https" or u.netloc.lower() not in _SOURCE_HOSTS or u.fragment:
        return False
    if u.netloc.lower() == "apigateway.adx.ae":
        return (u.path.startswith("/adx/cdn/1.0/content/download/")
                and u.path.rsplit("/", 1)[-1].isascii()
                and u.path.rsplit("/", 1)[-1].isdigit())
    return u.path.lower().endswith(".pdf")


def _source_candidates(manifest):
    """Accept only the identical EGX filename on the paired official host."""
    url = manifest.get("source_url")
    if not official_url(url):
        raise ValueError("unapproved source")
    yield url
    u = urlsplit(url)
    prefix = "/api/news-attachments/"
    mirrors = manifest.get("source_mirrors")
    if (u.netloc.lower() != "beta.egx.com.eg" or not u.path.startswith(prefix)
            or u.query or not isinstance(mirrors, list)):
        return
    filename = u.path[len(prefix):]
    if (not filename or not filename.isascii()
            or any(not (c.isalnum() or c in "_-.") for c in filename)):
        return
    expected = "https://www.egx.com.eg/downloads/Bulletins/" + filename
    if expected in mirrors[:4]:
        yield expected


def _ocr(pdf_bytes, pages, *, language="ara+eng", budget=None):
    if not pages or not shutil.which("pdftoppm") or not shutil.which("tesseract"):
        return {}
    if budget is not None and budget.remaining() <= 0:
        raise BudgetExhausted("disclosure_deadline_exhausted")
    # Tesseract can silently continue with English when Arabic training data is missing.
    try:
        available = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, check=True,
            timeout=min(5, budget.remaining()) if budget is not None else 5,
        ).stdout.decode("utf-8", errors="replace").splitlines()
    except (OSError, subprocess.SubprocessError):
        return {}
    if not set(language.split("+")).issubset(line.strip() for line in available):
        return {}
    output = {}
    with tempfile.TemporaryDirectory(prefix="egx-ocr-") as directory:
        folder = Path(directory)
        pdf = folder / "source.pdf"
        pdf.write_bytes(pdf_bytes)
        for p in pages:
            png = folder / "page"
            try:
                if budget is not None and budget.remaining() <= 0:
                    raise BudgetExhausted("disclosure_deadline_exhausted")
                subprocess.run(["pdftoppm", "-f", str(p), "-l", str(p), "-scale-to", "1900",
                                "-singlefile", "-png", str(pdf), str(png)],
                               cwd=directory, capture_output=True, check=True,
                               timeout=min(12, budget.remaining()) if budget is not None else 12)
                if budget is not None and budget.remaining() <= 0:
                    raise BudgetExhausted("disclosure_deadline_exhausted")
                text = subprocess.run(["tesseract", str(png.with_suffix(".png")), "stdout", "-l", language],
                                      cwd=directory, capture_output=True, check=True,
                                      timeout=min(22, budget.remaining()) if budget is not None else 22).stdout
                output[p] = text.decode("utf-8", errors="replace")
            except (OSError, subprocess.SubprocessError):
                continue
    return output


def document_from_pdf(manifest, data, *, ocr=_ocr, budget=None):
    if not official_url(manifest.get("source_url")):
        raise ValueError("source URL is not an official PDF endpoint")
    if len(data) > _MAX_PDF or not data.startswith(b"%PDF-"):
        raise ValueError("unsupported or oversized PDF")
    published = manifest["published_date"]
    if date.fromisoformat(published).isoformat() != published:
        raise ValueError("invalid publication date")
    symbols = manifest.get("allowed_symbols", [])
    if not isinstance(symbols, list) or not symbols or len(symbols) > 128 or any(
        not isinstance(s, str) or not 1 <= len(s) <= 12 or not s.isascii() or not s.isalnum() for s in symbols
    ):
        raise ValueError("missing or invalid ticker candidates")
    reader = PdfReader(io.BytesIO(data))
    if not 1 <= len(reader.pages) <= _MAX_PAGES:
        raise ValueError("unsupported PDF page count")
    pages = []
    for p, x in enumerate(reader.pages, 1):
        if budget is not None and budget.remaining() <= 0:
            raise BudgetExhausted("disclosure_deadline_exhausted")
        plain = (x.extract_text() or "").strip()
        layout = (x.extract_text(extraction_mode="layout") or "").strip()
        # Literal excerpts can be taken from reading order or the preserved table layout.
        text = plain
        if layout and layout != plain:
            text += "\n\n[PDF layout]\n" + layout
        pages.append({"page": p, "text": text})
    def needs_ocr(page):
        compact = "".join(page["text"].split())
        letters = sum(ch.isalpha() for ch in compact)
        # Some Arabic scanned PDFs have a long but broken text layer
        # (digits/punctuation only). OCR those too, subject to the same budget.
        return len(compact) < 25 or letters < 12 or letters < len(compact) * 0.15

    missing = [p["page"] for p in pages if needs_ocr(p)]
    if len(missing) > 8:
        raise ValueError("too many pages need OCR for this run")
    if not missing:
        ocr_text = {}
    elif budget is not None and ocr is _ocr:
        ocr_text = ocr(data, missing, budget=budget)
    else:
        ocr_text = ocr(data, missing)
    for p in pages:
        if p["page"] in missing:
            p["text"] = ocr_text.get(p["page"], "")
            p["method"] = "ocr"
            if not p["text"].strip():
                raise ValueError("unreadable page or OCR unavailable")
        else:
            p["method"] = "text"
    return {**{k: manifest[k] for k in ("source_url", "title", "published_date", "allowed_symbols")},
            **{k: manifest[k] for k in ("announcement_id", "announcement_url", "isin", "attachments") if k in manifest},
            "source_kind": "official", "pages": pages}


async def _read_pdf_http(url, seconds):
    timeout = httpx.Timeout(seconds, connect=min(5.0, seconds))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        async with client.stream("GET", url) as response:
            if response.status_code in (401, 403, 429):
                raise ValueError("source access blocked")
            if response.status_code != 200:
                raise ValueError("official source did not return a PDF")
            data = bytearray()
            async for part in response.aiter_bytes():
                data.extend(part)
                if len(data) > _MAX_PDF:
                    raise ValueError("oversized PDF")
            return bytes(data)


def read_official_document(manifest, *, session=None, budget=None):
    if budget is not None and getattr(budget, "official_blocked", False):
        raise ValueError("official source access blocked")
    candidates = list(_source_candidates(manifest))
    available = min(26.0, budget.remaining()) if budget is not None else 26.0
    if available <= 0:
        raise BudgetExhausted("disclosure_deadline_exhausted")
    deadline = time.monotonic() + available

    def selection(url, data):
        if not data.startswith(b"%PDF-"):
            raise ValueError("official source did not return a PDF")
        return {**manifest, "source_url": url}, data

    def try_remaining(url, idx):
        remaining = deadline - time.monotonic()
        if budget is not None:
            remaining = min(remaining, budget.remaining())
        if remaining <= 0:
            raise BudgetExhausted("disclosure_deadline_exhausted")
        # Leave time for the paired host if the preferred origin stalls.
        return remaining / (len(candidates) - idx)

    if session is not None:  # injectable test/client compatibility
        selected = None
        for idx, url in enumerate(candidates):
            seconds = try_remaining(url, idx)
            try:
                with session.get(url, timeout=(min(5, seconds), seconds), stream=True, allow_redirects=False) as response:
                    if response.status_code in (401, 403, 429):
                        raise ValueError("source access blocked")
                    if response.status_code != 200:
                        raise ValueError("official source did not return a PDF")
                    data = bytearray()
                    for part in response.iter_content(65536):
                        if time.monotonic() >= deadline or (budget is not None and budget.remaining() <= 0):
                            raise BudgetExhausted("disclosure_deadline_exhausted")
                        data.extend(part)
                        if len(data) > _MAX_PDF:
                            raise ValueError("oversized PDF")
                selected = selection(url, bytes(data))
                break
            except (ValueError, requests.RequestException) as error:
                if str(error) == "source access blocked":
                    if budget is not None:
                        budget.official_blocked = True
                    raise ValueError("official source access blocked") from None
                continue
    else:
        async def bounded():
            for idx, url in enumerate(candidates):
                seconds = try_remaining(url, idx)
                try:
                    data = await asyncio.wait_for(_read_pdf_http(url, seconds), timeout=seconds)
                    return selection(url, data)
                except (TimeoutError, ValueError, httpx.HTTPError) as error:
                    if str(error) == "source access blocked":
                        if budget is not None:
                            budget.official_blocked = True
                        raise ValueError("official source access blocked") from None
                    continue
            return None
        _require_sync_disclosure_worker()
        selected = asyncio.run(bounded())

    if selected is None:
        if budget is not None and budget.remaining() <= 0:
            raise BudgetExhausted("disclosure_deadline_exhausted")
        raise ValueError("official PDF unavailable from declared sources")
    selected_manifest, data = selected
    return document_from_pdf(selected_manifest, data, budget=budget)


def _mirror_eligible(entry):
    if not isinstance(entry, dict):
        return False
    symbols = entry.get("allowed_symbols")
    announcement_id = entry.get("announcement_id")
    published = entry.get("published_date")
    if (not isinstance(symbols, list) or len(symbols) != 1
            or not isinstance(symbols[0], str) or not re.fullmatch(r"[A-Z][A-Z0-9]{1,9}", symbols[0])
            or not isinstance(announcement_id, str) or not re.fullmatch(r"egx:\d{1,12}", announcement_id)
            or not isinstance(published, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", published)):
        return False
    if not official_url(entry.get("source_url")):
        return False
    source = urlsplit(entry["source_url"])
    if source.netloc.lower() not in {"egx.com.eg", "www.egx.com.eg", "beta.egx.com.eg"}:
        return False
    attachments = entry.get("attachments")
    return (not source.query and re.fullmatch(r"\d{1,12}_\d{1,4}\.pdf", source.path.rsplit("/", 1)[-1], re.I) is not None
            and (attachments is None or attachments == [] or attachments == [entry["source_url"]]))


def _mirror_links(html_text, symbol, published_date, announcement_code, attachment_index=None):
    """Resolve a single exact PDF from actual anchors on the approved mirror."""
    if not isinstance(html_text, str):
        return None
    from scripts.disclosures.egx_official_feed import PublicMarkup

    index_page = PublicMarkup()
    index_page.feed(html_text)
    prefix = "/disclosures/" + symbol + ".CA/"
    pattern = re.compile(
        re.escape(prefix) + r"[a-z_]+/" + re.escape(published_date) + r"_"
        + re.escape(announcement_code) + r"_(\d{1,4})\.pdf"
    )
    matches = set()
    for link in index_page.links:
        if len(link) > 1000:
            continue
        try:
            url = urlsplit(link)
        except ValueError:
            continue
        if url.scheme or url.netloc:
            if url.scheme != "https" or url.netloc.lower() != _MIRROR_HOST:
                continue
        if url.query or url.fragment:
            continue
        match = pattern.fullmatch(url.path)
        if match and (attachment_index is None or match.group(1) == str(attachment_index)):
            matches.add(url.path)
    return next(iter(matches)) if len(matches) == 1 else None


def _find_mirror_pdf(entry, *, timeout=10.0):
    if not _mirror_eligible(entry) or timeout <= 0:
        return None
    symbol = entry["allowed_symbols"][0]
    code = entry["announcement_id"].split(":", 1)[1]
    published = entry["published_date"]
    # Bulletin filenames and announcement codes are separate identities.
    index = urlsplit(entry["source_url"]).path.rsplit("_", 1)[1].split(".", 1)[0]
    # Beta announcement IDs and the mirror's legacy news article IDs are not
    # interchangeable. Only resolve a uniquely matched actual archive anchor.
    urls = tuple(url.format(symbol=symbol) for url in _MIRROR_INDEXES)

    async def read_index(client, url, seconds):
        timeout = httpx.Timeout(seconds, connect=min(4.0, seconds))
        async with client.stream("GET", url, timeout=timeout) as response:
            if response.status_code in (401, 403, 429):
                raise ValueError("mirror access blocked")
            if response.status_code != 200 or "html" not in response.headers.get("content-type", "").lower():
                return None
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > _MIRROR_MAX_INDEX_BYTES:
                    return None
            return data.decode("utf-8", errors="replace")

    async def bounded():
        deadline = time.monotonic() + timeout
        async with httpx.AsyncClient(follow_redirects=False) as client:
            for idx, url in enumerate(urls):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                # No one stale or stalled index may consume all discovery time.
                seconds = remaining / (len(urls) - idx)
                try:
                    html_text = await asyncio.wait_for(read_index(client, url, seconds), timeout=seconds)
                    path = _mirror_links(html_text, symbol, published, code, index)
                    if path:
                        return "https://" + _MIRROR_HOST + path
                except (TimeoutError, httpx.HTTPError, OSError):
                    continue
        return None

    _require_sync_disclosure_worker()
    return asyncio.run(bounded())


def _read_mirror_pdf_bytes(url, seconds):
    async def bounded():
        try:
            return await asyncio.wait_for(_read_pdf_http(url, seconds), timeout=seconds)
        except ValueError as error:
            if str(error) == "official source did not return a PDF":
                raise ValueError("mirror source did not return a PDF") from None
            raise

    _require_sync_disclosure_worker()
    result = asyncio.run(bounded())
    if not result.startswith(b"%PDF-"):
        raise ValueError("mirror source did not return a PDF")
    return result


def read_mirror_document(manifest, *, budget=None):
    """Read the same filing from the approved read-only mirror when EGX attachment routes fail."""
    if not _mirror_eligible(manifest):
        raise ValueError("mirror requires a single-symbol, single-attachment EGX announcement")
    if budget is not None and getattr(budget, "mirror_blocked", False):
        raise ValueError("mirror access blocked")
    available = min(26.0, budget.remaining()) if budget is not None else 26.0
    if available <= 0:
        raise BudgetExhausted("disclosure_deadline_exhausted")
    deadline = time.monotonic() + available
    try:
        mirror_url = _find_mirror_pdf(manifest, timeout=min(10.0, available / 2))
    except ValueError as error:
        if str(error) == "mirror access blocked" and budget is not None:
            budget.mirror_blocked = True
        raise
    if not mirror_url:
        raise ValueError("mirror document unavailable")
    remaining = min(deadline - time.monotonic(), budget.remaining() if budget is not None else 99.0)
    if remaining <= 0:
        raise BudgetExhausted("disclosure_deadline_exhausted")
    try:
        data = _read_mirror_pdf_bytes(mirror_url, remaining)
    except ValueError as error:
        if str(error) == "source access blocked":
            if budget is not None:
                budget.mirror_blocked = True
            raise ValueError("mirror access blocked") from None
        raise
    doc = document_from_pdf(manifest, data, budget=budget)
    return {**doc, "mirror_url": mirror_url, "mirror_source": _MIRROR_HOST, "fetched_via": "mirror"}


def read_official_or_mirror(manifest, *, budget=None):
    """Official EGX attachment first; on failure only, the approved mirror of the same announcement."""
    try:
        return read_official_document(manifest, budget=budget)
    except BudgetExhausted:
        raise
    except Exception as official_error:  # noqa: BLE001 - fall through only to the reviewed mirror
        if not _mirror_eligible(manifest):
            raise
        try:
            return read_mirror_document(manifest, budget=budget)
        except BudgetExhausted:
            raise
        except Exception as mirror_error:  # noqa: BLE001
            raise ValueError("official and mirror PDF unavailable") from mirror_error


def _positive_limit(name, default, ceiling):
    value = os.getenv(name, "")
    try:
        return min(ceiling, max(1, int(value))) if value else default
    except ValueError:
        return default


class DisclosureRunBudget:
    """One shared request/token/time budget; no automatic retries on failure."""
    def __init__(self, *, seconds=None, calls=None, tokens=None, clock=time.monotonic):
        self.clock = clock
        self.started = clock()
        self.deadline = self.started + (seconds if seconds is not None else
            _positive_limit("EGX_GROUNDED_DISCLOSURE_RUN_SECONDS", 360, 600))
        self.max_calls = calls if calls is not None else _positive_limit("EGX_GROUNDED_DISCLOSURE_MAX_CALLS", 80, 100)
        self.max_tokens = tokens if tokens is not None else _positive_limit("EGX_GROUNDED_DISCLOSURE_MAX_TOKENS", 360000, 650000)
        self.calls = self.reserved = self.prompt = self.output = self.hit = self.miss = self.unmetered_calls = 0
        self.before_first_call = None  # retained for offline/shadow compatibility
        self.paid_claim_error = None
        self.daily = None
        self.source_claim = None
        self._daily_reservation = None
        self.mirror_blocked = False
        self.last_failure = None

    def remaining(self):
        return self.deadline - self.clock()

    def can_continue(self):
        return self.remaining() > 0 and self.calls < self.max_calls and self.reserved < self.max_tokens

    def reserve(self, payload):
        # Pessimistic client-side reserve: one token per UTF-8 byte + format overhead.
        # Requests without compatible usage carry their reservation for the rest of this run.
        amount = len(json.dumps(payload["messages"], ensure_ascii=False).encode("utf-8"))
        amount += len(json.dumps(payload.get("tools", []), ensure_ascii=False).encode("utf-8"))
        amount += payload["max_tokens"] + 1024
        if not self.can_continue() or self.reserved + amount > self.max_tokens:
            raise BudgetExhausted("disclosure_budget_exhausted")
        if self.calls == 0 and self.before_first_call is not None:
            try:
                self.before_first_call()
            except BudgetExhausted as error:
                self.paid_claim_error = str(error)
                self.deadline = self.clock()
                raise
            if not self.can_continue():
                raise BudgetExhausted("disclosure_deadline_exhausted")
        if self.daily is not None:
            try:
                # Check a known exhausted daily budget before creating a claim.
                # The normal live path needs a read, a proposal and an
                # independent verifier. Don't strand a new source at the cap.
                first = self.source_claim is not None and self.source_claim.owned is None
                minimum_calls = 3 if first else 1
                # For admission only. Keep real debits and reconciliation per call.
                # Extra tool turns, provider failures and timeouts can still defer.
                headroom = 0
                if first:
                    pages = self.source_claim.document["pages"]
                    page_bytes = len(json.dumps(pages, ensure_ascii=False).encode("utf-8"))
                    headroom = amount + 2 * page_bytes + payload["max_tokens"] + 2048
                self.daily.check_available(amount)
                if self.source_claim is not None:
                    self.source_claim.claim()
                self._daily_reservation = self.daily.reserve(amount, minimum_calls=minimum_calls, headroom=headroom)
            except BudgetExhausted as error:
                self.paid_claim_error = str(error)
                raise
        self.calls += 1
        self.reserved += amount
        self.unmetered_calls += 1
        return amount

    def reconcile(self, reserve, usage):
        if not isinstance(usage, dict):
            return
        def integer(key):
            value = usage.get(key)
            return value if type(value) is int and value >= 0 else None
        prompt, output = integer("prompt_tokens"), integer("completion_tokens")
        if prompt is None or output is None:
            return
        hit, miss = integer("prompt_cache_hit_tokens"), integer("prompt_cache_miss_tokens")
        if hit is None or miss is None or hit + miss != prompt:
            hit, miss = 0, prompt  # report a safe worst-case split when the provider omits it
        if self.daily is not None and self._daily_reservation is not None:
            self.daily.reconcile(self._daily_reservation, prompt, output, hit, miss)
            self._daily_reservation = None
        self.unmetered_calls -= 1
        self.reserved += prompt + output - reserve
        self.prompt += prompt
        self.output += output
        self.hit += hit
        self.miss += miss

    def usage(self):
        return {"calls": self.calls, "prompt_tokens": self.prompt,
                "prompt_cache_hit_tokens": self.hit, "prompt_cache_miss_tokens": self.miss,
                "completion_tokens": self.output, "unmetered_calls": self.unmetered_calls,
                "reserved_tokens": self.reserved, "elapsed_seconds": round(self.clock() - self.started, 2)}


async def _post_deepseek(payload, key, remaining):
    # asyncio.wait_for bounds the full HTTP operation, including a trickled response.
    timeout = httpx.Timeout(remaining, connect=min(5.0, remaining))
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        async with client.stream("POST", "https://api.deepseek.com/chat/completions",
                                 headers={"Authorization": "Bearer " + key}, json=payload) as response:
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 524288:
                    raise ValueError("oversized DeepSeek reply")
            return json.loads(data)


def _require_sync_disclosure_worker():
    """Fail before creating a coroutine or reserving a provider request in an active loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise RuntimeError("grounded_disclosure_requires_sync_worker")


def deepseek_complete(messages, tools=None, *, budget=None):
    budget = budget or DisclosureRunBudget()
    key = os.getenv("EGX_DISCLOSURES_DEEPSEEK_KEY") or os.getenv("DEEPSEEK_API_KEY") or os.getenv("DEEPSEEK_OFFICIAL_API_KEY")
    if not key:
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_secret_unavailable")
    payload = {"model": os.getenv("EGX_DISCLOSURES_DEEPSEEK_MODEL", "deepseek-flash"),
               "messages": messages, "stream": False, "max_tokens": 1900, "temperature": 0,
               "thinking": {"type": "disabled"}}
    if tools:
        payload["tools"] = tools
    else:
        payload["response_format"] = {"type": "json_object"}
    _require_sync_disclosure_worker()
    reserve = budget.reserve(payload)
    allowance = min(28.0, budget.remaining())
    if allowance <= 0:
        raise BudgetExhausted("disclosure_deadline_exhausted")

    async def bounded():
        return await asyncio.wait_for(_post_deepseek(payload, key, allowance), timeout=allowance)
    try:
        result = asyncio.run(bounded())
    except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
        # No provider connection opened. Still keep the pessimistic budget
        # reservation; only a later Cairo day may retry this first request.
        budget.last_failure = "provider_connection_not_open"
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_connection_unavailable") from exc
    except (TimeoutError, httpx.TimeoutException) as exc:
        # The account may already have been charged; never automatically retry.
        budget.last_failure = "provider_response_unknown"
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_timeout") from exc
    except httpx.HTTPStatusError as exc:
        budget.last_failure = ("provider_rate_limited" if exc.response.status_code == 429
                               else "provider_http_rejected")
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_provider_unavailable") from exc
    except httpx.HTTPError as exc:
        budget.last_failure = "provider_response_unknown"
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_provider_unavailable") from exc
    except (ValueError, UnicodeError) as exc:
        budget.last_failure = "provider_invalid_response"
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_invalid_response") from exc
    # Use billing data when present, even when an unusable reply was generated.
    if isinstance(result, dict):
        budget.reconcile(reserve, result.get("usage"))
    try:
        choice = result["choices"][0]
        message = choice["message"]
        if choice.get("finish_reason") in {"length", "content_filter"} or not isinstance(message, dict):
            raise ValueError("unusable DeepSeek completion")
        if tools:
            calls = message.get("tool_calls")
            if not isinstance(calls, list) or not 1 <= len(calls) <= 4:
                raise ValueError("invalid tool list")
            names = {tool["function"]["name"] for tool in tools}
            ids = set()
            for tool_call in calls:
                name = tool_call["function"]["name"]
                call_id = tool_call["id"]
                if (not isinstance(call_id, str) or not call_id or call_id in ids
                        or not isinstance(name, str) or name not in names
                        or not isinstance(tool_call["function"]["arguments"], str)
                        or not isinstance(json.loads(tool_call["function"]["arguments"]), dict)):
                    raise ValueError("invalid provider tool call")
                ids.add(call_id)
        elif not isinstance(json.loads(message["content"]), dict):
            raise ValueError("invalid verification response")
    except (KeyError, IndexError, AttributeError, TypeError, ValueError) as exc:
        budget.last_failure = "provider_invalid_response"
        budget.deadline = budget.clock()
        raise BudgetExhausted("deepseek_invalid_response") from exc
    return message


def staged_row(document, analysis):
    """Adapt verified results for the existing cards/report and service-role SQL."""
    if analysis.get("status") != "verified" or document.get("source_kind") != "official":
        return None
    def value(name):
        return analysis["facts"].get(name, {}).get("value")
    symbol = value("symbol")
    return {
        "symbol": symbol, "company_name": value("company_name") or symbol, "disclosure_type": value("event_type"),
        "disclosure_date": document["published_date"], "title": document["title"],
        "ai_summary": analysis["summary_ar"], "sentiment": "neutral",
        "action_type": value("direction") or "general",
        "shares_count": value("quantity") if value("unit") == "shares" and value("transaction_status") == "executed" else None,
        "party_name": value("party"), "party_role": value("party_role"),
        "stake_before": value("stake_before"), "stake_after": value("stake_after"),
        "source_url": document["source_url"],
        "metadata": {**({"execution_price": value("execution_price")} if value("currency") == "EGP"
                      and value("transaction_status") == "executed" and value("execution_price") else {}),
                     "grounded_disclosure": {
            "version": TABLE_VERSION, "status": "verified", "source_kind": "official",
            "source_hash": analysis["source_hash"], "source_url": document["source_url"],
            **{k: document[k] for k in ("announcement_id", "announcement_url", "isin", "attachments") if k in document},
            **{k: document[k] for k in ("mirror_url", "mirror_source", "fetched_via") if k in document},
            "facts": analysis["facts"],
            "evidence": {"quantity": {"page": analysis["facts"]["quantity"]["page"]}} if "quantity" in analysis["facts"] else {},
            "transaction_status": value("transaction_status"), "transaction_date": value("transaction_date"),
            "quantity": value("quantity"), "unit": value("unit"),
            "previous_id": analysis.get("previous_id"), "revision": analysis.get("revision"),
            **({"event_link": analysis["event_link"]} if analysis.get("event_link") else {}),
        }},
    }


def _verified_publish_retry(entry, document, stored):
    """Reuse only a locally verified, failed write for an unchanged readable source."""
    if not isinstance(stored, dict) or stored.get("reason") != "publish_failed":
        return None
    record = stored.get("record")
    metadata = record.get("metadata") if isinstance(record, dict) else None
    grounding = metadata.get("grounded_disclosure") if isinstance(metadata, dict) else None
    if not isinstance(grounding, dict):
        return None
    actual_url = document.get("source_url")
    if (not document.get("pages") or actual_url not in _source_candidates(entry)
            or stored.get("source_url") != actual_url or record.get("source_url") != actual_url
            or record.get("title") != document.get("title") or record.get("title") != entry.get("title")
            or record.get("disclosure_date") != entry.get("published_date")
            or record.get("symbol") not in document.get("allowed_symbols", [])
            or not entry.get("announcement_id") or grounding.get("announcement_id") != entry["announcement_id"]
            or grounding.get("attachments") != entry.get("attachments")
            or grounding.get("isin") != entry.get("isin")
            or grounding.get("version") != TABLE_VERSION or grounding.get("status") != "verified"
            or grounding.get("source_kind") != "official" or grounding.get("source_url") != actual_url
            or document.get("source_kind") != "official"
            or any(grounding.get(k) != document.get(k) for k in ("mirror_url", "mirror_source", "fetched_via"))):
        return None
    digest = document_source_hash(document)
    if grounding.get("source_hash") != digest or stored.get("source_hash") != digest:
        return None
    return {**{k: v for k, v in stored.items() if k not in {"reason", "publish_status", "_ledger_state"}},
            "status": "verified", "pages": document["pages"]}


def preview_manifest(entries, complete=deepseek_complete, *, read=read_official_document, related_reader=None,
                     budget=None, publish_verified=None, verified_retries=None, published_sources=None,
                     source_claim_factory=None):
    if not isinstance(entries, list) or len(entries) > 25:
        raise ValueError("preview requires a list of at most 25 official documents")
    budget = budget or DisclosureRunBudget()
    call = (lambda messages, tools=None: deepseek_complete(messages, tools, budget=budget)) if complete is deepseek_complete else complete
    max_documents = _positive_limit("EGX_GROUNDED_DISCLOSURE_MAX_DOCUMENTS", 20, 25)
    result = []
    seen = set()
    analyzed_count = 0
    for entry in entries:
        url = entry.get("source_url") if isinstance(entry, dict) else None
        if not official_url(url):
            result.append({"status": "needs_review", "reason": "not_an_official_pdf"})
            continue
        identity = entry.get("announcement_id") or url
        if identity in seen:
            result.append({"source_url": url, "status": "duplicate_in_run"})
            continue
        seen.add(identity)
        if analyzed_count >= max_documents or (budget.remaining() <= 0 if source_claim_factory else not budget.can_continue()):
            result.append({"source_url": url, "status": "needs_review", "reason": "budget_not_started"})
            continue
        analyzed_count += 1
        prepared = False
        try:
            doc = read(entry, budget=budget) if read is read_official_document else read(entry)
            if published_sources is not None:
                prior = _verified_published_source(entry, doc, published_sources.get(identity))
                if prior is not None:
                    result.append(prior)
                    continue
            if publish_verified is not None and verified_retries:
                reused = _verified_publish_retry(entry, doc, verified_retries.get(identity))
                if reused is not None:
                    result.append(publish_verified(entry, reused))
                    continue
            claim = None
            if source_claim_factory is not None:
                try:
                    claim = source_claim_factory(entry, doc)
                    prior = claim.prior()
                except BudgetExhausted as error:
                    budget.paid_claim_error = str(error)
                    result.append({"source_url": doc.get("source_url", url), "status": "needs_review",
                                   "reason": "budget_not_started", "diagnostic_code": str(error)})
                    continue
                if prior is not None:
                    if prior.get("status") == "verified" and prior.get("record") and publish_verified is not None:
                        prior = publish_verified(entry, prior)
                    result.append(prior)
                    continue
            related = entry.get("related")
            if related is None and related_reader is not None:
                try:
                    related = related_reader(doc)
                except Exception:
                    # Context can be a DB/network lookup. Defer this document
                    # without paying or treating a failed read as no prior history.
                    result.append({"source_url": doc.get("source_url", url),
                                   "status": "needs_review", "reason": "related_context_unavailable"})
                    continue
            prepared = True
            before = budget.calls
            budget.last_failure = None
            budget.source_claim = claim
            try:
                proposed = analyze_document(doc, call, related=related or ())
            finally:
                budget.source_claim = None
            paid = budget.calls > before
            outcome = {"source_url": doc.get("source_url", url), **proposed, "pages": doc["pages"],
                       "record": staged_row(doc, proposed),
                       **{k: doc[k] for k in ("mirror_url", "mirror_source", "fetched_via") if k in doc}}
            if proposed.get("reason") == "budget_deferred" and not paid and source_claim_factory:
                outcome["reason"] = "budget_not_started"
                if budget.paid_claim_error:
                    outcome["diagnostic_code"] = budget.paid_claim_error
            if paid and proposed.get("reason") == "budget_deferred" and source_claim_factory:
                if budget.calls - before == 1 and budget.last_failure in {"provider_rate_limited", "provider_connection_not_open"}:
                    outcome["reason"] = "source_retry_waiting_day"
                    outcome["diagnostic_code"] = budget.last_failure
                else:
                    outcome["diagnostic_code"] = budget.last_failure or "partial_paid_review_required"
            if claim is not None and not claim.finish(outcome, paid):
                # Preserve verified work locally if remote receipt confirmation
                # failed. The durable reserved claim prevents another paid call.
                if outcome.get("record"):
                    outcome = {**outcome, "status": "needs_review", "reason": "publish_failed",
                               "_ledger_state": "publish_retry", "diagnostic_code": "source_checkpoint_unconfirmed"}
                else:
                    outcome["diagnostic_code"] = "source_checkpoint_unconfirmed"
            elif publish_verified is not None and outcome.get("record"):
                outcome = publish_verified(entry, outcome)
            result.append(outcome)
        except BudgetExhausted:
            result.append({"source_url": url, "status": "needs_review",
                           "reason": "budget_deferred" if prepared else "budget_not_started"})
        except (OSError, ValueError, KeyError, PyPdfError, requests.RequestException, httpx.HTTPError) as exc:
            outcome = {"source_url": url, "status": "needs_review",
                       "reason": "preview_failed_after_model" if prepared else "source_read_failed"}
            if not prepared:
                # Only expose fixed diagnostic labels, never provider messages or document content.
                cause = exc.__cause__ or exc
                message = str(cause)
                if message == "unreadable page or OCR unavailable":
                    outcome["source_failure"] = "ocr_or_unreadable"
                elif message == "mirror document unavailable":
                    outcome["source_failure"] = "mirror_not_indexed"
                elif message == "mirror access blocked":
                    outcome["source_failure"] = "mirror_access_blocked"
                elif message == "official PDF unavailable from declared sources":
                    outcome["source_failure"] = "official_pdf_unavailable"
                elif message == "mirror source did not return a PDF":
                    outcome["source_failure"] = "mirror_pdf_unavailable"
                elif message in {"too many pages need OCR for this run", "unsupported PDF page count", "oversized PDF"}:
                    outcome["source_failure"] = "document_limit"
                elif isinstance(cause, (httpx.HTTPError, requests.RequestException)):
                    outcome["source_failure"] = "transport_error"
                else:
                    outcome["source_failure"] = "document_read_error"
            result.append(outcome)
    return result


_RELATED_BASE_FIELDS = "id,symbol,disclosure_type,disclosure_date,title,source_url"
_RELATED_GROUNDING = "metadata->grounded_disclosure"
_RELATED_JSON_COLUMNS = {
    "grounding_status": "->>status", "grounding_source": "->>source_kind", "grounding_url": "->>source_url",
    "announcement_id": "->>announcement_id", "party": "->facts->party->>value",
    "party_role": "->facts->party_role->>value", "direction": "->facts->direction->>value",
    "transaction_status": "->>transaction_status", "transaction_date": "->>transaction_date",
    "unit": "->>unit", "quantity": "->quantity", "previous_id": "->>previous_id",
    "relation_kind": "->event_link->>kind",
}
_RELATED_SELECT = _RELATED_BASE_FIELDS + "," + ",".join(
    f"{alias}:{_RELATED_GROUNDING}{suffix}" for alias, suffix in _RELATED_JSON_COLUMNS.items()
)


def _compact_related_row(row):
    """Only prior source-backed fields enter context; never pass raw text or metadata."""
    if not isinstance(row, dict) or not row.get("id"):
        return None
    official = official_url(row.get("grounding_url"))
    verified = row.get("grounding_status") == "verified" and row.get("grounding_source") == "official" and official
    out = {key: row[key] for key in ("id", "symbol", "disclosure_type", "disclosure_date") if key in row}
    out["title"] = str(row.get("title") or "")[:250]
    out["verified"] = bool(verified)
    if verified:
        out["source_url"] = row["grounding_url"]
        for key in _RELATED_JSON_COLUMNS:
            if key.startswith("grounding_"):
                continue
            value = row.get(key)
            if isinstance(value, str) and 0 < len(value) <= 250:
                out[key] = value
            elif key == "quantity" and type(value) in (int, float):
                out[key] = value
    elif official_url(row.get("source_url")):
        out["source_url"] = row["source_url"]
    return out


def read_related_disclosures(client, document):
    symbols = document.get("allowed_symbols") or []
    if not symbols:
        return []
    rows = (client.table("egx_disclosures")
            .select(_RELATED_SELECT)
            .in_("symbol", symbols[:25])
            .lte("disclosure_date", document["published_date"])
            .order("disclosure_date", desc=True).order("id").limit(24).execute()).data or []
    return [context for row in rows if (context := _compact_related_row(row)) is not None
            and context.get("symbol") in symbols
            and (not document.get("announcement_id") or context.get("announcement_id") != document["announcement_id"])
            and context.get("source_url") != document.get("source_url")]


def run_shadow(client=None):
    """Explicitly enabled by the scheduler; no database publishing or messaging."""
    path = os.getenv("EGX_GROUNDED_DISCLOSURE_MANIFEST")
    destination = os.getenv("EGX_GROUNDED_DISCLOSURE_PREVIEW")
    related_reader = (lambda doc: read_related_disclosures(client, doc)) if client is not None else None
    budget = DisclosureRunBudget()

    def process(entries):
        return preview_manifest(entries, budget=budget, related_reader=related_reader), budget.usage()

    if path:
        data = Path(path).read_bytes()
        if len(data) > 250000:
            raise ValueError("manifest too large")
        outcomes, usage = process(json.loads(data.decode("utf-8-sig")))
        state = {"status": "shadow", "added": 0, "reviewed": len(outcomes), "usage": usage,
                 "verified": sum(r["status"] == "verified" for r in outcomes)}
    else:
        ledger = os.getenv("EGX_GROUNDED_DISCLOSURE_STATE_DB")
        if not ledger:
            return {"status": "shadow_state_path_missing", "added": 0}
        from scripts.disclosures.egx_official_feed import run_discovery_shadow
        state = run_discovery_shadow(ledger, process)
        outcomes = state.pop("outcomes", [])
    if destination and outcomes:
        Path(destination).write_text(json.dumps(outcomes, ensure_ascii=False, indent=2), encoding="utf-8")
    state["deferred"] = sum(r.get("reason") in {"budget_deferred", "budget_not_started"} for r in outcomes)
    return state


_GROUNDED_SOURCE_NS = uuid.uuid5(uuid.NAMESPACE_URL, "https://egxbots.com/egx-grounded-disclosure")


def grounded_identifiers(announcement_id, source_hash):
    """Deterministic row and operation UUIDs so a retried publish stays idempotent."""
    return (
        str(uuid.uuid5(_GROUNDED_SOURCE_NS, "row:" + str(announcement_id))),
        str(uuid.uuid5(_GROUNDED_SOURCE_NS, "apply:" + str(announcement_id) + ":" + str(source_hash))),
    )


def _matches_verified_source(row, row_id, source_hash, source_url):
    if not isinstance(row, dict) or row.get("id") != row_id or row.get("source_url") != source_url:
        return False
    metadata = row.get("metadata")
    grounding = metadata.get("grounded_disclosure") if isinstance(metadata, dict) else None
    return (
        official_url(source_url)
        and isinstance(grounding, dict)
        and grounding.get("status") == "verified"
        and grounding.get("source_hash") == source_hash
        and grounding.get("source_url") == source_url
    )


def _verified_published_source(entry, document, row):
    """After a ledger reset, skip an existing exact verified source without a model call."""
    if not isinstance(row, dict):
        return None
    md = row.get("metadata")
    grounding = md.get("grounded_disclosure") if isinstance(md, dict) else None
    if not isinstance(grounding, dict):
        return None
    url = document.get("source_url")
    identity = entry.get("announcement_id")
    if (not identity or not document.get("pages") or document.get("source_kind") != "official"
            or url not in _source_candidates(entry)
            or grounding.get("source_kind") != "official"
            or grounding.get("version") != TABLE_VERSION
            or grounding.get("announcement_id") != identity
            or grounding.get("attachments") != entry.get("attachments")
            or grounding.get("isin") != entry.get("isin")
            or row.get("disclosure_date") != entry.get("published_date")
            or row.get("title") != entry.get("title")
            or row.get("symbol") not in document.get("allowed_symbols", [])
            or any(grounding.get(k) != document.get(k) for k in ("mirror_url", "mirror_source", "fetched_via"))):
        return None
    row_id = grounded_identifiers(identity, "")[0]
    if not _matches_verified_source(row, row_id, document_source_hash(document), url):
        return None
    return {"status": "verified", "reason": "already_published", "publish_status": "already_published",
            "_ledger_state": "published", "row_id": row_id, "source_url": url}


def _publish_verified(client, entry, outcome):
    """Publish one verified proposal through the service-role-only revision RPC."""
    if outcome.get("status") != "verified" or not isinstance(outcome.get("record"), dict):
        return outcome
    record = outcome["record"]
    source_hash = outcome.get("source_hash")
    source_url = outcome.get("source_url") or record.get("source_url")
    announcement_id = entry.get("announcement_id") or source_url
    if (not isinstance(source_hash, str) or len(source_hash) != 64
            or not official_url(source_url)
            or record.get("source_url") != source_url
            or record.get("disclosure_date") != entry.get("published_date")
            or not isinstance(outcome.get("pages"), list) or not outcome["pages"]):
        raise ValueError("verified proposal cannot be published safely")
    row_id, operation_id = grounded_identifiers(announcement_id, source_hash)
    existing = client.table("egx_disclosures").select("id,metadata,source_url").eq("id", row_id).limit(1).execute()
    rows = getattr(existing, "data", None) or []
    if rows:
        if len(rows) == 1 and _matches_verified_source(rows[0], row_id, source_hash, source_url):
            return {**outcome, "publish_status": "already_published", "row_id": row_id, "_ledger_state": "published"}
        return {**outcome, "publish_status": "exists_skipped", "row_id": row_id, "_ledger_state": "needs_review"}
    if outcome.get("op") == "transition":
        grounding = (record.get("metadata") or {}).get("grounded_disclosure") or {}
        link = grounding.get("event_link") or {}
        previous_id = link.get("previous_id")
        if (link.get("kind") != "transition" or not previous_id or previous_id == row_id
                or previous_id != outcome.get("previous_id") or not official_url(link.get("previous_source_url"))):
            raise ValueError("verified trade stage lacks its predecessor")
        predecessor_result = client.table("egx_disclosures").select(_RELATED_SELECT).eq("id", previous_id).limit(1).execute()
        predecessor = next((item for item in getattr(predecessor_result, "data", []) or []
                            if item.get("id") == previous_id), None)
        prior_context = _compact_related_row(predecessor)
        current = {key: fact.get("value") for key, fact in (grounding.get("facts") or {}).items()
                   if isinstance(fact, dict)}
        if (not prior_context or not full_trade_transition_matches(prior_context, current, {
                    "source_url": source_url, "announcement_id": announcement_id, "published_date": record["disclosure_date"],
                })
                or prior_context.get("source_url") != link["previous_source_url"]
                or prior_context.get("transaction_status") != link.get("previous_status")):
            raise ValueError("prior verified trade stage changed before publish")
        successor_result = (client.table("egx_disclosures").select("id")
                            .eq("symbol", record["symbol"])
                            .eq(_RELATED_GROUNDING + "->>status", "verified")
                            .eq(_RELATED_GROUNDING + "->event_link->>kind", "transition")
                            .eq(_RELATED_GROUNDING + "->>previous_id", previous_id).limit(1).execute())
        if getattr(successor_result, "data", None):
            return {**outcome, "status": "needs_review", "reason": "trade_transition_already_recorded",
                    "_ledger_state": "needs_review"}
    changes = {key: record[key] for key in (
        "symbol", "company_name", "disclosure_type", "disclosure_date", "title", "ai_summary",
        "sentiment", "action_type", "shares_count", "stake_before", "stake_after",
        "party_name", "party_role", "source_url", "metadata",
    ) if key in record}
    source = {
        "source_kind": "official",
        "source_url": source_url,
        "source_hash": source_hash,
        "published_date": record["disclosure_date"],
        "pages": outcome["pages"],
        **{k: outcome[k] for k in ("mirror_url", "mirror_source", "fetched_via") if k in outcome},
    }
    try:
        response = client.rpc("apply_egx_disclosure_revision", {
            "p_operation_id": operation_id,
            "p_disclosure_id": row_id,
            "p_expected": None,
            "p_changes": changes,
            "p_source": source,
        }).execute()
    except Exception as exc:  # noqa: BLE001 - distinguish only a missing RPC from real rejections
        text = str(exc)
        if "apply_egx_disclosure_revision" in text and (
                "Could not find the function" in text or "PGRST202" in text):
            return _publish_direct_insert(client, row_id, changes, outcome)
        raise
    revision = getattr(response, "data", None)
    if isinstance(revision, list) and len(revision) == 1:
        revision = revision[0]
    # The revision SQL returns one positive bigint (including idempotent replay).
    # An absent/malformed response does not establish a durable successful write.
    if type(revision) is not int or revision <= 0:
        raise ValueError("revision RPC did not return a valid revision ID")
    return {**outcome, "publish_status": "published", "row_id": row_id,
            "revision_id": revision, "publish_channel": "revision_rpc",
            "_ledger_state": "published"}


def _publish_direct_insert(client, row_id, changes, outcome):
    """Fallback when the optional revision SQL migration is not installed yet.

    The row still carries official provenance and verified facts; insert is keyed by the
    deterministic UUID so a retry cannot create a duplicate record.
    """
    row = {"id": row_id, **changes}
    try:
        response = client.table("egx_disclosures").insert(row).execute()
    except Exception as exc:  # noqa: BLE001 - unique violation means another writer won the race
        text = str(exc)
        if "23505" in text or "duplicate key" in text.lower():
            # A concurrent writer may have published a different version.
            winner = (client.table("egx_disclosures").select("id,metadata,source_url")
                      .eq("id", row_id).limit(1).execute())
            rows = getattr(winner, "data", None)
            if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("id") != row_id:
                raise RuntimeError("Cannot verify concurrent disclosure insert") from exc
            grounding = changes.get("metadata", {}).get("grounded_disclosure", {})
            if _matches_verified_source(rows[0], row_id, grounding.get("source_hash"), changes.get("source_url")):
                return {**outcome, "publish_status": "already_published", "row_id": row_id,
                        "publish_channel": "direct_insert", "_ledger_state": "published"}
            return {**outcome, "publish_status": "exists_skipped", "row_id": row_id,
                    "_ledger_state": "needs_review"}
        raise
    rows = getattr(response, "data", None)
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("direct insert did not return exactly one row")
    return {**outcome, "publish_status": "published", "row_id": row_id,
            "revision_id": None, "publish_channel": "direct_insert", "_ledger_state": "published"}


def _live_state_path():
    configured = os.getenv("EGX_GROUNDED_DISCLOSURE_STATE_DB")
    if configured:
        return configured
    name = "egx_grounded_disclosures.sqlite"
    candidates = [Path("/data") / name]
    try:
        candidates.append(Path.cwd() / name)
    except OSError:
        pass
    try:
        candidates.append(Path.home() / ("." + name))
    except RuntimeError:
        pass
    candidates.append(Path(tempfile.gettempdir()) / name)
    for path in candidates:
        try:
            if path.parent.is_dir() and os.access(path.parent, os.W_OK):
                return str(path)
        except OSError:
            continue
    return str(Path(tempfile.gettempdir()) / name)


class DisclosureDailyBudget:
    """CAS-reserved cumulative Cairo-day quota, including every ambiguous call.

    An old insert-only claim is intentionally not migrated into a guessed
    balance on that day: its true prior consumption is unknown. Tomorrow's
    new day starts with the configured cap. Lower limits apply immediately;
    a restart/config raise cannot enlarge the recorded cap.
    """
    def __init__(self, client, day, budget, checked_at, cairo):
        self.client, self.day, self.budget = client, day, budget
        self.checked_at, self.cairo = checked_at, cairo
        self.key = "egx_disclosures_paid_day_" + day
        self.blocked = None
        self.snapshot = None

    def _read(self):
        from api.daily_recovery_state import read_checkpoint
        try:
            row = read_checkpoint(self.client, self.key)
        except Exception:
            raise BudgetExhausted("paid_day_claim_unavailable") from None
        if row is None:
            return None, {"cairo_day": self.day, "state": "budget_v2", "calls": 0,
                          "reserved_tokens": 0, "unmetered_calls": 0, "prompt_tokens": 0,
                          "completion_tokens": 0, "prompt_cache_hit_tokens": 0,
                          "prompt_cache_miss_tokens": 0, "outstanding": {},
                          "max_calls": self.budget.max_calls, "max_tokens": self.budget.max_tokens}
        data = row.get("payload") or {}
        if data.get("state") == "claimed" and data.get("cairo_day") == self.day:
            raise BudgetExhausted("paid_day_already_claimed")  # legacy, no known balance
        fields = ("calls", "reserved_tokens", "unmetered_calls", "prompt_tokens", "completion_tokens",
                  "prompt_cache_hit_tokens", "prompt_cache_miss_tokens", "max_calls", "max_tokens")
        outstanding = data.get("outstanding")
        if (data.get("state") != "budget_v2" or data.get("cairo_day") != self.day
                or any(type(data.get(k)) is not int or data[k] < 0 for k in fields)
                or not 1 <= data["max_calls"] <= 100 or not 1 <= data["max_tokens"] <= 650000
                or not isinstance(outstanding, dict) or len(outstanding) > 100
                or any(type(k) is not str or type(v) is not int or v <= 0 for k, v in outstanding.items())
                or data["unmetered_calls"] != len(outstanding) or data["calls"] < len(outstanding)
                or data["prompt_tokens"] != data["prompt_cache_hit_tokens"] + data["prompt_cache_miss_tokens"]
                or data["reserved_tokens"] != data["prompt_tokens"] + data["completion_tokens"] + sum(outstanding.values())):
            raise BudgetExhausted("paid_day_ledger_invalid")
        clean = {k: v for k, v in data.items() if k != "_version"}
        self.snapshot = clean
        return row, clean

    def _fits(self, data, amount, minimum_calls, headroom):
        # Use monotonic elapsed time to prevent a run started just before
        # Cairo midnight from attributing new requests to the previous day.
        estimate = self.checked_at + timedelta(seconds=max(0, self.budget.clock() - self.budget.started))
        if estimate.astimezone(self.cairo).date().isoformat() != self.day:
            raise BudgetExhausted("paid_day_rolled_over")
        if (data["calls"] + minimum_calls > min(data["max_calls"], self.budget.max_calls)
                or data["reserved_tokens"] + amount + headroom > min(data["max_tokens"], self.budget.max_tokens)):
            raise BudgetExhausted("paid_day_budget_exhausted")

    def check_available(self, amount):
        # A cached snapshot is only a cheap negative preflight; the actual
        # authority is a fresh compare-and-set reservation for every request.
        if self.blocked:
            raise BudgetExhausted(self.blocked)
        if self.snapshot is not None and self.snapshot["calls"] >= min(self.snapshot["max_calls"], self.budget.max_calls):
            raise BudgetExhausted("paid_day_budget_exhausted")
        # A concurrent worker may have reconciled a pessimistic debit. Do not
        # reject a smaller remaining request from an obsolete cached balance.

    def reserve(self, amount, *, minimum_calls=1, headroom=0):
        from api.daily_recovery_state import replace_checkpoint
        token = uuid.uuid4().hex
        for _ in range(4):
            try:
                row, data = self._read()
                self._fits(data, amount, minimum_calls, headroom)
                data = {**data, "max_calls": min(data["max_calls"], self.budget.max_calls),
                        "max_tokens": min(data["max_tokens"], self.budget.max_tokens),
                        "calls": data["calls"] + 1, "reserved_tokens": data["reserved_tokens"] + amount,
                        "unmetered_calls": data["unmetered_calls"] + 1,
                        "outstanding": {**data["outstanding"], token: amount}}
                saved = replace_checkpoint(self.client, self.key, data, expected=row)
            except BudgetExhausted as error:
                self.blocked = str(error) if str(error) != "paid_day_budget_exhausted" else None
                raise
            except Exception:
                self.blocked = "paid_day_claim_unavailable"
                raise BudgetExhausted(self.blocked) from None
            if saved is not None:
                self.snapshot = data
                return token
            # A lost response might already have reserved THIS token. Do not
            # send on an unconfirmed, possibly charged reservation.
            try:
                _, seen = self._read()
            except BudgetExhausted:
                break
            if token in seen["outstanding"]:
                break
        self.blocked = "paid_day_claim_not_confirmed"
        raise BudgetExhausted(self.blocked)

    def reconcile(self, token, prompt, output, hit, miss):
        from api.daily_recovery_state import replace_checkpoint
        for _ in range(4):
            try:
                row, data = self._read()
                if row is None or token not in data["outstanding"]:
                    return  # already reconciled or unknown; never decrement twice
                pending = dict(data["outstanding"])
                reserved = pending.pop(token)
                new = {**data, "outstanding": pending,
                       "reserved_tokens": data["reserved_tokens"] + prompt + output - reserved,
                       "unmetered_calls": data["unmetered_calls"] - 1,
                       "prompt_tokens": data["prompt_tokens"] + prompt,
                       "completion_tokens": data["completion_tokens"] + output,
                       "prompt_cache_hit_tokens": data["prompt_cache_hit_tokens"] + hit,
                       "prompt_cache_miss_tokens": data["prompt_cache_miss_tokens"] + miss}
                if replace_checkpoint(self.client, self.key, new, expected=row) is not None:
                    self.snapshot = new
                    return
            except Exception:
                return  # leave exact pessimistic reservation in place

    def usage(self):
        if self.snapshot is None:
            return None
        return {k: self.snapshot[k] for k in ("calls", "reserved_tokens", "unmetered_calls",
                "prompt_tokens", "completion_tokens", "prompt_cache_hit_tokens",
                "prompt_cache_miss_tokens", "max_calls", "max_tokens")}


class DisclosureSourceClaim:
    """One verified source revision can be paid only once across workers/days.

    A result is persisted BEFORE publication; a failed write can reuse the
    verified proposal after re-reading the identical attachment. An ambiguous
    or partially paid analysis is explicitly held for review, never replayed
    as a new paid analysis. A confirmed pre-call deferral is reclaimable.
    """
    def __init__(self, client, entry, document, checked_at):
        self.client, self.entry, self.document = client, entry, document
        self.digest = document_source_hash(document)
        identity = json.dumps([entry.get("announcement_id") or entry.get("source_url"), self.digest], ensure_ascii=False)
        self.key = "egx_disclosure_source_v2_" + hashlib.sha256(identity.encode()).hexdigest()
        self.checked_at = checked_at
        from scripts.disclosures.egx_official_feed import CAIRO
        self.day = checked_at.astimezone(CAIRO).date().isoformat()
        self.owned = None

    def _read(self):
        from api.daily_recovery_state import read_checkpoint
        try:
            row = read_checkpoint(self.client, self.key)
        except Exception:
            raise BudgetExhausted("source_claim_unavailable") from None
        return row

    def _valid(self, data):
        return (isinstance(data, dict) and data.get("source_hash") == self.digest
                and data.get("announcement_id") == self.entry.get("announcement_id")
                and data.get("table_version") == TABLE_VERSION
                and data.get("state") in {"reserved", "not_sent", "verified", "needs_review", "retry_after_day"})

    def prior(self):
        row = self._read()
        if row is None:
            return None
        payload = row.get("payload")
        if not self._valid(payload):
            return {"status": "needs_review", "reason": "source_claim_invalid", "source_url": self.document.get("source_url")}
        state = payload["state"]
        if state == "not_sent":
            return None
        if state == "retry_after_day":
            if (type(payload.get("provider_attempts")) is int and 0 < payload["provider_attempts"] < 2
                    and isinstance(payload.get("retry_day"), str) and payload["retry_day"] < self.day):
                return None
            return {"status": "needs_review", "reason": "source_retry_waiting_day",
                    "source_url": self.document.get("source_url"), "source_hash": self.digest}
        if state == "verified":
            saved = payload.get("outcome")
            reused = _verified_publish_retry(self.entry, self.document, saved)
            return reused if reused else {"status": "needs_review", "reason": "source_verified_evidence_changed",
                                         "source_url": self.document.get("source_url")}
        if state == "needs_review":
            return {"status": "needs_review", "reason": str(payload.get("reason") or "source_review_required")[:100],
                    "source_url": self.document.get("source_url"), "source_hash": self.digest,
                    **({"diagnostic_code": payload["diagnostic_code"]} if payload.get("diagnostic_code") else {})}
        try:
            stamp = datetime.fromisoformat(payload["claimed_at"])
            pending = stamp.tzinfo is not None and self.checked_at - stamp < timedelta(minutes=15)
        except (KeyError, ValueError, TypeError):
            pending = False
        return {"status": "needs_review", "reason": "source_claim_pending" if pending else "source_claim_uncertain",
                "source_url": self.document.get("source_url"), "source_hash": self.digest}

    def claim(self):
        if self.owned is not None:
            return
        from api.daily_recovery_state import replace_checkpoint
        row = self._read()
        prior_attempts = 0
        if row is not None:
            data = row.get("payload")
            if not self._valid(data):
                raise BudgetExhausted("source_claim_pending")
            prior_attempts = data.get("provider_attempts", 0)
            if (type(prior_attempts) is not int or not 0 <= prior_attempts < 2
                    or not (data["state"] == "not_sent" or (
                        data["state"] == "retry_after_day" and isinstance(data.get("retry_day"), str)
                        and data["retry_day"] < self.day))):
                raise BudgetExhausted("source_claim_pending")
        payload = {"announcement_id": self.entry.get("announcement_id"), "source_hash": self.digest,
                   "table_version": TABLE_VERSION, "state": "reserved", "claimed_at": self.checked_at.isoformat(),
                   "provider_attempts": prior_attempts}
        try:
            self.owned = replace_checkpoint(self.client, self.key, payload, expected=row)
        except Exception:
            self.owned = None
        if self.owned is None:
            raise BudgetExhausted("source_claim_not_confirmed")

    def finish(self, outcome, paid):
        if self.owned is None:
            return True
        from api.daily_recovery_state import replace_checkpoint
        data = {k: v for k, v in self.owned["payload"].items() if k != "_version"}
        if not paid:
            data["state"] = "not_sent"
        elif outcome.get("status") == "verified" and outcome.get("record"):
            # Public official evidence only, no raw model payload or PDF pages.
            saved = {k: v for k, v in outcome.items() if k not in {"pages", "_ledger_state"}}
            saved["reason"] = "publish_failed"  # existing strict reuse validator
            if len(json.dumps(saved, ensure_ascii=False).encode("utf-8")) > 80000:
                return False
            data.update(state="verified", outcome=saved)
        elif outcome.get("reason") == "source_retry_waiting_day" and data.get("provider_attempts", 0) < 1:
            data.update(state="retry_after_day", retry_day=self.day, provider_attempts=1,
                        reason=outcome.get("diagnostic_code"))
        else:
            # A second definitive rejection becomes explicit review, just like
            # unknown delivery or other partially paid failures.
            if outcome.get("reason") == "source_retry_waiting_day":
                outcome["reason"] = "source_provider_retry_exhausted"
            data.update(state="needs_review", reason=outcome.get("reason", "source_review_required"),
                        diagnostic_code=outcome.get("diagnostic_code"))
        try:
            return replace_checkpoint(self.client, self.key, data, expected=self.owned) is not None
        except Exception:
            return False


def _claim_live_source_phase(client, day, checked_at):
    """Bound source passes across lost SQLite files and independent workers."""
    from api.daily_recovery_state import read_checkpoint, replace_checkpoint
    key = "egx_disclosures_source_pass_v2_" + day
    for _ in range(4):
        try:
            row = read_checkpoint(client, key)
            data = row.get("payload", {}) if row else {}
            if row:
                if (data.get("cairo_day") != day or data.get("state") != "source_v2"
                        or type(data.get("attempts")) is not int or not 1 <= data["attempts"] <= 3):
                    return "source_pass_state_invalid"
                stamp = datetime.fromisoformat(data["last_pass_at"])
                if stamp.tzinfo is None or stamp > checked_at:
                    return "source_pass_state_invalid"
                if data["attempts"] >= 3:
                    return "bounded_source_attempts_exhausted"
                if checked_at - stamp < timedelta(minutes=30):
                    return "source_pass_cooldown"
            payload = {"cairo_day": day, "state": "source_v2", "attempts": data.get("attempts", 0) + 1,
                       "last_pass_at": checked_at.isoformat()}
            if replace_checkpoint(client, key, payload, expected=row) is not None:
                return payload["attempts"]
            # Lost CAS acknowledgment grants no new pass. If another worker
            # just acquired it the next read returns the normal cooldown.
        except Exception:
            return "source_pass_claim_unavailable"
    return "source_pass_claim_not_confirmed"


def run_grounded_live(client, *, ledger_path=None, read_feed=None, utc_now=None, budget=None):
    """Daily grounded publish: discover, read official PDF, analyze, then publish verified rows.

    Legacy RSS rows are never written. A failed official PDF download costs no model call
    and stays queued for a bounded later source phase. Failed publishes return to the queue while
    deterministic operation IDs keep retries idempotent.
    """
    if client is None:
        return {"status": "grounded_live_client_missing", "added": 0, "published": 0}
    from scripts.disclosures.egx_official_feed import CAIRO, discover, run_discovery_shadow
    ledger = ledger_path or _live_state_path()
    related_reader = lambda doc: read_related_disclosures(client, doc)
    budget = budget or DisclosureRunBudget()
    checked_at = utc_now or datetime.now(timezone.utc)
    cairo_day = checked_at.astimezone(CAIRO).date().isoformat()
    budget.daily = DisclosureDailyBudget(client, cairo_day, budget, checked_at, CAIRO)

    def read_entry(entry):
        return read_official_or_mirror(entry, budget=budget)

    def publish(entry, outcome):
        try:
            return _publish_verified(client, entry, outcome)
        except Exception:
            return {**outcome, "status": "needs_review", "reason": "publish_failed", "_ledger_state": "publish_retry"}

    def published_ids(identities):
        # Scheduling hint only. Never infer that the PDF is unchanged here.
        rows = {grounded_identifiers(key, "")[0]: key for key in identities}
        known = set()
        keys = list(rows)
        for start in range(0, len(keys), 50):
            batch = keys[start:start + 50]
            result = (client.table("egx_disclosures").select("id")
                      .in_("id", batch).limit(len(batch)).execute())
            known.update(rows[r["id"]] for r in result.data or [] if r.get("id") in rows)
        return known

    def process(entries, verified_retries):
        # Manual recovery uses the same deterministic announcement row ID as
        # live publication. A confirmed, unchanged recovered announcement must
        # not consume a second model call just because the local queue is stale.
        known, published_sources = {}, {}
        ids = {grounded_identifiers(entry.get("announcement_id") or entry["source_url"], "")[0]: entry
               for entry in entries}
        try:
            result = (client.table("egx_disclosures")
                      .select("id,symbol,disclosure_date,title,source_url,metadata")
                      .in_("id", list(ids)).limit(len(ids)).execute())
            if not isinstance(result.data, list):
                raise ValueError("invalid published disclosure lookup")
            for existing in result.data:
                entry = ids.get(existing.get("id"))
                grounding = (existing.get("metadata") or {}).get("grounded_disclosure") or {}
                if entry and grounding.get("status") == "verified":
                    published_sources[entry["announcement_id"]] = existing
                if (entry and grounding.get("manual_review") is True
                        and grounding.get("status") == "verified"
                        and existing.get("symbol") in (entry.get("allowed_symbols") or [])
                        and grounding.get("isin") == entry.get("isin")
                        and grounding.get("attachments") == entry.get("attachments")
                        and not grounding.get("manual_review_scope")
                        and isinstance(entry.get("attachments"), list)
                        and len(entry["attachments"]) == 1
                        and grounding.get("announcement_id") == entry.get("announcement_id")
                        and existing.get("source_url") in list(_source_candidates(entry))
                        and grounding.get("source_url") == existing.get("source_url")
                        and isinstance(grounding.get("source_hash"), str)
                        and re.fullmatch(r"[0-9a-f]{64}", grounding["source_hash"])
                        and existing.get("disclosure_date") == entry.get("published_date")
                        and existing.get("title") == entry.get("title")):
                    known[entry["announcement_id"]] = {
                        "status": "verified", "reason": "already_published",
                        "publish_status": "already_published", "_ledger_state": "published",
                        "row_id": existing["id"], "source_url": existing["source_url"],
                    }
        except Exception:
            # Missing DB proof can mask a manual review or a previous successful
            # publish. Keep the work eligible and spend nothing on this batch.
            return [{"status": "needs_review", "reason": "budget_not_started",
                     "diagnostic_code": "existing_disclosures_unavailable",
                     "source_url": entry.get("source_url")} for entry in entries], budget.usage()
        pending = [entry for entry in entries if entry.get("announcement_id") not in known]
        remaining = iter(preview_manifest(pending, budget=budget, related_reader=related_reader, read=read_entry,
                                         publish_verified=publish, verified_retries=verified_retries,
                                         published_sources=published_sources,
                                         source_claim_factory=lambda entry, doc: DisclosureSourceClaim(client, entry, doc, checked_at)))
        outcomes = [known[entry["announcement_id"]] if entry.get("announcement_id") in known else next(remaining)
                    for entry in entries]
        return outcomes, budget.usage()

    state = run_discovery_shadow(ledger, process, read_feed=read_feed or discover, utc_now=checked_at,
                                 prioritize_recent=True, reuse_publish_retry=True, live_multi_pass=True,
                                 claim_live_phase=lambda: _claim_live_source_phase(client, cairo_day, checked_at),
                                 published_ids=published_ids)
    if budget.paid_claim_error:
        state["claim_reason"] = budget.paid_claim_error
    has_checked_work = state.get("reviewed", 0) > 0 or state.get("claim_reason") in {"source_pass_cooldown", "bounded_source_attempts_exhausted"}
    if budget.daily.usage() is None and has_checked_work:
        # A skipped phase may still have an existing daily paid ledger. One
        # targeted private read reports the aggregate; legacy unknown remains
        # unlabeled rather than inventing a remaining balance.
        try:
            budget.daily._read()
        except BudgetExhausted:
            pass
    if budget.daily.usage() is not None:
        state["daily_usage"] = budget.daily.usage()
    state.setdefault("usage", budget.usage())
    outcomes = state.pop("outcomes", [])
    for outcome in outcomes:
        outcome.pop("_ledger_state", None)
    destination = os.getenv("EGX_GROUNDED_DISCLOSURE_PREVIEW")
    if destination and outcomes:
        Path(destination).write_text(json.dumps(outcomes, ensure_ascii=False, indent=2), encoding="utf-8")
    if state.get("status") == "shadow":
        published = sum(1 for outcome in outcomes if outcome.get("publish_status") == "published")
        state["status"] = "live"
        state["added"] = published
        state["published"] = published
        state["deferred"] = sum(outcome.get("reason") in {"budget_deferred", "budget_not_started", "source_claim_pending", "source_retry_waiting_day", "related_context_unavailable"} for outcome in outcomes)
        state["source_unavailable"] = sum(outcome.get("reason") == "source_read_failed" for outcome in outcomes)
        from collections import Counter
        state["outcome_reasons"] = dict(Counter(outcome.get("reason") or outcome.get("publish_status")
                                               or outcome.get("status", "unknown") for outcome in outcomes))
        state["source_failures"] = dict(Counter(outcome["source_failure"] for outcome in outcomes if outcome.get("source_failure")))
        state["diagnostic_codes"] = dict(Counter(outcome["diagnostic_code"] for outcome in outcomes if outcome.get("diagnostic_code")))
        state["publish_failed"] = state["outcome_reasons"].get("publish_failed", 0)
        state["already_published"] = state["outcome_reasons"].get("already_published", 0)
        state["needs_review"] = sum(outcome.get("status") == "needs_review" for outcome in outcomes)
    elif isinstance(state.get("status"), str) and state["status"].startswith("shadow_"):
        state["status"] = "live_" + state["status"][len("shadow_"):]
        state.setdefault("added", 0)
        state.setdefault("published", 0)
    return state


def main():
    import argparse
    from dotenv import load_dotenv

    parser = argparse.ArgumentParser(description="Read official PDFs and preview grounded disclosure proposals")
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    load_dotenv()
    payload = args.manifest.read_bytes()
    if len(payload) > 250000:
        parser.error("manifest too large")
    budget = DisclosureRunBudget()
    rows = preview_manifest(json.loads(payload.decode("utf-8-sig")), budget=budget)
    args.output.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"reviewed": len(rows), "verified": sum(r["status"] == "verified" for r in rows), "usage": budget.usage(),
                      "results": [{"status": r["status"], "reason": r.get("reason")} for r in rows]}))


if __name__ == "__main__":
    main()
