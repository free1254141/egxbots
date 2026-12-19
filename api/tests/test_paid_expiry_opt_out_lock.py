"""Static SQL contract checks. No SQL is executed or database configured."""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "supabase" / "migrations"
DRAFT_FILE = "20261219191000_marketing_opt_out_account_lock.sql"
BILLING_LOCK_FILES = (
    "20260924113555_easykash_payment_idempotency.sql",
    "20261119131500_subscription_upgrade_safety.sql",
)


def normalized(sql: str) -> str:
    without_line_comments = re.sub(r"--[^\n]*", "", sql)
    return " ".join(without_line_comments.lower().split())


class OptOutAccountLockSQLContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = normalized((MIGRATIONS / DRAFT_FILE).read_text(encoding="utf-8"))

    def test_uses_exact_billing_lock_before_any_preference_write(self):
        lock = "pg_advisory_xact_lock(hashtextextended(p_user_id::text, 0))"
        for migration in BILLING_LOCK_FILES:
            self.assertIn(lock, normalized((MIGRATIONS / migration).read_text(encoding="utf-8")))
        self.assertIn(lock, self.sql.replace("pg_catalog.", ""))
        self.assertLess(self.sql.index("pg_advisory_xact_lock"), self.sql.index("insert into public.marketing_preferences"))
        self.assertLess(self.sql.index("pg_advisory_xact_lock"), self.sql.index("clock_timestamp"))

    def test_preserves_existing_opt_out_fields_upsert_and_email_normalization(self):
        self.assertIn(
            "insert into public.marketing_preferences "
            "(user_id, email, unsubscribed_all, unsubscribed_at, updated_at)",
            self.sql,
        )
        self.assertIn("v_email := pg_catalog.lower(pg_catalog.regexp_replace(p_email,", self.sql)
        self.assertIn("v_email is null or v_email = ''", self.sql)
        self.assertIn("values ( p_user_id, v_email,", self.sql)
        self.assertIn("true, v_now, v_now ) on conflict (user_id) do update", self.sql)
        assigned_columns = re.findall(r"(\w+)\s*=\s*excluded\.\w+", self.sql)
        self.assertEqual(assigned_columns, ["email", "unsubscribed_all", "unsubscribed_at", "updated_at"])

    def test_service_only_and_additive_no_table_or_route_changes(self):
        signature = "public.marketing_opt_out_under_account_lock(uuid, text)"
        self.assertIn("security definer set search_path = pg_catalog, pg_temp", self.sql)
        self.assertIn(f"revoke all on function {signature} from public, anon, authenticated;", self.sql)
        self.assertIn(f"grant execute on function {signature} to service_role;", self.sql)
        self.assertNotIn("alter table", self.sql)
        self.assertNotIn("create policy", self.sql)
        self.assertNotIn("create trigger", self.sql)
        self.assertNotIn("delete from", self.sql)


if __name__ == "__main__":
    unittest.main()

