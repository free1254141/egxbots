"""Deterministic daily-bar evaluation shared by production and offline replay.

Policy changes are explicit and versioned. This is an execution policy, not a
claim that an old trained model was trained with identical labels or barriers.
"""
from datetime import date
from math import isfinite

POLICY_VERSION = "fixed_barriers_v2"
LIVE_MEDIUM_TREND_VERSION = "egx_public_medium_stop_only_v1"
MAX_ENTRY_CLOSE_MISMATCH = 0.02
MAX_STOP_LOSS_DISTANCE = 0.10
MAX_CORPORATE_ACTION_DROP = 0.25
CONFIRMED_ACTION_GAP = 0.08
MAX_CORPORATE_ACTION_JUMP = 0.35


class CorporateActionDiscontinuity(ValueError):
    """Raised when a session bar reflects an unadjusted corporate action gap."""

    def __init__(self, day, prior_close, opening, close, *, confirmed=False):
        self.day = day
        self.prior_close = prior_close
        self.opening = opening
        self.close = close
        self.confirmed = bool(confirmed)
        self.change_pct = ((close / prior_close) - 1.0) * 100.0 if prior_close else 0.0
        super().__init__(
            f"Unadjusted corporate action discontinuity on {day}: "
            f"prior_close={prior_close} -> open={opening}, close={close}"
        )


def _verified_action_records(records):
    """Yield only evidence carrying an exact effective date and documented factor.

    Legacy date-only values, publication dates, and unverified/classified notices
    are intentionally insufficient to change a recommendation's price basis.
    """
    if isinstance(records, dict):
        # Only a single evidence record (or a per-symbol record list) is valid.
        if any(k in records for k in ("date", "effective_ex_date", "ex_date")):
            records = [records]
        else:
            return
    if not isinstance(records, (list, tuple, set)):
        return
    for record in records:
        if not isinstance(record, dict) or record.get("confirmed") is not True:
            continue
        raw_day = record.get("date") or record.get("effective_ex_date") or record.get("ex_date") or record.get("effective_date")
        try:
            action_day = date.fromisoformat(str(raw_day)[:10]).isoformat()
        except (ValueError, TypeError):
            continue
        raw_factor = record.get("factor")
        factor = None if isinstance(raw_factor, bool) else positive(raw_factor)
        provenance = record.get("provenance") or record.get("source") or record.get("source_url") or record.get("url")
        if factor is None or factor == 1.0 or not provenance:
            continue
        yield action_day, factor, record


def corporate_action_verified_factor(day: str, records):
    """Return the one documented multiplier for this exact effective session.

    Conflicting factors are ambiguous and therefore return None. No date-window,
    publication-date, title, or market-price inference is permitted here.
    """
    try:
        exact_day = date.fromisoformat(str(day)[:10]).isoformat()
    except (ValueError, TypeError):
        return None
    factors = [factor for action_day, factor, _ in _verified_action_records(records) or ()
               if action_day == exact_day]
    if not factors:
        return None
    first = factors[0]
    if any(abs(factor - first) > 1e-9 for factor in factors[1:]):
        return None
    return first


def corporate_action_confirmed(day: str, action_records) -> bool:
    """True only when exact-day evidence includes one unambiguous factor."""
    return corporate_action_verified_factor(day, action_records) is not None


def corporate_action_factor_matches_gap(factor, prior_close, opening, close) -> bool:
    """Observed price must favor the authoritative adjusted basis, not raw.

    Compare the opening price (or, when absent, close) to both bases. The
    adjusted basis must fit within 10% and beat raw by at least 2 percentage
    points. A factor is never inferred from either observed price.
    """
    if isinstance(factor, bool):
        return False
    factor, prior_close = positive(factor), positive(prior_close)
    observed = positive(opening) if opening is not None else positive(close)
    if factor is None or factor == 1 or prior_close is None or observed is None:
        return False
    raw_error = abs(observed / prior_close - 1.0)
    adjusted_error = abs(observed / (prior_close * factor) - 1.0)
    return adjusted_error <= 0.10 and raw_error - adjusted_error >= 0.02


