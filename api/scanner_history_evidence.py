"""Reviewed historical EGX records: audit evidence overlays, never invented fills.

Source: read-only Supabase stock_prices and scanner ledger on 2026-12-25.
Records are matched by exact ID and reviewed fields; new or changed records
are not caught by a broad ticker/date heuristic. Original observed fields
remain in recorded_outcome for subsequent investigation. No send or mutation
in this pure function, and no public claim of actual brokerage execution.
"""
from copy import deepcopy
import json

REVIEWED_EVIDENCE_VERSION = "egx-scanner-record-review-2026-12-25-v1"
REVIEWS = json.loads(r'''
[
  {
    "id": "GTHE_2026-11-02_rsi_oversold",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-02",
      "entry_price": 3.64,
      "exit_date": "2026-11-04",
      "exit_price": 3.7,
      "updated_at": "2026-11-04T08:00:05.367516+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 4,
      "high": 4.88,
      "open": 4.29,
      "close": 4.65,
      "adjusted_close": 4.65
    }
  },
  {
    "id": "KASABF_2026-11-03_rsi_oversold",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-03",
      "entry_price": 5.19,
      "exit_date": "2026-11-04",
      "exit_price": 5.4,
      "updated_at": "2026-11-04T08:00:05.367676+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 6.1,
      "high": 7.32,
      "open": 6.1,
      "close": 7.32,
      "adjusted_close": 7.32
    }
  },
  {
    "id": "DGTZ_2026-11-08_volume_surge",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-08",
      "entry_price": 1.86,
      "exit_date": "2026-11-08",
      "exit_price": 1.95,
      "updated_at": "2026-11-08T10:23:55Z"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 1.64,
      "high": 1.78,
      "open": 1.7,
      "close": 1.78,
      "adjusted_close": 1.78
    }
  },
  {
    "id": "EGTS_2026-11-09_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-09",
      "entry_price": 14.58,
      "exit_date": "2026-11-09",
      "exit_price": 14.14,
      "updated_at": "2026-11-15T15:21:10.932872+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 12.93,
      "high": 13.68,
      "open": 12.93,
      "close": 13.55,
      "adjusted_close": 13.55
    }
  },
  {
    "id": "GMCI_2026-11-09_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-09",
      "entry_price": 1.67,
      "exit_date": "2026-11-09",
      "exit_price": 1.62,
      "updated_at": "2026-11-15T15:21:10.932872+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 1.45,
      "high": 1.55,
      "open": 1.48,
      "close": 1.55,
      "adjusted_close": 1.55
    }
  },
  {
    "id": "CANA_2026-11-11_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-11",
      "entry_price": 50.66,
      "exit_date": "2026-11-11",
      "exit_price": 48.89,
      "updated_at": "2026-11-15T15:21:10.932872+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 32.439968,
      "high": 34.326632,
      "open": 32.499967,
      "close": 34.013299,
      "adjusted_close": 34.013299
    }
  },
  {
    "id": "EITP_2026-11-11_rsi_oversold",
    "expected": {
      "status": "expired",
      "entry_date": "2026-11-11",
      "entry_price": 7.6,
      "exit_date": "2026-11-15",
      "exit_price": 7.6,
      "updated_at": "2026-11-15T08:00:07.323483+00:00"
    },
    "code": "no_daily_bar",
    "bar": null
  },
  {
    "id": "ECAP_2026-11-12_volume_surge",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-12",
      "entry_price": 29.61,
      "exit_date": "2026-11-17",
      "exit_price": 29.61,
      "updated_at": "2026-11-17T08:00:27.172637+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 28.25,
      "high": 29,
      "open": 28.89,
      "close": 28.37,
      "adjusted_close": 28.37
    }
  },
  {
    "id": "EGAS_2026-11-12_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-12",
      "entry_price": 52.9,
      "exit_date": "2026-11-17",
      "exit_price": 51.05,
      "updated_at": "2026-11-17T08:00:27.172637+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 48.5,
      "high": 49.98,
      "open": 49.97,
      "close": 49.11,
      "adjusted_close": 49.11
    }
  },
  {
    "id": "MCQE_2026-11-15_breakout",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-15",
      "entry_price": 195.4,
      "exit_date": "2026-11-17",
      "exit_price": 195.4,
      "updated_at": "2026-11-17T08:00:27.172637+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 178.1,
      "high": 188.29,
      "open": 187.12,
      "close": 179.31,
      "adjusted_close": 179.31
    }
  },
  {
    "id": "ISMQ_2026-11-30_rsi_oversold",
    "expected": {
      "status": "target_hit",
      "entry_date": "2026-11-30",
      "entry_price": 6.66,
      "exit_date": "2026-12-01",
      "exit_price": 6.93,
      "updated_at": "2026-12-01T08:00:28.250442+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 7,
      "high": 7.15,
      "open": 7,
      "close": 7.15,
      "adjusted_close": 7.15
    }
  },
  {
    "id": "KZPC_2026-12-02_rsi_oversold",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-12-02",
      "entry_price": 11.41,
      "exit_date": "2026-12-03",
      "exit_price": 11.09,
      "updated_at": "2026-12-03T08:00:20.411725+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 10.4,
      "high": 10.91,
      "open": 10.9,
      "close": 10.5,
      "adjusted_close": 10.5
    }
  },
  {
    "id": "POUL_2026-12-20_rsi_oversold",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-12-20",
      "entry_price": 6.11,
      "exit_date": "2026-12-24",
      "exit_price": 6.1,
      "updated_at": "2026-12-24T08:05:18.163974+00:00"
    },
    "code": "exit_outside_current_price_basis",
    "bar": {
      "low": 6.25,
      "high": 6.35,
      "open": 6.25,
      "close": 6.3,
      "adjusted_close": 6.3
    }
  },
  {
    "id": "ZEOT_2026-12-23_volume_surge",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-12-23",
      "entry_price": 13.45,
      "exit_date": "2026-12-24",
      "exit_price": 13.22,
      "updated_at": "2026-12-24T08:05:18.163974+00:00"
    },
    "code": "stale_previous_open",
    "bar": {
      "low": 13.04,
      "high": 13.65,
      "open": 13.45,
      "close": 13.08,
      "adjusted_close": 13.08
    },
    "previous_session_open": 13.22,
    "exit_event_cairo": "10:05",
    "provider_delay_seconds": 900
  },
  {
    "id": "COMI_2026-12-24_volume_surge",
    "expected": {
      "status": "active",
      "entry_date": "2026-12-24",
      "entry_price": 129.97,
      "price_as_of": "2026-12-24T07:55:24.037577+00:00",
      "updated_at": "2026-12-24T12:31:29.601335+00:00"
    },
    "code": "preopen_price_used_for_entry",
    "previous_session_close": 129.97,
    "raw_rvol": 0.943,
    "reported_rvol": 2.52
  }
]
''')
REVIEWS.extend(json.loads(r'''
[
  {
    "id": "AMII_2026-11-09_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-09",
      "entry_price": 10.26,
      "exit_date": "2026-11-09",
      "exit_price": 9.95,
      "updated_at": "2026-11-09T10:30:26Z"
    },
    "code": "entry_outside_current_price_basis",
    "entry_bar": {
      "open": 8.41,
      "high": 9.99,
      "low": 8.41,
      "close": 9.8
    },
    "review_date": "2026-12-27",
    "version": "egx-scanner-record-review-2026-12-27-v2"
  },
  {
    "id": "AMPI_2026-11-09_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-09",
      "entry_price": 2.52,
      "exit_date": "2026-11-09",
      "exit_price": 2.44,
      "updated_at": "2026-11-15T15:21:10.932872+00:00"
    },
    "code": "entry_outside_current_price_basis",
    "entry_bar": {
      "open": 2.35,
      "high": 2.43,
      "low": 2.31,
      "close": 2.4
    },
    "review_date": "2026-12-27",
    "version": "egx-scanner-record-review-2026-12-27-v2"
  },
  {
    "id": "TORA_2026-11-12_breakout",
    "expected": {
      "status": "stopped_out",
      "entry_date": "2026-11-12",
      "entry_price": 60,
      "exit_date": "2026-11-16",
      "exit_price": 57.9,
      "updated_at": "2026-11-16T10:28:52.348949+00:00"
    },
    "code": "no_entry_daily_bar",
    "entry_bar": null,
    "review_date": "2026-12-27",
    "version": "egx-scanner-record-review-2026-12-27-v2"
  }
]
'''))
REVIEW_MAP = {row["id"]: row for row in REVIEWS}
EXPLANATIONS = {
    "entry_outside_current_price_basis": "سعر الدخول المسجل خارج نطاق تداول جلسة الدخول؛ لا يمكن اعتماد النتيجة دون تحقق مستقل",
    "no_entry_daily_bar": "لا توجد شمعة يومية مؤكدة لتاريخ الدخول المسجل؛ سعر الدخول غير متحقق",
    "stale_previous_open": "سعر الخروج المسجل يرجع لافتتاح الجلسة السابقة؛ نتيجة التنفيذ غير متحققة",
    "no_daily_bar": "لا توجد شمعة يومية مؤكدة لتاريخ الخروج المسجل",
    "exit_outside_current_price_basis": "سعر الخروج المسجل لا يطابق نطاق الأسعار المتاح؛ قد يختلف أساس السعر بعد إجراء رأسمالي، وتحتاج النتيجة للتحقق",
    "preopen_price_used_for_entry": "إشارة رصد مبنية على سعر قبل افتتاح الجلسة؛ لا يوجد دخول مؤهل",
}
_RECORD_FIELDS = ("status", "entry_date", "entry_price", "price_as_of", "exit_date",
                  "exit_time", "exit_price", "current_price", "return_pct", "net_return_pct",
                  "stop_loss", "exit_reason", "updated_at", "outcome_evidence", "delivered")


