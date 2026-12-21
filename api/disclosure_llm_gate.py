"""Model-driven disclosure gate (no regex classification).

Design follows the chatbot architecture docs
(docs/chatbot-python-agentic-architecture-2026-11-10.md and
docs/chatbot-current-architecture.md):

- Intent/classification is decided by the model, never by regex routers or
  keyword lists. Deterministic code only does bookkeeping: batching, JSON
  parsing, and validating the model's answer against allowed values.
- Cost guard: ONE DeepSeek call per batch of up to 20 headlines, a fully
  static system prompt first (DeepSeek prefix-cache friendly, no dates or
  variable values in the prefix), bounded max_tokens, a single attempt with
  a hard timeout and NO retries -- a failed gate fails closed (nothing is
  inserted) instead of looping and eating model credit.
- The model picks the owning symbol from a short candidate list built by
  plain substring alias matching, so a counterparty mentioned in a contract
  headline is not mistaken for the disclosing company.
"""

from __future__ import annotations

import json
from typing import Any, Dict, List, Optional, Tuple

import requests

_BATCH_SIZE = 20
_MAX_TOKENS = 1600
_TIMEOUT_SECONDS = 30

_ALLOWED_TYPES = (
    "earnings",
    "dividend",
    "board_decision",
    "capital_change",
    "shareholding_change",
    "material_event",
)
_ALLOWED_SENTIMENTS = ("bullish", "bearish", "neutral")

# Fully static prefix: keep dates, market names and counts OUT of this text
# so DeepSeek prefix cache hits across every batch and every market.
_SYSTEM_PROMPT = (
    "أنت بوابة جودة إفصاحات بورصة. ستصلك قائمة عناوين أخبار مرشحة لأن تكون "
    "إفصاحات شركات مدرجة، ولكل عنوان قائمة رموز مرشحة (رمز واسم شركة). "
    "لكل عنصر قرر بنفسك دون أي قواعد لفظية جاهزة:\n"
    "1) keep: هل هذا إفصاح شركة حقيقي وحديث يستحق النشر؟ ارفض: الأخبار القديمة "
    "المعاد نشرها (يظهر من سنة قديمة في العنوان أو حدث منتهٍ منذ سنوات)، أخبار "
    "حركة السعر والترتيبات والقوائم، التحليلات والتوقعات، أخبار السوق العامة "
    "التي لا تخص شركة بعينها، وأخبار شركات غير مدرجة في هذا السوق.\n"
    "2) symbol: رمز الشركة صاحبة الإفصاح نفسها من القائمة المرشحة فقط، لا "
    "الطرف المقابل في العقد أو الاتفاقية. إن لم تكن صاحبة الإفصاح في القائمة "
    "فاجعل keep=false.\n"
    "3) disclosure_type: واحد من earnings (نتائج مالية فعلية فقط، لا عقد يذكر "
    "الإيرادات)، dividend (توزيع نقدي أو منحة)، board_decision (قرار مجلس أو "
    "جمعية)، capital_change (زيادة أو تخفيض رأس مال وحقوق أولوية)، "
    "shareholding_change (تغير ملكية كبار المساهمين فقط)، material_event (غير ذلك).\n"
    "4) sentiment: bullish أو bearish أو neutral بحسب أثر الخبر على الشركة.\n"
    "5) ai_summary: ملخص عربي مهني من جملتين يذكر الوقائع والأرقام كما في "
    "العنوان فقط، دون اختراع أي رقم أو سبب غير مذكور.\n"
    "أرجع JSON array فقط دون أي نص آخر، عنصراً لكل مدخل بنفس idx، بصيغة: "
    '[{"idx":0,"keep":true,"symbol":"1234","disclosure_type":"material_event",'
    '"sentiment":"neutral","ai_summary":"..."}]'
)


def _parse_model_json(content: str) -> Optional[List[Dict[str, Any]]]:
    """Extract the JSON array from model output without regex."""
    start = content.find("[")
    end = content.rfind("]")
    if start < 0 or end <= start:
        return None
    try:
        parsed = json.loads(content[start : end + 1])
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, list) else None


def gate_disclosures(
    items: List[Dict[str, Any]],
    ds_key: str,
    *,
    post: Any = None,
) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """Run candidate disclosures through the model gate.

    Each item must carry: title, disclosure_date, and candidates -- a list of
    {"symbol", "company_name"} the model may choose the owner from.
    Returns (kept_items, stats). Kept items get symbol/company_name/
    disclosure_type/sentiment/ai_summary overwritten by the model's verdict.
    Fails closed: on any model/parse failure the batch is dropped, never
    retried and never classified by fallback rules.
    """
    stats = {"gated_in": len(items), "kept": 0, "rejected": 0, "gate_failed": 0}
    if not items:
        return [], stats
    if not ds_key:
        stats["gate_failed"] = len(items)
        return [], stats

    poster = post or requests.post
    kept: List[Dict[str, Any]] = []
    for start in range(0, len(items), _BATCH_SIZE):
        batch = items[start : start + _BATCH_SIZE]
        payload = [
            {
                "idx": i,
                "title": it.get("title") or "",
                "date": it.get("disclosure_date") or "",
                "candidates": it.get("candidates") or [],
            }
            for i, it in enumerate(batch)
        ]
        try:
            resp = poster(
                "https://api.deepseek.com/chat/completions",
                headers={
                    "Authorization": f"Bearer {ds_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "deepseek-chat",
                    "messages": [
                        {"role": "system", "content": _SYSTEM_PROMPT},
                        {
                            "role": "user",
                            "content": json.dumps(payload, ensure_ascii=False),
                        },
                    ],
                    "temperature": 0.1,
                    "max_tokens": _MAX_TOKENS,
                },
                timeout=_TIMEOUT_SECONDS,
            )
            if getattr(resp, "status_code", None) != 200:
                stats["gate_failed"] += len(batch)
                continue
            content = resp.json()["choices"][0]["message"]["content"]
        except Exception:
            stats["gate_failed"] += len(batch)
            continue

        verdicts = _parse_model_json(content or "")
        if verdicts is None:
            stats["gate_failed"] += len(batch)
            continue

        by_idx = {
            v.get("idx"): v for v in verdicts if isinstance(v, dict)
        }
        for i, item in enumerate(batch):
            verdict = by_idx.get(i)
            if not verdict or verdict.get("keep") is not True:
                stats["rejected"] += 1
                continue
            candidates = {
                str(c.get("symbol")): c for c in (item.get("candidates") or [])
            }
            symbol = str(verdict.get("symbol") or "")
            if symbol not in candidates:
                stats["rejected"] += 1
                continue
            dtype = verdict.get("disclosure_type")
            sentiment = verdict.get("sentiment")
            summary = str(verdict.get("ai_summary") or "").strip()
            if dtype not in _ALLOWED_TYPES or sentiment not in _ALLOWED_SENTIMENTS or not summary:
                stats["rejected"] += 1
                continue
            item = dict(item)
            item.pop("candidates", None)
            item["symbol"] = symbol
            item["company_name"] = candidates[symbol].get("company_name") or item.get("company_name")
            if candidates[symbol].get("exchange"):
                item.setdefault("metadata", {})["exchange"] = candidates[symbol]["exchange"]
            item["disclosure_type"] = dtype
            item["sentiment"] = sentiment
            item["ai_summary"] = summary
            item["action_type"] = "general"
            kept.append(item)
            stats["kept"] += 1
    return kept, stats