def is_corporate_action_gap(
    prior_close,
    opening,
    close,
    *,
    confirmed: bool = False,
    drop_threshold: float = MAX_CORPORATE_ACTION_DROP,
) -> bool:
    """Detect session gaps caused by unadjusted corporate actions (rights, splits, etc.)."""
    prior_val = positive(prior_close)
    close_val = positive(close)
    if prior_val is None or close_val is None:
        return False
    open_val = positive(opening) if opening is not None else None
    close_chg = close_val / prior_val - 1.0
    open_chg = (open_val / prior_val - 1.0) if open_val is not None else None

    if (
        close_chg <= -drop_threshold
        or (open_chg is not None and open_chg <= -drop_threshold and close_chg <= -0.20)
        or close_chg >= MAX_CORPORATE_ACTION_JUMP
        or (open_chg is not None and open_chg >= MAX_CORPORATE_ACTION_JUMP)
    ):
        return True

    if confirmed:
        ref_chg = open_chg if open_chg is not None else close_chg
        if ref_chg <= -CONFIRMED_ACTION_GAP:
            return True
    return False


def corporate_action_rebase_factor(prior_close, opening, close) -> float:
    """Compute multiplicative price-adjustment factor (ref_after / prior_close)."""
    prior_val = positive(prior_close)
    close_val = positive(close)
    if prior_val is None or close_val is None:
        return 1.0
    open_val = positive(opening) if opening is not None else None
    ref_after = (
        close_val
        if (open_val is None or abs(close_val / open_val - 1.0) <= 0.03)
        else open_val
    )
    return ref_after / prior_val


def positive(value):
    try:
        number = float(value)
        return number if isfinite(number) and number > 0 else None
    except (TypeError, ValueError):
        return None


def valid_candidate(row, minimum_rr=1.5, max_stop_pct=MAX_STOP_LOSS_DISTANCE):
    return candidate_assessment(row, minimum_rr=minimum_rr, max_stop_pct=max_stop_pct)["accepted"]


def candidate_assessment(row, minimum_rr=1.5, max_stop_pct=MAX_STOP_LOSS_DISTANCE):
    entry, target, stop = (positive(row.get(key)) for key in ("last_close", "target_price", "stop_loss"))
    result = dict(symbol=row.get("symbol"), entry=entry, target=target, stop=stop,
                  minimum_rr=minimum_rr, risk_reward=None, accepted=False)
    if entry is None or target is None or stop is None or not stop < entry < target:
        return {**result, "reason": "invalid_price_geometry"}
    stop_dist = (entry - stop) / entry
    rr = (target - entry) / (entry - stop)
    result = {**result, "risk_reward": round(rr, 6), "stop_distance_pct": round(stop_dist * 100, 4)}
    if max_stop_pct is not None and stop_dist > max_stop_pct + 1e-6:
        return {**result, "accepted": False, "reason": "stop_loss_too_wide"}
    return {**result, "accepted": rr >= minimum_rr,
            "reason": "accepted" if rr >= minimum_rr else "risk_reward_below_minimum"}


def resolve_signal_reference(entry, bars, published_date, price_date=None, max_age_days=14, *, rebased=False, corporate_action_dates=None):
    """Use the latest actual session, not the timestamp of publication.

    Never search older matching prices when the latest reference disagrees.
    Never infer a corporate-action adjustment from a coincidental price match.
    """
    from datetime import date
    cutoff = str(price_date or published_date)[:10]
    prior = [b for b in bars if str(b.get("date", ""))[:10] <= cutoff]
    if not prior:
        return {"ok": False, "reason": "missing_signal_history"}
    reference = max(prior, key=lambda b: str(b["date"])[:10])
    day = str(reference["date"])[:10]
    if price_date and day != cutoff:
        return {"ok": False, "reason": "missing_explicit_signal_bar", "price_date": day}
    age = (date.fromisoformat(str(published_date)[:10]) - date.fromisoformat(day)).days
    if age < 0 or age > max_age_days:
        return {"ok": False, "reason": "stale_signal_reference", "price_date": day}
    if price_basis_matches(entry, reference.get("close")):
        return dict(ok=True, reason="verified_last_trading_session", price_date=day, close=reference.get("close"))
    if rebased:
        prev_close = positive(reference.get("close"))
        cum_factor = 1.0
        future_bars = sorted((b for b in bars if str(b.get("date", ""))[:10] > day), key=lambda b: str(b.get("date", ""))[:10])
        for bar in future_bars:
            b_close = positive(bar.get("close"))
            b_open = positive(bar.get("open")) if bar.get("open") is not None else None
            if b_close is None or prev_close is None:
                continue
            day = str(bar.get("date", ""))[:10]
            factor = corporate_action_verified_factor(day, corporate_action_dates or ())
            confirmed = factor is not None
            if corporate_action_factor_matches_gap(factor, prev_close, b_open, b_close):
                cum_factor *= factor
                ref_scaled = positive(reference.get("close")) * cum_factor
                if price_basis_matches(entry, ref_scaled, tolerance=0.03):
                    return dict(ok=True, reason="verified_rebased_signal_reference", price_date=day, close=reference.get("close"))
            prev_close = b_close
    return dict(ok=False, reason="incompatible_price_basis", price_date=day, close=reference.get("close"))


