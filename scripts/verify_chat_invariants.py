"""
Pre-deploy offline invariant & regression gate for EGX Bots AI Chat and Quant Engine.

Run locally before any commit, push, or Hugging Face deployment:
    python scripts/verify_chat_invariants.py

Checks (zero remote network / DB / LLM / log calls):
1. Python syntax compilation (`py_compile`) for all AI Chat, Quant, Optimizer, and Automation modules.
2. Hugging Face manifest parity (`scripts/sync_to_hf_space.py` `FILES_TO_SYNC` includes every local
   `api.*` module imported by `api/agentic_chat/*.py`, `api/portfolio_or_optimizer.py`, and
   `api/scheduled_automations_worker.py`, plus all files inside `api/agentic_chat/`).
3. Offline deterministic pytest regression suites (Quant, Optimizer/HRP/DCA, Output Guard, Aliases,
   Intraday pacing, Scheduled Automations, Quota, and Telegram handlers).
"""

from __future__ import annotations

import ast
import py_compile
import subprocess
import sys
from pathlib import Path
from typing import Set

ROOT = Path(__file__).resolve().parent.parent

CRITICAL_MODULES = [
    *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "api" / "agentic_chat").glob("*.py")),
    "api/corporate_events_engine.py",
    "api/fair_value_engine.py",
    "api/portfolio_or_optimizer.py",
    "api/scheduled_automations_worker.py",
    "api/artoro_native_push.py",
    "api/saudi_stock_aliases.py",
    "api/gcc_stock_aliases.py",
    "api/stock_aliases.py",
    "api/support_ai_agent.py",
    "api/quant_engine.py" if (ROOT / "api" / "quant_engine.py").exists() else "",
]
CRITICAL_MODULES = [m for m in CRITICAL_MODULES if m]

OFFLINE_TEST_SUITES = [
    "tests/test_manage_user_preferences_and_custom_rules.py",
    "tests/test_sameh_evidence_integrity.py",
    "api/tests/test_image_portfolio_evidence.py",
    "api/tests/test_session_memory.py",
    "api/tests/test_chat_screen_context.py",
    "api/tests/test_replacement_scope.py",
    "api/tests/test_skydive_context_retention.py",
    "api/tests/test_private_session_memory.py",
    "api/tests/test_trial_answer_outcome.py",
    "tests/test_chat_completion_contract.py",
    "api/tests/test_chat_context_budget.py",
    "api/tests/test_chat_jan1_factual_scope.py",
    "api/tests/test_level_evidence.py",
    "api/tests/test_tool_evidence.py",
    "api/tests/test_chat_context_merge.py",
    "api/tests/test_chat_write_fastpath_snapshot_anchor.py",
    "api/tests/test_followup_index_source.py",
    "api/tests/test_chat_portfolio_continuity.py",
    "api/tests/test_portfolio_average_edit_confirmation.py",
    "api/tests/test_portfolio_cash_subcent_and_claim_guard.py",
    "api/tests/test_portfolio_chat_client_message_id.py",
    "api/tests/test_portfolio_compound_transaction.py",
    "api/tests/test_portfolio_update_cash_postgrest_builder.py",
    "api/tests/test_portfolio_rotation_acceptance.py",
    "api/tests/test_chat_dec21_evidence.py",
    "api/tests/test_chat_entity_evidence_dec21.py",
    "api/tests/test_chat_audit_2026_12_13_fixes.py",
    "api/tests/test_support_ai_signals_status.py",
    "api/tests/test_stock_composite_score.py",
    "api/tests/test_deterministic_calc.py",
    "api/tests/test_market_events_2026_12_11.py",
    "api/tests/test_chat_review_2026_12_10_fixes.py",
    "api/tests/test_chat_audit_2026_12_09_fixes.py",
    "api/tests/test_chat_audit_2026_12_08_fixes.py",
    "api/tests/test_structural_root_fixes_2026_12_07.py",
    "api/tests/test_chat_audit_2026_12_06_fixes.py",
    "api/tests/test_quant_debate_stock_tools_2026_12_03.py",
    "api/tests/test_sunday_audit_fixes_2026_11_29.py",
    "api/tests/test_structural_chat_hardening_2026_11_28.py",
    "api/tests/test_structural_chat_hardening_2026_11_27.py",
    "api/tests/test_chat_audit_2026_11_26_fixes.py",
    "api/tests/test_corporate_events_engine.py",
    "api/tests/test_intraday_and_cache_hardening.py",
    "api/tests/test_quant_intelligence_engine.py",
    "api/tests/test_portfolio_or_optimizer.py",
    "api/tests/test_portfolio_fuzz_and_contracts.py",
    "api/tests/test_bcd522ec_audit_fixes.py",
    "api/tests/test_scheduled_automations.py",
    "api/tests/test_scheduled_market_screen.py",
    "api/tests/test_egx_rights_price_context.py",
    "api/tests/test_automation_notification_result.py",
    "tests/test_push_notification_routes.py",
    "tests/test_artoro_native_push.py",
    "api/tests/test_chat_audit_2026_11_22_fixes.py",
    "api/tests/test_quota_and_bonus.py",
    "api/tests/test_telegram_command_isolation.py",
    "api/tests/test_telegram_photo_support.py",
]


