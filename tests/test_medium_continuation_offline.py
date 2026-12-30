"""Network-blocked tests of the real continuation/admission/exit functions."""
import copy
from datetime import datetime
from types import SimpleNamespace
from unittest import TestCase, mock, main
from uuid import UUID, uuid5, uuid4
import socket

from api.manual_medium import PLAN_NS, PLAN_SCHEMA, PLAN_KEY_PREFIX
from api.manual_medium_continuation import monitoring_groups, WATCH_STATE_KEY, WATCH_INDEX_KEY
from api.manual_medium_watch_checks import audit_reviewed_watch_phase, ATTEMPT_KEY
from api.manual_medium_activate import validated_live_approval, APPROVAL_SCHEMA, ONGOING_APPROVAL_SCHEMA, _deliver_confirmed_entries
from api.manual_medium_intraday import parse_observation, prepare_observed_admission, compare_same_day_verified_point

APPROVAL=str(uuid4())
PID=str(uuid5(PLAN_NS,f"{APPROVAL}:QATEST"))
TODAY="2026-12-30"
def stamp(t): return datetime.fromisoformat(t)
def approval():
    expiry="2026-12-29T20:00:00+02:00"
    plan={"id":PID,"symbol":"QATEST","exchange":"EGX","kind":"manual_conditional_plan",
        "status":"pending","session":"2026-12-29","entry_trigger":100.,"entry_ceiling":101.,
        "target_price":115.,"stop_loss":94.,"needs_confirmation":True,"source":"manual",
        "expires_at":expiry,"reason_ar":"سبب اختبار للمتابعة المالية","reference_close":100.,
        "reference_session":"2026-12-28","conditions_ar":["تأكيد فني على بيانات الاختبار"],
        "resistance_levels":[],"potential_pct_at_ceiling":round(100*(115/101-1),4)}
    return {"schema_version":PLAN_SCHEMA,"session":"2026-12-29","approval_ref":APPROVAL,
            "status":"approved_pending","display_from":"2026-12-29T04:00:00+02:00","expires_at":expiry,
            "plans":[plan],"close_rules":{PID:[]},"vip_dispatch_at":None}
class DB:
    def __init__(self):
        self.rows={PLAN_KEY_PREFIX+"2026-12-29":{"payload":approval(),"computed_at":"2026-12-29T04:00:00+02:00"}}
        self.writes=[]
    def table(self,name):
        if name!="short_swing_checkpoints": raise AssertionError("unexpected table "+name)
        db=self
        class Query:
            filters=None; limit_n=1000
            def select(self,*a): return self
            def in_(self,k,v): self.filters=list(v);return self
            def eq(self,k,v): self.filters=[v];return self
            def limit(self,n): self.limit_n=n;return self
            def execute(self):
                return SimpleNamespace(data=[{"checkpoint_key":k,**copy.deepcopy(db.rows[k])} for k in self.filters if k in db.rows][:self.limit_n])
        return Query()
    def write(self,client,key,payload,expected):
        old=self.rows.get(key)
        if old != ({k:v for k,v in expected.items() if k!="checkpoint_key"} if expected else None): return None
        saved={"payload":{**copy.deepcopy(payload),"_version":str(uuid4())},"computed_at":"2026-12-30T17:00:00+02:00"}
        self.rows[key]=saved;self.writes.append(key);return copy.deepcopy(saved)
def quote(price,as_of="2026-12-30T10:45:00+02:00"):
    return {"symbol":"QATEST","exchange":"EGX","close":price,"open":100,"high":max(price,100),"low":min(price,100),
            "volume":5000,"observation_provider":"tradingview_quote_cache","update_mode":"delayed_streaming_900",
            "data_delay_seconds":900,"price_as_of_verified":True,"ohlc_verified":True,"price_as_of":as_of}
