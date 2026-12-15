"""Conversation continuity when an older portfolio image leaves the recent window."""

from api.agentic_chat.pipeline import _select_history_with_image_anchor


def test_older_image_exchange_stays_available_without_treating_it_as_current():
    history = [
        {"role": "user", "content": "📷 صورة مرفقة للتحليل"},
        {"role": "assistant", "content": "الصورة فيها 47 مركزاً؛ هذه قراءة تاريخية"},
    ]
    history += [
        {"role": role, "content": f"turn {i}"}
        for i, role in enumerate((["user", "assistant"] * 6), start=1)
    ]
    selected = _select_history_with_image_anchor(history)
    assert len(selected) == 14
    assert selected[:2] == history[:2]
    assert selected[2:] == history[2:]


def test_latest_image_replaces_older_anchor_and_unrelated_history_stays_small():
    history = ([{"role": "user", "content": "📷 صورة مرفقة للتحليل"},
                {"role": "assistant", "content": "old analysis"}]
               + [{"role": "user", "content": str(i)} for i in range(12)])
    assert _select_history_with_image_anchor(history, has_new_images=True) == history[-6:]
    plain = [{"role": "user", "content": str(i)} for i in range(20)]
    assert _select_history_with_image_anchor(plain) == plain[-6:]


def test_old_image_does_not_expand_prompt_without_bound():
    history = ([{"role": "user", "content": "📷 صورة مرفقة للتحليل"},
                {"role": "assistant", "content": "old analysis"}]
               + [{"role": "user", "content": str(i)} for i in range(20)])
    assert _select_history_with_image_anchor(history) == history[-6:]