def profit_protection_stop(entry, stop, bars, day, policy):
    """ATR protection calculated with data available at this close only."""
    if not policy or day < str(policy.get("effective_from", "9999")):
        return None
    history = sorted((b for b in bars if str(b["date"])[:10] <= day), key=lambda b: str(b["date"]))
    window = int(policy.get("atr_window", 14))
    if len(history) < window + 1:
        return None
    last = history[-1]
    close = positive(last.get("close"))
    if not close or (last.get("volume") is not None and float(last["volume"]) <= 0):
        return None
    if (close / entry - 1) * 100 < float(policy.get("trigger_pct", 5)):
        return None
    ranges = []
    for previous, current in zip(history[-window-1:-1], history[-window:]):
        high, low, prior_close = (positive(v) for v in (current.get("high"), current.get("low"), previous.get("close")))
        if high is None or low is None or prior_close is None or high < low:
            return None
        ranges.append(max(high-low, abs(high-prior_close), abs(low-prior_close)))
    atr = sum(ranges) / window
    closes = [positive(b.get("close")) for b in history[-20:]]
    if any(c is None for c in closes):
        return None
    trending = len(closes) == 20 and close >= sum(closes) / len(closes)
    multiplier = float(policy.get("trend_atr_multiple", 2.5) if trending else policy.get("atr_multiple", 2))
    distance = max(multiplier * atr, close * float(policy.get("minimum_distance_pct", 3)) / 100)
    candidate = round(close - distance, 6)
    if not max(entry, stop or 0) < candidate < close:
        return None
    return dict(type="stop_raised", old_stop=stop, new_stop=candidate, current_price=close,
                pl_pct=(close/entry-1)*100, effective_after=day, timestamp=f"{day}T23:59:59",
                atr=round(atr, 6), atr_multiple=multiplier, policy_version=policy.get("version"),
                reason_ar="حماية الربح بوقف متحرك حسب التقلب والاتجاه؛ يسري من الجلسة التالية",
                reason_en="ATR profit protection effective from the next session")


def price_basis_matches(entry, signal_close, tolerance=MAX_ENTRY_CLOSE_MISMATCH):
    """Reject a mixed adjusted/raw price history before comparing barriers."""
    entry, signal_close = positive(entry), positive(signal_close)
    return (entry is not None and signal_close is not None and
            abs(signal_close / entry - 1) <= tolerance)