def apply_reviewed_scanner_evidence(active, closed):
    """Return audited copies; quarantine only reviewed exact records."""
    revised_active, revised_closed = [], []
    archived_ids = {row.get("id") for row in closed if isinstance(row, dict)}
    for is_active, values in ((False, closed), (True, active)):
        for row in values or []:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            # Preserve the recorded historical result, but a recorded zero
            # under a protection reason is not a hit target. No dispatch fields
            # or execution evidence are created by this classification.
            if (not is_active and row.get("status") == "target_hit"
                    and not isinstance(row.get("return_pct"), bool)
                    and row.get("return_pct") == 0
                    and row.get("exit_reason") == "حماية الأرباح / تفعيل وقف التعادل 🛡️"):
                item.update(status="breakeven", is_breakeven=True,
                            status_review={"original_status":"target_hit",
                                "code":"recorded_flat_protection_exit",
                                "review_date":"2026-12-27"})
            review = REVIEW_MAP.get(row.get("id"))
            prior_review = item.get("historical_review")
            if not review or (isinstance(prior_review, dict) and prior_review.get("version") == REVIEWED_EVIDENCE_VERSION):
                (revised_active if is_active else revised_closed).append(item)
                continue
            if not all(row.get(k) == v for k, v in review["expected"].items()):
                # A changed record is not the exact incident reviewed. Do not
                # rewrite new evidence or infer that the revised outcome failed.
                (revised_active if is_active else revised_closed).append(item)
                continue
            evidence = {k: deepcopy(v) for k, v in review.items() if k not in {"id", "expected"}}
            evidence.setdefault("version", REVIEWED_EVIDENCE_VERSION)
            evidence.setdefault("review_date", "2026-12-25")
            evidence["source"] = "Supabase stock_prices / scanner recorded observation"
            item.update({
                "historical_review": evidence,
                "recorded_outcome": {k: deepcopy(row.get(k)) for k in _RECORD_FIELDS},
                "is_unverified": True,
                "kpi_counted": False,
                "outcome_evidence": "historical_review_excluded",
                "return_pct": None,
                "net_return_pct": None,
                "current_price": None,
                "exit_price": None,
                "exit_reason": EXPLANATIONS[review["code"]],
            })
            if is_active:
                # The original entry signal was invalid. Archive it, not a
                # sale: no fabricated exit date, execution, or return.
                if item.get("id") in archived_ids:
                    continue
                item.update(status="cancelled", entry_state="not_eligible", exit_date=None, exit_time=None)
            else:
                item["status"] = "outcome_unverified"
            revised_closed.append(item)
    return revised_active, revised_closed


