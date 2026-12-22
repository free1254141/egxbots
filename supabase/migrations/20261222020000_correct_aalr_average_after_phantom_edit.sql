-- Documented correction (live test 2026-12-22): a tool-free chat draft
-- claimed the AALR average had been edited 15.0 -> 10.0 without calling
-- manage_portfolio, so the stored average stayed 15.0. The following
-- add of 5 @ 11 then averaged from 15.0, storing 14.8095 on 105 shares
-- instead of 10.0476. After the later sells of 5 + 5, the position is
-- 95 shares; the intended average throughout is 10.0476.
-- Guarded to the exact affected row so it is a no-op anywhere else.
with affected as (
  update public.positions
     set entry_price = 10.0476
   where symbol = 'AALR'
     and status = 'open'
     and quantity = 95
     and entry_price = 14.8095
  returning id, user_id
)
insert into public.position_events (position_id, user_id, event_type, payload)
select id, user_id, 'portfolio_update',
       jsonb_build_object(
         'source', 'correction_phantom_average_edit_20261222',
         'symbol', 'AALR',
         'quantity', 95,
         'old_avg_price', 14.8095,
         'new_avg_price', 10.0476,
         'reason', 'chat claimed average edit 15->10 without executing it; add 5@11 averaged from 15'
       )
  from affected;