def medium_trend_adjustment(entry, target, stop, mark, *, effective_after, timestamp,
                            high=None, atr_adjustment=None):
    """Ratchet a live long position on a verified *new* point, never exit it.

    A session high can verify target progress, but only the latest observed
    price or final close can anchor a tighter stop. Keep a 3% minimum buffer
    and lock at most half of the observed gain in the price-only fallback
    (the existing ATR protection can supersede it). Advance a reached target
    to 5% above the verified peak, without using the target as a sell order.
    """
    entry, target, stop, mark = (positive(value) for value in (entry, target, stop, mark))
    if None in (entry, target, stop, mark) or mark < stop:
        return None
    peak = max(mark, positive(high) or mark)
    target_reached = peak >= target
    new_target = round(peak * 1.05, 6) if target_reached else target
    gain = (mark / entry - 1) * 100
    candidates = [stop]
    if mark > entry and (target_reached or mark >= entry * 1.05):
        candidates.append(round(min(entry + (mark - entry) / 2, mark * .97), 6))
    if atr_adjustment:
        candidates.append(positive(atr_adjustment.get("new_stop")) or stop)
    new_stop = max((level for level in candidates if level < mark), default=stop)
    raises_target = new_target > max(peak, target)
    raises_stop = new_stop > stop
    if not (raises_target or raises_stop):
        return None
    return {
        "type": "target_raised" if raises_target else "stop_raised",
        **({"old_target": target, "new_target": new_target} if raises_target else {}),
        **({"old_stop": stop, "new_stop": new_stop} if raises_stop else {}),
        "current_price": mark, "verified_peak": peak, "pl_pct": gain,
        "effective_after": effective_after, "timestamp": timestamp,
        "policy_version": LIVE_MEDIUM_TREND_VERSION,
        "reason_ar": "استمرار الاتجاه؛ المستويات الجديدة تسري بعد هذا الرصد فقط",
        "reason_en": "Trend continues; new levels apply only after this observation",
    }


