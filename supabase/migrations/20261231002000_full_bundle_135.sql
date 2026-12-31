-- Regular EGX bundle only. Historical orders and grandfathered rates stay unchanged.
do $update_bundle$
begin
  perform 1 from public.local_billing_settings where id = 1 and
    (pro_price_egp, founders_regular_price_egp, pro_6m_price_egp, pro_1y_price_egp)
    in ((150,150,750,1350),(135,135,675,1215))
    and not discount_enabled and founders_price_egp = 100
    and (not founders_offer_enabled or founders_offer_ends_at < now()) for update;
  if not found then raise exception 'Unexpected Pro settings or active offer'; end if;
  perform 1 from public.pricing_plans where id = 'pro' and price_monthly_cents in (15000,13500) for update;
  if not found then raise exception 'Unexpected Pro catalog entry'; end if;
  update public.local_billing_settings set pro_price_egp=135, founders_regular_price_egp=135,
    pro_6m_price_egp=675, pro_1y_price_egp=1215, updated_at=now() where id=1 and pro_price_egp=150;
  update public.pricing_plans set price_monthly_cents=13500, updated_at=now()
    where id='pro' and price_monthly_cents=15000;
end $update_bundle$;
