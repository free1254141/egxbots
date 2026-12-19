-- Read-only retrospective proxy; report aggregate Cairo signup cohorts only.
-- Uses account + session + stable same-turn persistence reference, not chat content.
-- $1 = fixed snapshot time (timestamptz), $2 = cohort horizon (days, clamped 1..90).
-- Separates persistence from browser-reported visibility; neither proves reading or usefulness.
WITH bounds AS (
  SELECT $1::timestamptz AS snapshot, greatest(1, least(coalesce($2::int, 90), 90)) AS days
), trials AS (
  SELECT p.id AS user_id, date_trunc('month', p.created_at AT TIME ZONE 'Africa/Cairo') AS cohort,
         t.started_at, t.expires_at, b.snapshot
  FROM bounds b
  JOIN public.profiles p ON p.created_at BETWEEN b.snapshot - make_interval(days => b.days) AND b.snapshot
  JOIN public.subscription_trials t ON t.user_id = p.id
  WHERE t.started_at >= p.created_at AND t.started_at <= b.snapshot AND t.expires_at > t.started_at
), stages AS (
  SELECT t.cohort, t.expires_at <= t.snapshot AS expired,
    EXISTS (
      SELECT 1 FROM public.ai_chat_messages q
      WHERE q.user_id = t.user_id AND q.role = 'user'
        AND q.created_at >= t.started_at AND q.created_at < t.expires_at AND q.created_at <= t.snapshot
    ) AS asked,
    EXISTS (
      SELECT 1 FROM public.ai_chat_messages q
      JOIN public.ai_chat_messages a ON a.user_id = q.user_id AND a.session_id = q.session_id
        AND a.role = 'assistant' AND a.created_at >= q.created_at
        AND a.metadata->>'chat_source' = 'web_chat'
        AND a.metadata->>'feedback_ref' = q.metadata->>'feedback_ref'
      WHERE q.user_id = t.user_id AND q.role = 'user'
        AND q.metadata->>'chat_source' = 'web_chat'
        AND nullif(q.metadata->>'feedback_ref', '') IS NOT NULL
        AND q.created_at >= t.started_at AND q.created_at <= t.snapshot
        AND a.created_at < t.expires_at AND a.created_at <= t.snapshot
    ) AS persisted_web_reply,
    EXISTS (
      SELECT 1 FROM public.user_activity_events e
      WHERE e.user_id = t.user_id AND e.event_name = 'feature_use' AND e.path = '/chat'
        AND e.metadata @> '{"feature":"trial_journey","action":"first_reply_visible","version":1}'::jsonb
        AND e.created_at >= t.started_at AND e.created_at < t.expires_at AND e.created_at <= t.snapshot
    ) AS reported_visible_web_reply
  FROM trials t
)
SELECT CASE WHEN grouping(cohort) = 1 THEN 'TOTAL' ELSE to_char(cohort, 'YYYY-MM') END AS signup_month,
       count(*)::int AS trials,
       count(*) FILTER (WHERE expired)::int AS expired_trials,
       count(*) FILTER (WHERE asked)::int AS trials_with_recorded_question,
       count(*) FILTER (WHERE persisted_web_reply)::int AS trials_with_paired_persisted_web_reply,
       count(*) FILTER (WHERE reported_visible_web_reply)::int AS trials_with_reported_visible_web_reply,
       count(*) FILTER (WHERE asked AND NOT persisted_web_reply)::int AS questions_without_confirmed_web_reply
FROM stages
GROUP BY ROLLUP(cohort)
ORDER BY signup_month;
