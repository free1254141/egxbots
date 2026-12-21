"""Offline tests for the model-driven disclosure gate (no live model calls)."""
import json

from api.disclosure_llm_gate import gate_disclosures


class _Resp:
    status_code = 200

    def __init__(self, verdicts):
        self._verdicts = verdicts

    def json(self):
        return {"choices": [{"message": {"content": json.dumps(self._verdicts, ensure_ascii=False)}}]}


def _item(title, candidates):
    return {"title": title, "disclosure_date": "2026-12-20", "candidates": candidates,
            "symbol": candidates[0]["symbol"], "company_name": candidates[0]["company_name"],
            "metadata": {"exchange": "TADAWUL"}}


def test_gate_picks_owner_not_counterparty_and_rejects_old_news():
    items = [
        _item("نولجنت توقع عقدا مع الإنماء المالية",
              [{"symbol": "1150", "company_name": "مصرف الإنماء"},
               {"symbol": "7200", "company_name": "نولجنت"}]),
        _item("عمومية أسمنت الجنوبية توافق على توزيع الأرباح عن عام 2013",
              [{"symbol": "3050", "company_name": "أسمنت الجنوبية"}]),
    ]
    verdicts = [
        {"idx": 0, "keep": True, "symbol": "7200", "disclosure_type": "material_event",
         "sentiment": "bullish", "ai_summary": "وقعت نولجنت عقدا مع الإنماء المالية. العقد يدعم إيراداتها."},
        {"idx": 1, "keep": False, "symbol": "3050", "disclosure_type": "dividend",
         "sentiment": "bullish", "ai_summary": "خبر قديم."},
    ]
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs)
        # static system prefix first, bounded tokens, hard timeout
        assert kwargs["json"]["messages"][0]["role"] == "system"
        assert kwargs["json"]["max_tokens"] <= 1600
        assert kwargs["timeout"] == 30
        return _Resp(verdicts)

    kept, stats = gate_disclosures(items, "test-key", post=fake_post)
    assert len(calls) == 1  # one call for the whole batch, no retries
    assert [k["symbol"] for k in kept] == ["7200"]
    assert kept[0]["disclosure_type"] == "material_event"
    assert stats == {"gated_in": 2, "kept": 1, "rejected": 1, "gate_failed": 0}


def test_gate_fails_closed_without_retry_or_fallback():
    items = [_item("أرباح معادن ترتفع", [{"symbol": "1211", "company_name": "معادن"}])]
    calls = []

    def failing_post(url, **kwargs):
        calls.append(1)
        raise TimeoutError("slow model")

    kept, stats = gate_disclosures(items, "test-key", post=failing_post)
    assert kept == []
    assert len(calls) == 1
    assert stats["gate_failed"] == 1


def test_gate_rejects_symbol_outside_candidates():
    items = [_item("خبر ما", [{"symbol": "1211", "company_name": "معادن"}])]
    verdicts = [{"idx": 0, "keep": True, "symbol": "9999",
                 "disclosure_type": "earnings", "sentiment": "bullish",
                 "ai_summary": "ملخص."}]
    kept, stats = gate_disclosures(items, "k", post=lambda url, **kw: _Resp(verdicts))
    assert kept == [] and stats["rejected"] == 1