def evaluate_bars(*, entry, target, stop, bars, entry_date, cursor, max_sessions=None,
                  trail_pct=None, trail_trigger_pct=5.0, sector_risk_by_date=None,
                  recommendation_sector=None, recommendation_symbol=None,
                  weak_symbols_by_date=None, profit_protection=None,
                  max_corporate_action_drop=MAX_CORPORATE_ACTION_DROP,
                  corporate_action_dates=None,
                  rebase_corporate_actions=True, verified_observed_entry=None,
                  live_medium_trend_session=None):
    """Process new bars in order; adjustments take effect on the NEXT bar.

    A cursor is a market-data date, never a row's last modification timestamp.
    Legacy positions can have stop > entry after locking a profit. Missing or
    invalid OHLC makes evaluation fail closed, rather than inventing prices.
    An explicit live medium session enables a stop-only policy and permits
    ratcheting solely on that verified session, not on backfilled bars.
    """
    entry, target, stop = positive(entry), positive(target), positive(stop)
    if entry is None or target is None or stop is None:
        raise ValueError("Missing positive entry/target/stop")
    if max_sessions is not None and max_sessions < 1:
        raise ValueError("max_sessions must be positive")
    if trail_pct is not None and not 0 < trail_pct < 1:
        raise ValueError("trail_pct must be between zero and one")
    by_date = {str(bar.get("date", ""))[:10]: dict(bar) for bar in bars}
    scaled_bars = list(by_date.values())
    prior_bars = sorted((d for d in by_date if d <= entry_date), key=str)
    prior_close = positive(by_date[prior_bars[-1]].get("close")) if prior_bars else None
    if prior_close is None:
        prior_close = entry
    raw_entry_reference = prior_close if verified_observed_entry is None else positive(verified_observed_entry)
    if raw_entry_reference is None:
        raise ValueError("Invalid verified observed entry reference")
    processed_factor = 1.0
    prior_basis_checked = False
    live_medium = live_medium_trend_session is not None
    session_dates = sorted(day for day in by_date if day > entry_date and
                           (positive(by_date[day].get("volume")) is not None if live_medium
                            else by_date[day].get("volume") is None or float(by_date[day]["volume"]) > 0))
    result = dict(status="open", exit_price=None, exit_reason=None, closed_on=None,
                  entry_price=entry, target_price=target, stop_loss=stop,
                  cursor=cursor, last_close=None, sessions_held=0,
                  profit_loss_pct=None, adjustments=[], rebased=False, rebase_factor=1.0)
    for session, day in enumerate(session_dates, 1):
        bar = by_date[day]
        high, low, close = (positive(bar.get(key)) for key in ("high", "low", "close"))
        opening = positive(bar.get("open"))
        if high is None or low is None or close is None or not low <= close <= high:
            raise ValueError(f"Invalid OHLC on {day}")
        if bar.get("open") is not None and (opening is None or not low <= opening <= high):
            raise ValueError(f"Invalid opening price on {day}")
        if day > cursor and not prior_basis_checked:
            if processed_factor != 1.0 and not price_basis_matches(entry, raw_entry_reference * processed_factor, tolerance=0.03):
                raise ValueError("Persisted recommendation does not match verified corporate-action basis")
            prior_basis_checked = True
        if max_corporate_action_drop is not None and prior_close is not None and prior_close > 0:
            factor = corporate_action_verified_factor(day, corporate_action_dates or ())
            confirmed = corporate_action_factor_matches_gap(factor, prior_close, opening, close)
            if confirmed or is_corporate_action_gap(
                prior_close,
                opening,
                close,
                confirmed=confirmed,
                drop_threshold=max_corporate_action_drop,
            ):
                if not rebase_corporate_actions or not confirmed:
                    raise CorporateActionDiscontinuity(
                        day, prior_close, opening, close, confirmed=confirmed
                    )
                for prev_day, prev_bar in by_date.items():
                    if prev_day < day:
                        for price_key in ("open", "high", "low", "close"):
                            val = positive(prev_bar.get(price_key))
                            if val is not None:
                                prev_bar[price_key] = val * factor
                if day <= cursor:
                    # The cursor means this historical event was already evaluated.
                    # Normalize only local bars; persisted levels must never be scaled twice.
                    processed_factor *= factor
                    prior_close = close
                    continue
                if not price_basis_matches(entry, raw_entry_reference * processed_factor, tolerance=0.03):
                    raise ValueError("Recommendation entry does not match verified pre-event price basis")
                processed_factor *= factor
                decimals = 3 if (entry * factor) < 2.0 else 2
                old_entry, old_target, old_stop = entry, target, stop
                entry = round(entry * factor, decimals)
                target = round(target * factor, decimals)
                stop = round(stop * factor, decimals)
                result["entry_price"] = entry
                result["target_price"] = target
                result["stop_loss"] = stop
                result["rebased"] = True
                result["rebase_factor"] = round(result["rebase_factor"] * factor, 6)
                result.setdefault("rebased_day", day)
                if not any(
                    isinstance(adj, dict) and adj.get("type") == "corporate_action_rebase" and adj.get("effective_after") == day
                    for adj in result["adjustments"]
                ):
                    result["adjustments"].append(dict(
                            type="corporate_action_rebase",
                            old_entry=old_entry,
                            new_entry=entry,
                            old_target=old_target,
                            new_target=target,
                            old_stop=old_stop,
                            new_stop=stop,
                            rebase_factor=round(factor, 6),
                            prior_close=prior_close,
                            current_price=close,
                            pl_pct=round((close / entry - 1.0) * 100.0, 2),
                            effective_after=day,
                            timestamp=f"{day}T23:59:59",
                            confirmed=confirmed,
                            reason_ar=f"تعديل تلقائي لمستويات التوصية بعد حدث رأسمالي / تقسيم (معامل {factor:.4f})",
                            reason_en=f"Automatic price rebase after corporate action / split (factor {factor:.4f})",
                    ))
        prior_close = close
        # Older bars establish price basis, corporate-action continuity and
        # ATR history, but do not have the runner's exact close certificate.
        # They cannot reconstruct an exit or apply a new barrier retroactively.
        if day <= cursor or (live_medium and day != live_medium_trend_session):
            continue
        result.update(cursor=day, last_close=close, sessions_held=session)
        exit_price, reason = None, None
        # A gap through a target was already executable at the open. Evaluate it
        # before the daily low so a later intraday reversal cannot erase the fill.
        if live_medium:
            # Never apply this session's raised levels to its earlier low.
            # A gap uses the known opening reference, not an assumed fill at
            # the stop. Later breaches use the modeled stop reference.
            if opening is not None and opening < stop:
                exit_price, reason = opening, "stop_hit"
            elif low < stop:
                exit_price, reason = stop, "stop_hit"
        elif opening is not None and opening >= target:
            exit_price, reason = target, "target_hit"
        elif opening is not None and opening <= stop:
            exit_price, reason = opening, "stop_hit"
        elif low <= stop:
            exit_price = min(opening, stop) if opening is not None else stop
            reason = "stop_hit"
        elif high >= target:
            exit_price, reason = target, "target_hit"
        elif max_sessions is not None and session >= max_sessions:
            exit_price, reason = close, "time_exit"
        # Sector risk is evaluated at the session close, after intraday barriers.
        # The caller only supplies dates where both broad-market weakness and
        # sector distribution were independently confirmed.
        risk = (sector_risk_by_date or {}).get(day, {})
        weak_symbols = (weak_symbols_by_date or {}).get(day, set())
        weak_stock = recommendation_symbol and recommendation_symbol in weak_symbols
        if not live_medium and exit_price is None and recommendation_sector and recommendation_sector in risk and weak_stock:
            exit_price, reason = close, "sector_distribution_exit"
        if exit_price is not None:
            pnl = (exit_price / entry - 1) * 100
            result.update(status="win" if pnl >= 0 else "loss", exit_price=exit_price,
                          profit_loss_pct=pnl, closed_on=day, exit_reason=reason)
            if reason == "sector_distribution_exit":
                result["sector_risk"] = risk[recommendation_sector]
            return result
        result["profit_loss_pct"] = (close / entry - 1) * 100
        if live_medium:
            adjustment = medium_trend_adjustment(
                entry, target, stop, close, high=high, effective_after=day,
                timestamp=f"{day}T23:59:59",
                atr_adjustment=profit_protection_stop(entry, stop, scaled_bars, day, profit_protection),
            )
            if adjustment:
                target = adjustment.get("new_target", target)
                stop = adjustment.get("new_stop", stop)
                result.update(target_price=target, stop_loss=stop)
                result["adjustments"].append(adjustment)
            continue
        if trail_pct is not None and result["profit_loss_pct"] >= trail_trigger_pct:
            candidate = close * (1 - trail_pct)
            if stop < candidate < close:
                result["adjustments"].append(dict(type="stop_raised", old_stop=stop,
                    new_stop=candidate, current_price=close,
                    pl_pct=result["profit_loss_pct"], effective_after=day,
                    timestamp=f"{day}T23:59:59", reason_ar="حماية الربح من الجلسة التالية",
                    reason_en="Profit protection from next session"))
                stop = candidate
                result["stop_loss"] = stop
        adjustment = profit_protection_stop(entry, stop, scaled_bars, day, profit_protection)
        if adjustment:
            result["adjustments"].append(adjustment)
            stop = adjustment["new_stop"]
            result["stop_loss"] = stop
    if not prior_basis_checked and processed_factor != 1.0 and not price_basis_matches(entry, raw_entry_reference * processed_factor, tolerance=0.03):
        raise ValueError("Persisted recommendation does not match verified corporate-action basis")
    # Policy activation may happen after this session was already evaluated.
    # Raise tomorrow's stop without re-evaluating today's intraday barriers.
    if (not live_medium and result["last_close"] is None and by_date and cursor in by_date
            and (verified_observed_entry is None or cursor > entry_date)):
        adjustment = profit_protection_stop(entry, stop, scaled_bars, cursor, profit_protection)
        if adjustment:
            result.update(last_close=adjustment["current_price"], stop_loss=adjustment["new_stop"],
                          profit_loss_pct=adjustment["pl_pct"], sessions_held=len([d for d in session_dates if d <= cursor]),
                          adjustments=result["adjustments"] + [adjustment])
    if result["last_close"] is None and result.get("rebased"):
        cursor_bar = by_date.get(cursor)
        if cursor_bar is None:
            prior_cursor_days = [d for d in session_dates if d <= cursor]
            if prior_cursor_days:
                cursor_bar = by_date.get(prior_cursor_days[-1])
        cursor_close = positive(cursor_bar.get("close")) if cursor_bar else None
        if cursor_close is not None:
            result.update(
                last_close=cursor_close,
                profit_loss_pct=(cursor_close / entry - 1.0) * 100.0,
                sessions_held=len([d for d in session_dates if d <= cursor]),
            )
    return result
