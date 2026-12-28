import asyncio
import json

from api.agentic_chat.pipeline import _review_tool_free_draft
from api.agentic_chat.prompts import AGENTIC_SYSTEM_PROMPT


def test_primary_prompt_distinguishes_explicit_saved_portfolio_from_other_context():
    assert "نطاق المحفظة المسجّلة" in AGENTIC_SYSTEM_PROMPT
    assert "اسأل سؤالاً واحداً عن المقصود دون فتح المحفظة" in AGENTIC_SYSTEM_PROMPT
    assert "استخدم الرموز التي ذكرها أو بيانات صورته فقط" in AGENTIC_SYSTEM_PROMPT
    assert "دون فتح الحساب المحفوظ لمجرد التحقق من وجوده" in AGENTIC_SYSTEM_PROMPT
    assert "عند طلب تدوير المراكز المسجّلة أو توزيع سيولتها" in AGENTIC_SYSTEM_PROMPT
    assert "optimize_portfolio(use_my_portfolio=True)" in AGENTIC_SYSTEM_PROMPT
    assert "use_my_portfolio=False, capital=..." in AGENTIC_SYSTEM_PROMPT


def test_completion_reviewer_requests_no_saved_account_for_ambiguous_opening():
    class FakeModel:
        status_code = 200
        prompt = ""

        async def post(self, _url, *, headers, json, timeout):
            self.prompt = json["messages"][0]["content"]
            return self

        def json(self):
            return {
                "choices": [
                    {"message": {"content": json.dumps({
                        "requires_tools": False,
                        "requires_rephrase": False,
                        "tool_names": [],
                        "reason": "referent not supplied",
                    })}}
                ]
            }

    client = FakeModel()
    result = asyncio.run(_review_tool_free_draft(
        client, {}, "أبيع إيه وأحتفظ بإيه؟", "تقصد أسهم معينة ولا محفظتك المسجّلة؟",
        ["manage_portfolio", "optimize_portfolio"],
    ))
    assert "follow-up to that user request" in client.prompt
    assert "stock list, an image-only request, or a standalone budget" in client.prompt
    assert "one focused clarification with requires_tools=false" in client.prompt
    assert not result["requires_tools"] and not result["tool_names"]
