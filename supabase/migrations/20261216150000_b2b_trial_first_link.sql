-- Start a B2B trial when its Telegram group is first linked.
-- The trigger also covers trial licenses created before this change.
CREATE OR REPLACE FUNCTION public.start_b2b_trial_on_first_link()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = public, pg_temp
AS $$
BEGIN
  IF NEW.order_id LIKE 'B2B-TRIAL-%'
     AND NEW.telegram_chat_id IS NOT NULL
     AND OLD.telegram_chat_id IS NULL THEN
    NEW.starts_at := NOW();
    NEW.expires_at := NEW.starts_at + INTERVAL '3 days';
  END IF;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS b2b_trial_first_link ON public.b2b_group_licenses;
CREATE TRIGGER b2b_trial_first_link
BEFORE UPDATE OF telegram_chat_id ON public.b2b_group_licenses
FOR EACH ROW
EXECUTE FUNCTION public.start_b2b_trial_on_first_link();
