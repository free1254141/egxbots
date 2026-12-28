"""Offline delivery reservation tests; no provider or real database calls."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import api.marketing_lifecycle as ml

class DB:
    def __init__(self): self.rows={}; self.sent=[]; self.fail_claim=False; self.fail_update=False
    def table(self,name): return Query(self,name)
class Query:
    def __init__(self,db,name): self.db=db; self.name=name; self.op='read'; self.value=None
    def select(self,*a,**k): return self
    def eq(self,*a): return self
    def gte(self,*a): return self
    def lt(self,*a): return self
    def limit(self,*a): return self
    def insert(self,value): self.op='insert';self.value=value;return self
    def update(self,value): self.op='update';self.value=value;return self
    def execute(self):
        if self.op=='insert':
            if self.db.fail_claim or self.value['id'] in self.db.rows: raise RuntimeError('claim unavailable')
            self.db.rows[self.value['id']]=self.value.copy()
        if self.op=='update':
            if self.db.fail_update: raise RuntimeError('outcome unavailable')
            next(iter(self.db.rows.values())).update(self.value)
        return SimpleNamespace(data=list(self.db.rows.values()) if self.name=='marketing_message_log' and self.op=='read' else [])

def setup(monkeypatch):
    db=DB();monkeypatch.setattr(ml,'supabase',db);monkeypatch.setattr(ml,'RESEND_API_KEY','test_only_not_a_real_key');monkeypatch.setattr(ml,'_trial_already_paid',lambda uid:False);monkeypatch.setattr(ml,'get_daily_sent_count',lambda:0);monkeypatch.setattr(ml,'_build_email_html',lambda *args:'fixture')
    def send(*args):
        assert next(iter(db.rows.values()))['status']=='pending'
        assert args[3]['idempotency_key'].startswith('trial/')
        db.sent.append(args);return True
    monkeypatch.setattr(ml,'send_resend_email',send)
    return db

def deliver():
    trial={'user_id':'fixture','started_at':datetime.now(timezone.utc).isoformat(),'expires_at':(datetime.now(timezone.utc)+timedelta(days=2)).replace(microsecond=0).isoformat()}
    return ml._dispatch_trial_email(trial,'trial_welcome','fixture@example.invalid','subject','hello',[],'open','https://example.invalid')

def test_claim_precedes_send_and_retries_do_not_duplicate(monkeypatch):
    db=setup(monkeypatch);assert deliver();assert not deliver();assert len(db.sent)==1

def test_claim_failure_sends_nothing(monkeypatch):
    db=setup(monkeypatch);db.fail_claim=True;assert not deliver();assert not db.sent

def test_missing_key_never_reserves_or_sends(monkeypatch):
    db=setup(monkeypatch);monkeypatch.setattr(ml,'RESEND_API_KEY','');assert not deliver();assert not db.rows;assert not db.sent

def test_unrecorded_provider_success_remains_reserved(monkeypatch):
    db=setup(monkeypatch);db.fail_update=True;assert deliver();assert not deliver();assert len(db.sent)==1

def test_paid_and_daily_cap_skip(monkeypatch):
    db=setup(monkeypatch);monkeypatch.setattr(ml,'_trial_already_paid',lambda uid:True);assert not deliver();assert not db.sent
    monkeypatch.setattr(ml,'_trial_already_paid',lambda uid:False);monkeypatch.setattr(ml,'get_daily_sent_count',lambda:ml.MARKETING_DAILY_EMAIL_CAP);assert not deliver();assert not db.sent
