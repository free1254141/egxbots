import { PGlite } from '@electric-sql/pglite';
import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
const db = new PGlite();
await db.exec(`create role anon; create role authenticated; create role service_role;
create table profiles(id uuid primary key,created_at timestamptz,display_name text,username text);
create table subscription_trials(user_id uuid primary key,started_at timestamptz,expires_at timestamptz);
create table ai_chat_messages(user_id uuid,role text,created_at timestamptz);
create table local_payment_orders(id uuid primary key,user_id text,status text,provider text,amount_egp numeric,plan_id text,created_at timestamptz,payment_reviewed_at timestamptz,reviewed_at timestamptz);
create table payment_entitlement_events(payment_order_id uuid,user_id uuid,activated_at timestamptz);
create table founders_offer_members(user_id uuid);
create table user_activity_events(user_id uuid,event_name text,metadata jsonb,created_at timestamptz);
create table marketing_message_log(user_id uuid,message_type text,status text,sent_at timestamptz);`);
await db.exec(readFileSync(new URL('../../supabase/migrations/20261215082656_trial_growth_funnel.sql',import.meta.url),'utf8'));
const read=async()=> (await db.query('select trial_growth_funnel(90) as data')).rows[0].data;
assert.equal((await read()).funnel.totalSignups,0);
for(let i=1;i<=5;i++) {
 const uid=`00000000-0000-0000-0000-00000000000${i}`;
 await db.query("insert into profiles values($1,now()-interval '30 days','Fixture',null)",[uid]);
 if(i<5) await db.query("insert into subscription_trials values($1,now()-interval '15 days',now()-interval '12 days')",[uid]);
 // Only first user activates during trial; others before, after, assistant, future.
 const offset=i===1?'14 days':i===2?'20 days':'10 days';
 await db.query(`insert into ai_chat_messages values($1,$2,now()-interval '${offset}')`,[uid,i===4?'assistant':'user']);
 if(i!==4) await db.query(`insert into local_payment_orders values($1,$2,'approved','easykash',150,'pro',now()-interval '14 days',now()-interval '${i===3?'1 day':'10 days'}',null)`,[uid,uid]);
}
await db.exec("insert into marketing_message_log values(null,'trial_expiring','failed',now()),(null,'trial_expiring','sent',now())");
let d=await read();
assert.equal(d.funnel.totalTrials,4);assert.equal(d.funnel.activatedTrials,1);assert.equal(d.funnel.convertedTrials,2);assert.equal(d.funnel.paidCount,4);assert.equal(d.funnel.rates.trialToPaidRate,50);assert.equal(d.funnel.maturedTrials,4);assert.equal(d.campaigns[0].sent_count,1);
assert.equal((await db.query("select has_function_privilege('anon','trial_growth_funnel(integer)','execute') as allowed")).rows[0].allowed,false);
assert.equal((await db.query("select has_function_privilege('service_role','trial_growth_funnel(integer)','execute') as allowed")).rows[0].allowed,true);
console.log('PASS: empty cohort, trial-window activation, verified payment window, direct-paid exclusion, mature denominator, sent-only reporting, service-only access');
await db.close();