def project_reviewed_reference_marks(active):
    """Read projection only: actual closing reference, never mutate lifecycle."""
    result = []
    for row in active:
        value = dict(row)
        reference = value.get("market_close_reference")
        if (value.get("id") == "GBCO_2026-12-20_rsi_oversold"
                and value.get("entry_price") == 18.3
                and value.get("updated_at") == "2026-12-24T12:31:29.601335+00:00"
                and isinstance(reference,dict)
                and reference.get("symbol") == "GBCO" and reference.get("exchange") == "EGX"
                and reference.get("basis") == "verified_daily_close_reference_not_fill"
                and reference.get("date") == "2026-12-27"
                and reference.get("close") == 18.96
                and reference.get("price_row_updated_at") == "2026-12-27T15:01:16.150843+00:00"):
            # This is a dated market reference, not an intraday observation
            # or lifecycle exit; leave stored price cursor and stop unchanged.
            value["current_price"] = reference["close"]
            value["return_pct"] = round((reference["close"]/18.3-1)*100,2)
            value["net_return_pct"] = round(value["return_pct"]-.5,2)
            value["current_price_date"] = reference["date"]
            value["current_price_basis"] = reference["basis"]
        elif (value.get("id") == "GBCO_2026-12-20_rsi_oversold"
                and value.get("updated_at") == "2026-12-24T12:31:29.601335+00:00"
                and value.get("entry_price") == 18.3 and value.get("current_price") == 18.8):
            # Supabase EGX daily close on December 24: 18.75 (actual market bar).
            # The worker's original last-observation cursor remains unchanged.
            value["current_price"] = 18.75
            value["return_pct"] = round((18.75/18.3-1)*100,2)
            value["net_return_pct"] = round(value["return_pct"]-.5,2)
            value["current_price_date"] = "2026-12-24"
            value["current_price_basis"] = "verified_daily_close_reference_not_fill"
        result.append(value)
    return result
