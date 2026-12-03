"""
scripts/portfolio_math_fuzzer.py
Standalone 1,000+ Trial Randomized Stress Fuzzer for `api/portfolio_or_optimizer.py`
(`optimize_portfolio_or` and `build_smart_dca_plan`). Zero DB/LLM calls.
"""

from __future__ import annotations

import argparse
import math
import os
import random
import statistics
import sys
import time
from typing import Dict, List

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.portfolio_or_optimizer import AssetInput, build_smart_dca_plan, optimize_portfolio_or

SECTORS = ["بنوك", "عقارات", "كيماويات", "اتصالات", "أغذية", "خدمات مالية", "صناعة"]
OBJECTIVES = ["balanced", "min_risk", "risk_parity", "max_diversification", "hrp"]
EXCHANGES = ["EGX", "TADAWUL", "DFM", "ADX", "QSE"]


def _synth_returns(rng: random.Random, symbols: List[str], n_days: int) -> Dict[str, Dict[str, float]]:
    if n_days <= 0:
        return {s: {} for s in symbols}
    dates = [f"2026-09-{(i % 28) + 1:02d}-{i:03d}" for i in range(n_days)]
    mkt = [rng.gauss(0.0003, 0.013) for _ in range(n_days)]
    out: Dict[str, Dict[str, float]] = {}
    for sym in symbols:
        beta = rng.uniform(0.15, 1.55)
        vol = rng.uniform(0.005, 0.032)
        out[sym] = {
            dates[i]: max(-0.24, min(0.24, beta * mkt[i] + rng.gauss(0.0, vol)))
            for i in range(n_days)
        }
    return out