def _compile_all() -> None:
    targets = CRITICAL_MODULES + [t for t in OFFLINE_TEST_SUITES if (ROOT / t).exists()]
    for rel in targets:
        py_compile.compile(str(ROOT / rel), doraise=True)
    print(f"[OK] py_compile passed for {len(targets)} Python files.")


def _load_hf_manifest() -> Set[str]:
    ns: dict = {}
    sync_src = (ROOT / "scripts" / "sync_to_hf_space.py").read_text(encoding="utf-8")
    tree = ast.parse(sync_src, filename="scripts/sync_to_hf_space.py")
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and tgt.id == "FILES_TO_SYNC":
                    val = ast.literal_eval(node.value)
                    return {str(x).replace("\\", "/") for x in val}
    raise RuntimeError("Could not locate FILES_TO_SYNC in scripts/sync_to_hf_space.py")


def _check_hf_manifest_imports() -> None:
    manifest = _load_hf_manifest()
    missing: list[str] = []

    for rel in CRITICAL_MODULES:
        if rel not in manifest:
            missing.append(f"MISSING_FROM_MANIFEST: {rel}")

        src = (ROOT / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        for node in ast.walk(tree):
            candidates: list[str] = []
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("api"):
                mod = node.module
                candidates.append(mod)
                for alias in node.names:
                    candidates.append(f"{mod}.{alias.name}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("api"):
                        candidates.append(alias.name)
            for dotted in candidates:
                parts = dotted.split(".")
                py_rel = "/".join(parts) + ".py"
                pkg_rel = "/".join(parts) + "/__init__.py"
                if (ROOT / py_rel).exists() and py_rel not in manifest:
                    missing.append(f"{rel} imports {py_rel} (not in FILES_TO_SYNC)")
                elif (ROOT / pkg_rel).exists() and pkg_rel not in manifest:
                    missing.append(f"{rel} imports {pkg_rel} (not in FILES_TO_SYNC)")

    if missing:
        raise RuntimeError("HF sync manifest gaps detected:\n  - " + "\n  - ".join(sorted(set(missing))))
    print(f"[OK] HF sync manifest covers all {len(CRITICAL_MODULES)} modules and their local api.* imports.")


def _check_architectural_contracts() -> None:
    """Enforce static architectural contracts across backend & frontend so recurring bugs cannot re-enter."""
    import re

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    violations: list[str] = []

    # 1. Sharia Market-Scoping Contract: every is_sharia_compliant() call in agentic_chat/ & fair_value_engine.py MUST pass market=
    sharia_scope_targets = sorted((ROOT / "api" / "agentic_chat").glob("*.py")) + [ROOT / "api" / "fair_value_engine.py"]
    for p in sharia_scope_targets:
        if not p.exists():
            continue
        tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                fn_name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if fn_name == "is_sharia_compliant":
                    has_market_kw = any(kw.arg == "market" for kw in node.keywords)
                    if len(node.args) < 2 and not has_market_kw:
                        violations.append(
                            f"SHARIA_UNSCOPED: {p.relative_to(ROOT).as_posix()}:{node.lineno} calls is_sharia_compliant without market="
                        )

    # 2. EGX_USD_SYMBOLS 3-Way Parity Contract (market_registry == fair_value_engine == web fair-value.ts)
    from api.agentic_chat.market_registry import EGX_USD_SYMBOLS as REG_USD
    fv_py_src = (ROOT / "api" / "fair_value_engine.py").read_text(encoding="utf-8")
    m_py_fb = re.search(r"EGX_USD_SYMBOLS\s*=\s*frozenset\(\{([\s\S]*?)\}\)", fv_py_src)
    fv_py_set = set(re.findall(r'"([A-Z0-9_]+)"', m_py_fb.group(1))) if m_py_fb else set()
    ts_src = (ROOT / "web" / "src" / "lib" / "market" / "fair-value.ts").read_text(encoding="utf-8")
    m_ts_usd = re.search(r"const\s+EGX_USD_SYMBOLS\s*=\s*new\s+Set\(\[([\s\S]*?)\]\)", ts_src)
    ts_usd_set = set(re.findall(r'"([A-Z0-9_]+)"', m_ts_usd.group(1))) if m_ts_usd else set()
    if set(REG_USD) != fv_py_set or set(REG_USD) != ts_usd_set:
        violations.append(
            f"EGX_USD_PARITY_DRIFT: registry={sorted(REG_USD)} py_fallback={sorted(fv_py_set)} ts={sorted(ts_usd_set)}"
        )

    # 3. Canonical Stock Names Integrity Contract (Python + TypeScript parity for 6 previously corrupted EGX names)
    from api.egx_canonical_names import CANONICAL_EGX_STOCK_NAMES
    ts_names_src = (ROOT / "web" / "src" / "lib" / "ai" / "stock-names.ts").read_text(encoding="utf-8")
    canonical_guards = {
        "AIH": ("العربية للاستثمارات القابضة", "العروبة للسمسرة"),
        "ALEX": ("الإسكندرية للأسمنت", "الغزل والنسيج"),
        "DEIN": ("الدلتا للتأمين", "دايس"),
        "GMCI": ("جي إم سي", "شيني"),
        "MATD": ("مرسى مرسى علم", "مرسيليا"),
        "MEPA": ("ميديكال باكجينج", "صناعة الزجاج"),
    }
    for sym, (must_have, must_not) in canonical_guards.items():
        py_ar = (CANONICAL_EGX_STOCK_NAMES.get(sym) or {}).get("name_ar", "")
        if must_have not in py_ar or must_not in py_ar:
            violations.append(f"CANONICAL_NAME_PY_{sym}: invalid name_ar={py_ar!r}")
        m_ts_entry = re.search(rf"^\s*{sym}:\s*\{{([^\n]+)\}}", ts_names_src, re.MULTILINE)
        ts_line = m_ts_entry.group(1) if m_ts_entry else ""
        if must_have not in ts_line or must_not in ts_line:
            violations.append(f"CANONICAL_NAME_TS_{sym}: invalid ts_line={ts_line!r}")

    # 4. Automation Grounding & Synthesis Ceiling Contract
    worker_src = (ROOT / "api" / "scheduled_automations_worker.py").read_text(encoding="utf-8")
    has_dynamic_ceiling = (
        '"max_tokens": dyn_max_tokens' in worker_src
        and "6144 if is_large_portfolio else 4096" in worker_src
    )
    if '"max_tokens": 2800' in worker_src or ('"max_tokens": 4096' not in worker_src and not has_dynamic_ceiling):
        violations.append("AUTOMATION_MAX_TOKENS: expected '>= 4096' or dynamic 4096/6144 max_tokens (no 2800 ceiling)")
    if "domain_facts" not in worker_src:
        violations.append("AUTOMATION_DOMAIN_FACTS: scheduled_automations_worker.py must use domain_facts")
    if re.search(r"verify_and_guard_reply\(\s*[^,]+,\s*\[\s*\]", worker_src):
        violations.append("AUTOMATION_EMPTY_GUARD_PAYLOADS: verify_and_guard_reply called with literal []")

    # 5. Cross-Market EGX vs TASI Symbol Collision Contract (e.g. SAIB must never trigger is_saudi_symbol)
    from api.saudi_stock_aliases import is_saudi_symbol
    egx_collisions = sorted(s for s in (set(CANONICAL_EGX_STOCK_NAMES) | set(REG_USD)) if is_saudi_symbol(s))
    if egx_collisions:
        violations.append(f"EGX_SAUDI_SYMBOL_COLLISION: {egx_collisions}")

    if violations:
        raise RuntimeError("Architectural contract violations detected:\n  - " + "\n  - ".join(violations))
    print("[OK] Architectural contracts passed (Sharia scoping, EGX_USD parity, canonical names, automation grounding, cross-market separation).")


def _run_offline_pytest() -> int:
    missing = [t for t in OFFLINE_TEST_SUITES if not (ROOT / t).is_file()]
    if missing:
        raise RuntimeError("Required offline test suites are missing:\n  - " + "\n  - ".join(missing))
    suites = list(OFFLINE_TEST_SUITES)
    cmd = [sys.executable, "-m", "pytest", *suites, "-q"]
    print(f"[RUN] {' '.join(cmd)}")
    proc = subprocess.run(cmd, cwd=str(ROOT))
    return int(proc.returncode)


def main() -> int:
    _compile_all()
    _check_hf_manifest_imports()
    _check_architectural_contracts()
    rc = _run_offline_pytest()
    if rc == 0:
        print("[PASS] All chat/quant/optimizer/automation offline invariants passed.")
    else:
        print(f"[FAIL] pytest exited with code {rc}.")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
