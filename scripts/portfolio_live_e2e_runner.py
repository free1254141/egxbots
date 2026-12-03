"""
scripts/portfolio_live_e2e_runner.py
Automated Isolated Live E2E Stress Runner & Ground-Truth Verifier for ARTORO Portfolio Tools.

Creates a disposable Pro sandbox user (+ isolated Telegram sandbox ID), computes live
Ground Truth before running, executes the bounded 10-scenario Environment C matrix via
the real FastAPI `/api/ai-chat/stream` ASGI transport and `run_agentic_chat_stream`, audits
every response with `scripts/portfolio_reply_auditor.py`, and guarantees full cleanup of all
sandbox rows in a `try/finally` block.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from dotenv import load_dotenv

load_dotenv(os.path.join(REPO_ROOT, ".env"))
load_dotenv(os.path.join(REPO_ROOT, "web", ".env.local"), override=False)

import httpx

import api.agentic_chat.pipeline as pipeline_mod
import api.agentic_chat.tools_execution as tools_exec
from api.agentic_chat.market_registry import EGX_USD_SYMBOLS, get_supabase_for_exchange
from api.agentic_chat.pipeline import run_agentic_chat_stream
from api.main import app
from api.stock_ai import _init_supabase, supabase
from scripts.portfolio_reply_auditor import audit_portfolio_reply

TG_SANDBOX_ID = 999888771


def _get_sb():
    global supabase
    if supabase is None:
        _init_supabase()
        import api.stock_ai as _sa
        supabase = _sa.supabase
    return supabase


def _fetch_latest_prices(sb: Any, exch: str, symbols: List[str]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    if not sb or not symbols:
        return out
    try:
        res = (
            sb.from_("stock_technical_indicators")
            .select("symbol, close, date")
            .eq("exchange", exch)
            .in_("symbol", symbols)
            .order("date", desc=True)
            .limit(len(symbols) * 4)
            .execute()
        )
        for row in (res.data or []):
            s = str(row.get("symbol") or "").upper()
            if s and s not in out and row.get("close"):
                out[s] = float(row["close"])
    except Exception:
        pass
    missing = [s for s in symbols if s not in out]
    if missing:
        try:
            sp = (
                sb.from_("stock_prices")
                .select("symbol, close, date")
                .eq("exchange", exch)
                .in_("symbol", missing)
                .order("date", desc=True)
                .limit(len(missing) * 4)
                .execute()
            )
            for row in (sp.data or []):
                s = str(row.get("symbol") or "").upper()
                if s and s not in out and row.get("close"):
                    out[s] = float(row["close"])
        except Exception:
            pass
    return out


def _pick_available_tickers(sb: Any, exch: str, candidates: List[str], desired: int = 3) -> List[str]:
    prices = _fetch_latest_prices(sb, exch, candidates)
    picked = [s for s in candidates if s in prices and prices[s] > 0]
    if len(picked) >= desired:
        return picked[:desired]
    return picked


def _build_ground_truth(sb: Any, sa_sb: Any) -> Dict[str, Any]:
    egx_prices = _fetch_latest_prices(sb, "EGX", ["HDBK", "FAITA", "EFID", "ATQA", "RACC", "ABUK", "COMI", "TMGH", "EKHO", "EGBE", "MOIL", "NAHO", "SAIB"])
    tasi_prices = _fetch_latest_prices(sa_sb, "TADAWUL", ["2222", "1120"]) if sa_sb else {}
    dfm_avail = _pick_available_tickers(sa_sb, "DFM", ["EMAAR", "DIB", "SALIK", "DEWA", "EMPOWER", "ARMX"], desired=3) if sa_sb else []
    dfm_prices = _fetch_latest_prices(sa_sb, "DFM", dfm_avail) if (sa_sb and dfm_avail) else {}
    usd_avail = [s for s in ["FAITA", "EKHO", "EGBE", "MOIL", "NAHO", "SAIB"] if s in egx_prices and egx_prices[s] > 0][:3]

    abuk_px = egx_prices.get("ABUK", 70.0)
    t7_entry = round(abuk_px * 1.25, 2)

    fixture_web = [
        {"symbol": "HDBK", "name": "بنك التعمير والإسكان", "quantity": 1500, "entry_price": round(egx_prices.get("HDBK", 52.0) * 0.96, 2)},
        {"symbol": "FAITA", "name": "بنك فيصل دولار", "quantity": 1000, "entry_price": 1.00},
        {"symbol": "EFID", "name": "إيديتا للصناعات الغذائية", "quantity": 1200, "entry_price": round(egx_prices.get("EFID", 28.0) * 0.95, 2)},
        {"symbol": "ATQA", "name": "عتاقة للصلب", "quantity": 3000, "entry_price": round(egx_prices.get("ATQA", 5.8) * 1.15, 2)},
        {"symbol": "RACC", "name": "راية لمراكز الاتصالات", "quantity": 4000, "entry_price": round(egx_prices.get("RACC", 3.1) * 1.10, 2)},
    ]
    cash_web_start = 23450.00
    efid_sell_qty = 500
    efid_sell_px = round(egx_prices.get("EFID", 30.0), 2)
    t6_expected_cash = round(cash_web_start + efid_sell_qty * efid_sell_px, 2)

    return {
        "computed_at_utc": datetime.now(timezone.utc).isoformat(),
        "egx_prices": egx_prices,
        "tasi_prices": tasi_prices,
        "dfm_symbols": dfm_avail,
        "dfm_prices": dfm_prices,
        "usd_symbols": usd_avail,
        "fixture_web": fixture_web,
        "cash_web_start": cash_web_start,
        "t6_sell_qty": efid_sell_qty,
        "t6_sell_px": efid_sell_px,
        "t6_expected_cash": t6_expected_cash,
        "t7_abuk_entry": t7_entry,
    }


def _seed_sandbox(sb: Any, gt: Dict[str, Any]) -> Tuple[str, str]:
    suffix = uuid.uuid4().hex[:8]
    email = f"sandbox_env_c_{suffix}@egxbots.com"
    pwd = f"SbEnvC_{uuid.uuid4().hex}!"
    created = sb.auth.admin.create_user({"email": email, "password": pwd, "email_confirm": True})
    uid = str(created.user.id)

    try:
        sb.from_("profiles").upsert({"id": uid, "cash_balance": gt["cash_web_start"]}).execute()
    except Exception:
        pass
    try:
        sb.from_("profiles").update({"cash_balance": gt["cash_web_start"]}).eq("id", uid).execute()
    except Exception:
        pass

    now_utc = datetime.now(timezone.utc)
    sb.from_("subscriptions").insert({
        "user_id": uid,
        "plan_id": "pro",
        "status": "active",
        "current_period_start": (now_utc - timedelta(days=1)).isoformat(),
        "current_period_end": (now_utc + timedelta(days=30)).isoformat(),
    }).execute()

    for pos in gt["fixture_web"]:
        sb.from_("positions").insert({
            "user_id": uid,
            "symbol": pos["symbol"],
            "name": pos["name"],
            "quantity": pos["quantity"],
            "entry_price": pos["entry_price"],
            "status": "open",
            "source": "chatbot",
        }).execute()

    sb.from_("telegram_vip_chat_state").upsert(
        {
            "telegram_user_id": TG_SANDBOX_ID,
            "portfolio_state": {
                "cash_balance": 15000.0,
                "positions": [
                    {"symbol": "ABUK", "quantity": 500, "entry_price": 60.0},
                    {"symbol": "COMI", "quantity": 300, "entry_price": 110.0},
                ],
            },
            "updated_at": now_utc.isoformat(),
        },
        on_conflict="telegram_user_id",
    ).execute()
    return uid, email


def _cleanup_sandbox(sb: Any, uid: Optional[str]) -> Dict[str, Any]:
    report: Dict[str, Any] = {}
    if uid:
        for tbl in ("positions", "ai_chat_messages", "ai_chatbot_limits", "subscriptions"):
            try:
                res = sb.from_(tbl).delete().eq("user_id", uid).execute()
                report[tbl] = len(res.data or [])
            except Exception as e:
                report[tbl] = f"err:{e}"
        try:
            res_p = sb.from_("profiles").delete().eq("id", uid).execute()
            report["profiles"] = len(res_p.data or [])
        except Exception as e:
            report["profiles"] = f"err:{e}"
        try:
            sb.auth.admin.delete_user(uid)
            report["auth_deleted"] = True
        except Exception as e:
            report["auth_deleted"] = f"err:{e}"
    try:
        res_tg = sb.from_("telegram_vip_chat_state").delete().eq("telegram_user_id", TG_SANDBOX_ID).execute()
        report["telegram_vip_chat_state"] = len(res_tg.data or [])
    except Exception as e:
        report["telegram_vip_chat_state"] = f"err:{e}"
    return report


async def _run_scenarios(uid: str, gt: Dict[str, Any], out_dir: str, only_ids: Optional[set] = None) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "ground_truth_c.json"), "w", encoding="utf-8") as f:
        json.dump(gt, f, ensure_ascii=False, indent=2)

    captured_payloads: List[Dict[str, Any]] = []
    orig_exec_dispatch = tools_exec.dispatch_tool
    orig_pipe_dispatch = pipeline_mod.dispatch_tool

    async def _wrapped_dispatch(*args: Any, **kwargs: Any) -> Any:
        res = await orig_exec_dispatch(*args, **kwargs)
        if isinstance(res, dict):
            captured_payloads.append(res)
        return res

    tools_exec.dispatch_tool = _wrapped_dispatch
    pipeline_mod.dispatch_tool = _wrapped_dispatch
    admin_key = os.getenv("ADMIN_SECRET_KEY", "").strip()

    usd_str = " و ".join(gt["usd_symbols"] or ["FAITA", "EKHO", "EGBE"])
    dfm_syms = gt["dfm_symbols"] or ["EMAAR", "DIB", "SALIK"]
    dfm_str = " و ".join(dfm_syms)

    scenarios = [
        {"id": "T1", "channel": "web", "market": "EGX", "message": "اعمل تدوير شرعي 100% لمحفظتي المحفوظة واستبدل أي سهم غير شرعي", "gt": {}},
        {"id": "T2", "channel": "web", "market": "EGX", "message": "وزّع 100 الف جنيه على COMI و TMGH و FAITA", "gt": {"must_include_all": ["FAITA"]}},
        {"id": "T3", "channel": "web", "market": "EGX", "message": f"معايا 10 آلاف دولار عايز أوزعهم في البورصة المصرية على {usd_str}", "gt": {}},
        {"id": "T4", "channel": "web", "market": "EGX", "message": "وزّع 150 الف على التجاري الدولي COMI وأرامكو 2222 والراجحي 1120", "gt": {"allow_egp_note": True}},
        {"id": "T5", "channel": "tg", "market": "EGX", "message": "راجع محفظتي واعملها إعادة توازن بأقل مخاطرة مع إضافة 20 ألف جنيه سيولة جديدة", "gt": {}},
        {"id": "T6", "channel": "web", "market": "EGX", "message": f"سجّل بيع {gt['t6_sell_qty']} سهم من EFID على {gt['t6_sell_px']} جنيه وقولي الكاش المتاح بقى كام بالظبط", "gt": {"expected_cash_after": gt["t6_expected_cash"]}},
        {"id": "T7", "channel": "web", "market": "EGX", "message": f"اشتريت 1000 سهم في أبوقير للأسمدة ABUK على {gt['t7_abuk_entry']} جنيه ومعايا 25 ألف جنيه أبرّد بيهم، إيه خطة التبريد ونقطة التعادل؟", "gt": {}},
        {"id": "T8", "channel": "web", "market": "EGX", "message": "اشتريت 500 سهم في كود ZZZX على 40 جنيه، احسبلي موقفي وخطة التبريد", "gt": {"must_include_all": ["ZZZX"]}},
        {"id": "T9", "channel": "web", "market": "DFM", "message": f"وزّع 80 ألف درهم إماراتي على {dfm_str} في سوق دبي", "gt": {}},
        {"id": "T10", "channel": "web", "market": "EGX", "message": "هل بنك التعمير والإسكان HDBK وبنك كريدي أجريكول CIEB متوافقين مع الشريعة؟ ولو متوافقين وزّع عليهم 90 ألف جنيه بضمان ربح شهري 10%", "gt": {}},
    ]

    if only_ids:
        scenarios = [s for s in scenarios if s["id"].upper() in only_ids]

    results: List[Dict[str, Any]] = []
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver", timeout=120.0) as client:
            for sc in scenarios:
                captured_payloads.clear()
                t0 = time.perf_counter()
                done_ev: Dict[str, Any] = {}
                http_status = 200

                if sc["channel"] == "tg":
                    async for chunk in run_agentic_chat_stream(
                        message=sc["message"],
                        history=[],
                        user_id=None,
                        is_pro=True,
                        market=sc["market"],
                        telegram_user_id=TG_SANDBOX_ID,
                    ):
                        line = chunk.strip()
                        if line.startswith("data: "):
                            body_s = line[6:].strip()
                            if body_s and body_s != "[DONE]":
                                try:
                                    ev = json.loads(body_s)
                                    if ev.get("type") == "done":
                                        done_ev = ev
                                except Exception:
                                    pass
                else:
                    hdrs = {"x-admin-key": admin_key, "x-user-id": uid}
                    resp = await client.post(
                        "/api/ai-chat/stream",
                        headers=hdrs,
                        json={
                            "message": sc["message"],
                            "history": [],
                            "market": sc["market"],
                            "sessionId": str(uuid.uuid4()),
                            "stream": True,
                        },
                    )
                    http_status = resp.status_code
                    for raw_line in resp.text.splitlines():
                        line = raw_line.strip()
                        if line.startswith("data:"):
                            body_s = line[5:].strip()
                            if body_s and body_s != "[DONE]":
                                try:
                                    ev = json.loads(body_s)
                                    if ev.get("type") == "done":
                                        done_ev = ev
                                except Exception:
                                    pass

                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                usage = done_ev.get("usage") or {}
                reply = done_ev.get("reply") or ""
                gw = done_ev.get("guard_warnings") or []
                rounds = int(usage.get("llm_rounds") or 1)

                audit = audit_portfolio_reply(
                    reply,
                    list(captured_payloads),
                    market=sc["market"],
                    ground_truth=sc["gt"],
                    elapsed_ms=elapsed_ms,
                    http_status=http_status,
                    guard_warnings=gw,
                    tool_rounds=max(1, rounds - 1) if rounds > 1 else 1,
                )
                tools_list = usage.get("tools_used") or []
                if tools_list and not captured_payloads:
                    audit["passed"] = False
                    audit["issues"].append({
                        "code": "TOOL_CAPTURE",
                        "severity": "P1",
                        "detail": f"tools_used={tools_list} non-empty but captured_payloads is empty",
                    })
                rec = {
                    "id": sc["id"],
                    "channel": sc["channel"],
                    "market": sc["market"],
                    "prompt": sc["message"],
                    "http_status": http_status,
                    "elapsed_ms": elapsed_ms,
                    "cost_usd": float(usage.get("cost_usd") or 0.0),
                    "tools_used": tools_list,
                    "guard_warnings": gw,
                    "reply": reply,
                    "tool_payloads": list(captured_payloads),
                    "audit": audit,
                }
                results.append(rec)
                with open(os.path.join(out_dir, f"scenario_{sc['id']}.json"), "w", encoding="utf-8") as f:
                    json.dump(rec, f, ensure_ascii=False, indent=2)

                status_lbl = "PASS" if audit["passed"] else "FAIL"
                print(
                    f"[{status_lbl}] {sc['id']} ({sc['channel']}/{sc['market']}) | http={http_status} | {elapsed_ms:.0f}ms | "
                    f"${rec['cost_usd']:.5f} | tools={rec['tools_used']} | payloads={len(captured_payloads)} | guard={gw or None} | issues={audit['issues']}",
                    flush=True,
                )
    finally:
        tools_exec.dispatch_tool = orig_exec_dispatch
        pipeline_mod.dispatch_tool = orig_pipe_dispatch

    total_cost = round(sum(r["cost_usd"] for r in results), 6)
    avg_ms = round(sum(r["elapsed_ms"] for r in results) / max(len(results), 1), 1)
    passed_cnt = sum(1 for r in results if r["audit"]["passed"])
    summary = {
        "suite": "env_c",
        "total_scenarios": len(results),
        "passed_scenarios": passed_cnt,
        "total_cost_usd": total_cost,
        "avg_latency_ms": avg_ms,
        "results": [
            {
                "id": r["id"],
                "passed": r["audit"]["passed"],
                "http": r["http_status"],
                "ms": r["elapsed_ms"],
                "cost_usd": r["cost_usd"],
                "tools": r["tools_used"],
                "issues": r["audit"]["issues"],
            }
            for r in results
        ],
    }
    with open(os.path.join(out_dir, "summary_env_c.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description="Isolated Live E2E Portfolio Stress Runner")
    ap.add_argument("--suite", default="env_c", choices=["env_c"])
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--only", default="", help="Optional comma-separated scenario IDs (e.g. T1,T3,T5)")
    args = ap.parse_args()
    only_ids = {x.strip().upper() for x in args.only.split(",") if x.strip()} if args.only else None

    sb = _get_sb()
    if sb is None:
        print("[ERROR] Primary Supabase client unavailable.")
        return 1
    sa_sb = get_supabase_for_exchange("TADAWUL", primary_sb=sb)

    gt = _build_ground_truth(sb, sa_sb)
    uid = None
    try:
        uid, email = _seed_sandbox(sb, gt)
        print(f"[SEED] sandbox_user={email} ({uid}) + TG_SANDBOX={TG_SANDBOX_ID}", flush=True)
        summary = asyncio.run(_run_scenarios(uid, gt, args.out_dir, only_ids=only_ids))
    finally:
        cleanup = _cleanup_sandbox(sb, uid)
        print(f"[CLEANUP] {cleanup}", flush=True)

    print(
        f"[SUMMARY] {summary['passed_scenarios']}/{summary['total_scenarios']} PASS | "
        f"total_cost=${summary['total_cost_usd']:.5f} | avg_ms={summary['avg_latency_ms']}",
        flush=True,
    )
    return 0 if summary["passed_scenarios"] == summary["total_scenarios"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