def run_fuzzer(trials: int = 1000, dca_trials: int = 300, seed: int = 20261203) -> int:
    rng = random.Random(seed)
    or_latencies_ms: List[float] = []
    dca_latencies_ms: List[float] = []
    failures: List[str] = []

    for t in range(trials):
        n = rng.randint(1, 16)
        symbols = [f"T{t}_{i}" for i in range(n)]
        rets = _synth_returns(rng, symbols, n_days=rng.choice([0, 12, 30, 60]))
        has_existing = rng.random() < 0.65

        assets: List[AssetInput] = []
        holdings_val = 0.0
        zero_capped = set()
        for i, sym in enumerate(symbols):
            px = round(rng.uniform(0.15, 750.0), 2)
            cur_sh = rng.randint(25, 10000) if (has_existing and rng.random() < 0.78) else 0
            holdings_val += cur_sh * px
            ov = None
            excl = None
            if rng.random() < 0.22:
                ov = 0.0
                excl = "استبعاد لاختبار التدوير"
                zero_capped.add(sym)
            elif has_existing and cur_sh > 0 and rng.random() < 0.15:
                ov = 0.04
            assets.append(
                AssetInput(
                    symbol=sym,
                    price=px,
                    name_ar=f"سهم {i}",
                    sector=rng.choice(SECTORS),
                    current_shares=cur_sh,
                    expected_score=round(rng.uniform(-1.0, 1.0), 3),
                    fallback_daily_vol=round(rng.uniform(0.008, 0.06), 4),
                    returns_by_date=rets[sym],
                    max_weight_override=ov,
                    exclusion_reason=excl,
                    avg_daily_volume=rng.choice([None, 3000.0, 150000.0]),
                )
            )

        ex_cash = round(rng.uniform(0.0, 75000.0), 2) if holdings_val > 0 else round(rng.uniform(180.0, 500000.0), 2)
        total_capital = round(holdings_val + ex_cash, 2) if holdings_val > 0 else max(180.0, ex_cash)

        t0 = time.perf_counter()
        res = optimize_portfolio_or(
            assets,
            total_capital=total_capital,
            objective=rng.choice(OBJECTIVES),
            max_weight_pct=rng.choice([15.0, 25.0, 35.0, 55.0]),
            max_sector_pct=rng.choice([25.0, 45.0, 80.0]),
            min_cash_pct=rng.choice([0.0, 5.0, 15.0]),
            exchange=rng.choice(EXCHANGES),
            turnover_penalty=0.015 if holdings_val > 0 else 0.0,
        )
        or_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        inv = res["investedAmount"]
        left = res["leftoverCash"]
        fees = res["estimatedFees"]
        ts = res["tradeSummary"]

        if not (math.isfinite(inv) and math.isfinite(left) and math.isfinite(fees)):
            failures.append(f"trial={t}: non-finite monetary values")
            continue
        if inv > total_capital + 1e-4 or left < -1e-4 or abs((inv + left) - total_capital) > 0.10:
            failures.append(f"trial={t}: budget violation inv={inv} left={left} cap={total_capital}")
            continue
        if abs(ts["netCashAfterFees"] - round(left - fees, 2)) > 0.02:
            failures.append(f"trial={t}: netCashAfterFees mismatch")
            continue
        if holdings_val > 0 and res["hasExistingHoldings"]:
            cash_recon = ex_cash + ts["totalSellValue"] - ts["totalBuyValue"]
            if abs(cash_recon - left) > 0.15:
                failures.append(f"trial={t}: cash reconciliation mismatch recon={cash_recon} left={left}")
                continue

        for row in res["allocations"]:
            if not isinstance(row["targetShares"], int) or row["targetShares"] < 0:
                failures.append(f"trial={t}: invalid targetShares on {row['symbol']}")
                break
            if row["action"] == "HOLD" and (row["targetShares"] != row["currentShares"] or row["deltaShares"] != 0):
                failures.append(f"trial={t}: HOLD delta non-zero on {row['symbol']}")
                break
            if row["symbol"] in zero_capped and (row["action"] == "BUY" or row["deltaShares"] > 0 or row["targetShares"] != 0):
                failures.append(f"trial={t}: excluded asset bought/kept {row['symbol']}")
                break

    for d in range(dca_trials):
        px = round(rng.uniform(0.75, 220.0), 2)
        old_avg = round(px * rng.uniform(1.03, 1.9), 2)
        old_sh = rng.randint(10, 6000)
        budget = round(rng.uniform(1000.0, 90000.0), 2)
        loss_mk = rng.random() < 0.25
        f_score = rng.choice([None, 30.0, 41.0, 58.0, 82.0])
        d_score = rng.choice([None, 22.0, 72.0])
        regime = rng.choice(["value_in_downtrend", "watch_wait", "high_risk_avoid"])

        t0 = time.perf_counter()
        plan = build_smart_dca_plan(
            symbol=f"DCA{d}",
            exchange=rng.choice(EXCHANGES),
            currency="ج.م",
            current_price=px,
            old_shares=old_sh,
            old_avg_price=old_avg,
            dca_budget=budget,
            support_1=round(px * 0.95, 2),
            support_2=round(px * 0.87, 2),
            stop_loss=round(px * 0.80, 2),
            setup_regime=regime,
            dist_score=d_score,
            fund_score=f_score,
            is_loss_making=loss_mk,
        )
        dca_latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        should_block = bool(
            loss_mk
            or regime == "high_risk_avoid"
            or (d_score is not None and d_score >= 65.0)
            or (f_score is not None and f_score < 42.0)
        )
        if plan["dca_allowed"] is not (not should_block):
            failures.append(f"dca={d}: eligibility mismatch allowed={plan['dca_allowed']} expected={not should_block}")
            continue
        if plan["dca_allowed"]:
            t1, t2 = plan["tranches"]
            spent = t1["cost"] + t1["fee"] + t2["cost"] + t2["fee"]
            if abs((spent + plan["leftover_cash"]) - budget) > 0.05:
                failures.append(f"dca={d}: budget conservation mismatch spent={spent} left={plan['leftover_cash']} budget={budget}")

    or_sorted = sorted(or_latencies_ms)
    dca_sorted = sorted(dca_latencies_ms)
    print(
        f"[FUZZ] OR trials={trials} (p50={statistics.median(or_sorted):.2f}ms, max={max(or_sorted):.2f}ms) | "
        f"DCA trials={dca_trials} (p50={statistics.median(dca_sorted):.2f}ms, max={max(dca_sorted):.2f}ms) | "
        f"failures={len(failures)}"
    )
    if failures:
        for f in failures[:15]:
            print(f"  [FAIL] {f}")
        return 1
    print("[PASS] 100% of randomized mathematical & constraint invariants satisfied.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Property-based math fuzzer for OR & DCA portfolio optimizers.")
    ap.add_argument("--trials", type=int, default=1000)
    ap.add_argument("--dca-trials", type=int, default=300)
    ap.add_argument("--seed", type=int, default=20261203)
    args = ap.parse_args()
    return run_fuzzer(trials=args.trials, dca_trials=args.dca_trials, seed=args.seed)


if __name__ == "__main__":
    raise SystemExit(main())
