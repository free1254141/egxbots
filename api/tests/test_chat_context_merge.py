"""Multi-turn context: short follow-up must see the previous exchange even
when the client cache lost it (unpersisted turn erased by sync)."""
from unittest.mock import MagicMock, patch
import importlib
router = importlib.import_module("api.agentic_chat.router")

ROWS=[{"role":"user","content":"اعرض محفظتي","created_at":"1"},
      {"role":"assistant","content":"محفظتك...","created_at":"2"},
      {"role":"user","content":"عدل متوسط aalr لـ ١.٨","created_at":"3"},
      {"role":"assistant","content":"✅ تم تعديل متوسط AALR إلى 1.8","created_at":"4"}]

def fake_sb(rows):
    sb=MagicMock()
    q=sb.from_.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value.limit.return_value
    q.execute.return_value.data=list(reversed(rows))
    return sb

def test_followup_context_restored_from_db():
    # client cache lost the AALR exchange; user now says «خاليه ١٠»
    client=[{"role":"user","content":"اعرض محفظتي"},{"role":"assistant","content":"محفظتك..."}]
    with patch.object(router,"_init_supabase",lambda:None), \
         patch("api.stock_ai.supabase",fake_sb(ROWS)):
        merged=router._merge_history_with_persisted("s1","u1",client)
    contents=[m["content"] for m in merged]
    assert "عدل متوسط aalr لـ ١.٨" in contents
    assert contents[-1].startswith("✅ تم تعديل متوسط AALR")

def test_client_only_turn_appended_not_duplicated():
    client=[{"role":"user","content":"عدل متوسط aalr لـ ١.٨"},
            {"role":"user","content":"خاليه ١٠"}]
    with patch.object(router,"_init_supabase",lambda:None), \
         patch("api.stock_ai.supabase",fake_sb(ROWS)):
        merged=router._merge_history_with_persisted("s1","u1",client)
    contents=[m["content"] for m in merged]
    assert contents.count("عدل متوسط aalr لـ ١.٨")==1
    assert contents[-1]=="خاليه ١٠"