class Tests(TestCase):
    def setUp(self):
        self.db=DB()
        for name in ("connect","connect_ex"):
            p=mock.patch.object(socket.socket,name,side_effect=AssertionError("network forbidden"));p.start();self.addCleanup(p.stop)
        for name in ("api.manual_medium_continuation.replace_checkpoint","api.manual_medium_watch_checks.replace_checkpoint"):
            p=mock.patch(name,self.db.write);p.start();self.addCleanup(p.stop)
    def plan(self,now="2026-12-30T11:00:00+02:00"):
        return monitoring_groups(self.db,stamp(now))[APPROVAL]["plans"][0]
    def audit(self,price,now="2026-12-30T11:00:00+02:00",as_of="2026-12-30T10:45:00+02:00"):
        return audit_reviewed_watch_phase(self.db,"morning",uuid4(),now=stamp(now),
            quote_fetch=lambda syms,*args: {"QATEST":quote(price,as_of)},persist=True)
    def test_cross_session_stable_identity_and_weekend(self):
        old=copy.deepcopy(self.db.rows)
        self.assertEqual(PID,self.plan()["id"])
        self.assertEqual("2026-12-29",self.plan()["original_session"])
        self.assertEqual(TODAY,self.plan()["session"])
        self.assertEqual(PID,self.plan("2027-01-03T11:00:00+02:00")["id"])
        self.assertEqual(old,self.db.rows)
        monitoring_groups(self.db,stamp("2026-12-30T11:00:00+02:00"),persist_index=True)
        self.assertEqual(["2026-12-29"],self.db.rows[WATCH_INDEX_KEY]["payload"]["sessions"])
        self.assertEqual(PID,self.plan("2027-08-05T11:00:00+02:00")["id"])
        self.assertEqual(old[PLAN_KEY_PREFIX+"2026-12-29"],self.db.rows[PLAN_KEY_PREFIX+"2026-12-29"])
    def test_review_does_not_activate_and_keeps_range(self):
        out=self.audit(100.5);self.assertEqual("in_range_not_activated",out["checks"][0]["reason"])
        state=self.db.rows[WATCH_STATE_KEY+PID]["payload"]
        self.assertEqual("watching",state["status"])
        self.assertEqual("100.5",state["quote"]["price"])
        self.assertFalse(any(k.startswith(ATTEMPT_KEY) for k in self.db.writes))
        self.assertEqual(PID,self.plan()["id"])
    def test_range_receipt_survives_subsequent_outside_price(self):
        first=self.audit(100.5)
        self.assertEqual("in_range_not_activated",first["checks"][0]["reason"])
        second=self.audit(103,now="2026-12-30T12:00:00+02:00",as_of="2026-12-30T11:45:00+02:00")
        self.assertEqual("outside_approved_range",second["checks"][0]["reason"])
        state=self.db.rows[WATCH_STATE_KEY+PID]["payload"]
        self.assertEqual("100.5",state["first_range_evidence"]["price"])
        self.assertEqual("103",state["quote"]["price"])
    def test_pre_entry_stop_invalidates(self):
        out=self.audit(94);self.assertEqual("ended_without_entry",out["checks"][0]["status"])
        self.assertEqual("stop_before_entry",self.db.rows[WATCH_STATE_KEY+PID]["payload"]["reason"])
        self.assertEqual({},monitoring_groups(self.db,stamp("2026-12-31T11:00:00+02:00")))
    def test_terminal_claim_recovery_never_reopens(self):
        monitoring_groups(self.db,stamp("2026-12-30T11:00:00+02:00"),persist_index=True)
        with mock.patch("api.manual_medium_continuation.replace_checkpoint", return_value=None):
            out=self.audit(94)
        self.assertEqual("terminal_receipt_unconfirmed",out["checks"][0]["reason"])
        self.assertEqual("watch_ended_without_entry",self.db.rows[ATTEMPT_KEY+PID]["payload"]["status"])
        recovered=self.audit(100.5)
        self.assertEqual("terminal_receipt_reconciled",recovered["checks"][0]["reason"])
        self.assertEqual("stop_before_entry",self.db.rows[WATCH_STATE_KEY+PID]["payload"]["reason"])
        self.assertEqual({},monitoring_groups(self.db,stamp("2026-12-31T11:00:00+02:00")))
    def test_pre_entry_target_invalidates(self):
        out=self.audit(115);self.assertEqual("target_before_entry",out["checks"][0]["reason"])
        self.assertEqual("ended",self.db.rows[WATCH_STATE_KEY+PID]["payload"]["status"])
    def test_unverified_does_not_end(self):
        out=self.audit(94,as_of="2026-12-29T10:45:00+02:00")
        self.assertEqual("checked_pending",out["checks"][0]["status"])
        self.assertEqual("watching",self.db.rows[WATCH_STATE_KEY+PID]["payload"]["status"])
        self.assertEqual(PID,self.plan()["id"])
    def test_unconfirmed_price_basis_discontinuity_not_a_stop(self):
        out=self.audit(30)
        self.assertEqual("price_basis_review_required",out["checks"][0]["reason"])
        self.assertEqual("watching",self.db.rows[WATCH_STATE_KEY+PID]["payload"]["status"])
    def test_admission_unknown_preserves_no_fabricated_outcome(self):
        self.db.rows[ATTEMPT_KEY+PID]={"payload":{"status":"attempt_claimed"}}
        out=self.audit(94);self.assertEqual("reconcile_existing_attempt_before_review",out["checks"][0]["reason"])
        self.assertNotIn(WATCH_STATE_KEY+PID,self.db.rows)
    def test_close_review_requires_exact_certified_version(self):
        version="2026-12-30T17:00:00+02:00"
        bar={"symbol":"QATEST","exchange":"EGX","date":TODAY,"open":100,"high":101,"low":94,"close":94,"volume":500,"updated_at":version}
        out=audit_reviewed_watch_phase(self.db,"close",uuid4(),now=stamp("2026-12-30T17:30:00+02:00"),
            close_quotes={"QATEST":bar},close_versions={"QATEST":version},persist=True)
        self.assertEqual("stop_before_entry",out["checks"][0]["reason"])
    def test_daily_authority_still_required_and_exact(self):
        group=monitoring_groups(self.db,stamp("2026-12-30T11:00:00+02:00"))[APPROVAL]
        auth={"schema_version":APPROVAL_SCHEMA,"status":"approved","scope":"activate_after_verified_intraday_criteria",
              "session":TODAY,"watch_approval_ref":APPROVAL,"approved_at":"2026-12-30T10:00:00+02:00","approval_id":str(uuid4()),
              "plan_rules":[{"id":PID,"symbol":"QATEST","rules":[{"metric":"adx_14","op":"gte","limit":18}]}]}
        self.assertEqual(PID,validated_live_approval(group["payload"],auth,stamp("2026-12-30T11:00:00+02:00"),continued_plans=group["plans"])[PID]["plan"]["id"])
        for bad in ({"session":"2026-12-29"},{"approved_at":"2026-12-29T10:00:00+02:00"},{"watch_approval_ref":str(uuid4())},
                    {"plan_rules":[{"id":PID,"symbol":"QATEST","rules":[]}]}):
            with self.assertRaises(ValueError):validated_live_approval(group["payload"],{**auth,**bad},stamp("2026-12-30T11:00:00+02:00"),continued_plans=group["plans"])
    def test_ongoing_activation_authority_survives_session_without_backdating(self):
        monitoring_groups(self.db,stamp("2026-12-30T11:00:00+02:00"),persist_index=True)
        current=stamp("2027-08-05T11:00:00+02:00")
        group=monitoring_groups(self.db,current)[APPROVAL]
        auth={"schema_version":ONGOING_APPROVAL_SCHEMA,"status":"approved",
              "scope":"activate_after_verified_intraday_criteria_until_ended","watch_approval_ref":APPROVAL,
              "approved_at":"2026-12-30T18:12:51+02:00","approval_id":str(uuid4()),
              "plan_rules":[{"id":PID,"symbol":"QATEST","rules":[{"metric":"adx_14","op":"gte","limit":18}]}]}
        ready=validated_live_approval(group["payload"],auth,current,continued_plans=group["plans"])
        self.assertEqual("2027-08-05",ready[PID]["plan"]["session"])
        self.assertEqual(stamp(auth["approved_at"]),ready[PID]["approved_at"])
        self.assertTrue(ready[PID]["authority_key"].endswith(APPROVAL))
    def test_observed_entry_requires_all_numeric_proof(self):
        clock=stamp("2026-12-30T11:00:00+02:00")
        row=quote(100.5);point=parse_observation("QATEST",row,TODAY,clock)
        ctx={"approved_from":"2026-12-30T10:00:00+02:00","active_or_in_cooldown":False,"listed_verified":True,
            "historical_liquidity":True,"corporate_action_ok":True,"numeric_rule_source":"bound_to_this_exact_watch_approval",
            "approved_intraday_numeric_rules":[{"metric":"adx_14","op":"gte","limit":18}],
            "market":{"session":TODAY,"available":True,"blocked":False,"observed_at":point.as_of.isoformat()},
            "sector":{"session":TODAY,"available":True,"blocked":False,"observed_at":point.as_of.isoformat()},
            "features":{"as_of":point.as_of.isoformat(),"source":"causal_same_quote_and_daily_history","reference_price":100.5,"values":{"adx_14":20}}}
        self.assertEqual("verified_candidate",prepare_observed_admission(self.plan(),row,clock,ctx)["status"])
        self.assertEqual("pending",prepare_observed_admission(self.plan(),row,clock,{**ctx,"approved_intraday_numeric_rules":[]})["status"])
        self.assertEqual("pending",prepare_observed_admission(self.plan(),row,clock,{**ctx,"features":{**ctx["features"],"values":{"adx_14":12}}})["status"])
    def test_delivery_hook_only_for_confirmed_or_reconciled_entries(self):
        with mock.patch("api.manual_medium_entry_delivery.dispatch_confirmed_manual_medium_entry",return_value={"status":"checked"}) as send:
            states={PID:{"status":"confirmed"},"other":{"status":"already_confirmed"},"pending":{"status":"verified_candidate"}}
            _deliver_confirmed_entries(self.db,states,lambda:stamp("2026-12-30T11:00:00+02:00"))
        self.assertEqual([PID,"other"],[x.args[1] for x in send.call_args_list])
        self.assertNotIn("entry_delivery",states["pending"])
    def test_after_entry_real_later_quote_target_and_stop(self):
        entry=parse_observation("QATEST",quote(100.5),TODAY,stamp("2026-12-30T11:00:00+02:00")).evidence()
        clock=stamp("2026-12-30T12:00:00+02:00")
        for price,reason in ((94,"observed_stop_hit"),(115,"observed_target_hit"),(105,"between_barriers")):
            out=compare_same_day_verified_point(entry,quote(price,"2026-12-30T11:45:00+02:00"),clock,
                published_at="2026-12-30T11:00:01+02:00",target=115,stop=94)
            self.assertEqual(reason,out["reason"])
if __name__=="__main__": main()
