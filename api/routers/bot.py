from fastapi import APIRouter, HTTPException
from typing import Dict, Any, List, Optional
from pydantic import BaseModel
import json
import os
from pathlib import Path
from datetime import datetime

from api.live_bot import bot_manager
from api import stock_ai
from api.stock_ai import get_cached_tickers, _supabase_read_with_retry, _init_supabase

router = APIRouter(tags=["AI_BOT"])

def safe_float(val):
    if val is None:
        return 0.0
    try:
        return float(val)
    except (ValueError, TypeError):
        return 0.0


class BotConfigUpdate(BaseModel):
    coins: Optional[List[str]] = None
    king_threshold: Optional[float] = None
    council_threshold: Optional[float] = None
    max_notional_usd: Optional[float] = None
    pct_cash_per_trade: Optional[float] = None
    bars_limit: Optional[int] = None
    poll_seconds: Optional[int] = None
    timeframe: Optional[str] = None
    use_council: Optional[bool] = None
    data_source: Optional[str] = None
    enable_sells: Optional[bool] = None
    target_pct: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    hold_max_bars: Optional[int] = None
    use_trailing: Optional[bool] = None
    trail_be_pct: Optional[float] = None
    trail_lock_trigger_pct: Optional[float] = None
    trail_lock_pct: Optional[float] = None
    save_to_supabase: Optional[bool] = None
    king_model_path: Optional[str] = None
    council_model_path: Optional[str] = None
    max_open_positions: Optional[int] = None
    name: Optional[str] = None
    execution_mode: Optional[str] = None
    trading_mode: Optional[str] = None
    use_auto_tune: Optional[bool] = None
    status: Optional[str] = None
    cornix_webhook_url: Optional[str] = None
    cornix_uuid: Optional[str] = None
    cornix_secret: Optional[str] = None
    telegram_chat_id: Optional[int] = None
    telegram_token: Optional[str] = None
    virtual_cash: Optional[float] = None
    use_schedule: Optional[bool] = None
    schedule_start_time: Optional[str] = None
    schedule_end_time: Optional[str] = None
    schedule_timezone: Optional[str] = None
    schedule_days: Optional[List[int]] = None
    use_atr_exits: Optional[bool] = None
    use_adaptive_exits: Optional[bool] = None
    use_adaptive_model_selector: Optional[bool] = None
    adaptive_model_pool: Optional[List[str]] = None
    adaptive_min_confidence: Optional[float] = None
    atr_sl_multiplier: Optional[float] = None
    atr_tp_multiplier: Optional[float] = None
    atr_period: Optional[int] = None
    exit_mode: Optional[str] = None
    use_smart_exit: Optional[bool] = None
    smart_exit_rsi_threshold: Optional[float] = None
    smart_exit_volume_spike: Optional[float] = None
    use_market_regime: Optional[bool] = None
    regime_adx_threshold: Optional[float] = None
    use_rsi_divergence: Optional[bool] = None
    use_correlation_guard: Optional[bool] = None
    max_correlation: Optional[float] = None

def get_bot_or_404(bot_id: str):
    """Retrieve an existing bot or raise 404. Never auto-creates."""
    bot = bot_manager.get_bot(bot_id)
    if not bot:
        raise HTTPException(status_code=404, detail=f"Bot {bot_id} not found")
    return bot

def get_or_create_bot(bot_id: str, user_id: str = None):
    bot = bot_manager.get_bot(bot_id)
    if not bot:
        # Prevent blind auto-creation on polling endpoints unless it's an explicit action or primary
        if bot_id != "primary" and len(bot_id) >= 10:
            print(f"Auto-creating bot: {bot_id}")
            bot = bot_manager.create_bot(bot_id, name=f"Bot {bot_id[:6]}", user_id=user_id)
            # User defaults
            bot.config.execution_mode = "VIRTUAL"
            bot.config.save_to_supabase = False
            bot.config.save_trades_to_supabase = True
            bot_manager.save_bots()
        else:
            raise HTTPException(status_code=404, detail=f"Bot {bot_id} not found")
    return bot

@router.get("/list")
def list_bots(user_id: Optional[str] = None, subscribed_only: bool = False):
    import json
    from pathlib import Path
    bots = []
    logs_dir = Path("logs")
    
    # Fetch subscriptions if user_id is provided
    subscriptions = {}
    if user_id:
        try:
            _init_supabase()
            if stock_ai.supabase:
                res = stock_ai.supabase.table("bot_subscriptions").select("*").eq("user_id", user_id).execute()
                subscriptions = {r["bot_id"]: r for r in (res.data or [])}
        except Exception as e:
            print(f"Error fetching bot subscriptions for user {user_id}: {e}")
            
    for bid, bot in bot_manager._bots.items():
        # Check subscription info
        is_subscribed = bid in subscriptions
        sub_chat_id = subscriptions[bid].get("telegram_chat_id") if is_subscribed else None
        sub_notifications = subscriptions[bid].get("notifications_enabled", True) if is_subscribed else True
        sub_target = subscriptions[bid].get("target_pct") if is_subscribed else None
        sub_stop = subscriptions[bid].get("stop_loss_pct") if is_subscribed else None
        sub_max_positions = subscriptions[bid].get("max_open_positions") if is_subscribed else None
        sub_cash = subscriptions[bid].get("pct_cash_per_trade") if is_subscribed else None
        
        # Filter if requested
        if subscribed_only and not is_subscribed:
            continue
            
        # Gather basic stats
        total_pnl = 0.0
        win_rate = 0.0
        trades_count = 0
        active_positions_count = len(bot._pos_state) if hasattr(bot, "_pos_state") else 0
        
        perf_file = logs_dir / f"{bid}_performance.json"
        if perf_file.exists():
            try:
                with open(perf_file, "r") as f:
                    perf_data = json.load(f)
                    total_pnl = perf_data.get("total_pnl", 0.0)
                    win_rate = perf_data.get("win_rate", 0.0)
                    trades_count = perf_data.get("trades_count", 0)
            except Exception:
                pass

        bots.append({
            "bot_id": bid,
            "name": bot.config.name,
            "status": "running" if bot.is_running else "stopped",
            "user_id": bot.config.user_id,
            "poll_seconds": bot.config.poll_seconds,
            "max_open_positions": bot.config.max_open_positions,
            "active_positions_count": active_positions_count,
            "total_pnl": total_pnl,
            "win_rate": win_rate,
            "trades_count": trades_count,
            "is_subscribed": is_subscribed,
            "subscription_telegram_chat_id": sub_chat_id,
            "subscription_notifications_enabled": sub_notifications,
            "subscription_target_pct": sub_target,
            "subscription_stop_loss_pct": sub_stop,
            "subscription_max_open_positions": sub_max_positions,
            "subscription_pct_cash_per_trade": sub_cash,
            "started_at": bot._started_at,
            "timeframe": getattr(bot.config, "timeframe", "1Hour"),
            "target_pct": getattr(bot.config, "target_pct", 0.10),
            "stop_loss_pct": getattr(bot.config, "stop_loss_pct", 0.035),
            "use_council": getattr(bot.config, "use_council", True),
            "council_threshold": getattr(bot.config, "council_threshold", 0.25),
            "king_threshold": getattr(bot.config, "king_threshold", 0.85),
            "king_model_path": getattr(bot.config, "king_model_path", "api/models/KING_CRYPTO.pkl"),
            "council_model_path": getattr(bot.config, "council_model_path", "api/models/COUNCIL_CRYPTO.pkl"),
            "trading_mode": getattr(bot.config, "trading_mode", "aggressive"),
            "use_schedule": getattr(bot.config, "use_schedule", False),
            "schedule_start_time": getattr(bot.config, "schedule_start_time", "10:00"),
            "schedule_end_time": getattr(bot.config, "schedule_end_time", "14:30"),
            "schedule_timezone": getattr(bot.config, "schedule_timezone", "Africa/Cairo"),
            "schedule_days": getattr(bot.config, "schedule_days", [0, 1, 2, 3, 4, 5, 6]),
        })
    return {"bots": bots}

class SubscribeRequest(BaseModel):
    bot_id: str
    user_id: str
    telegram_chat_id: Optional[str] = None
    service_type: Optional[str] = "ai_bot"  # ai_bot | stock_score | historical_similarity | technical_scanner

class UnsubscribeRequest(BaseModel):
    bot_id: str
    user_id: str
    service_type: Optional[str] = "ai_bot"

class SubscriptionUpdateRequest(BaseModel):
    bot_id: str
    user_id: str
    telegram_chat_id: Optional[str] = None
    notifications_enabled: Optional[bool] = None
    target_pct: Optional[float] = None
    stop_loss_pct: Optional[float] = None
    max_open_positions: Optional[int] = None
    pct_cash_per_trade: Optional[float] = None
    service_type: Optional[str] = "ai_bot"

@router.post("/subscribe")
def subscribe_to_bot(req: SubscribeRequest):
    try:
        _init_supabase()
        if not stock_ai.supabase:
            raise HTTPException(status_code=500, detail="Supabase client not initialized")
            
        # Check SaaS subscription (Pro status)
        is_pro = False
        try:
            saas_res = stock_ai.supabase.table("subscriptions").select("plan_id, status").eq("user_id", req.user_id).execute()
            if saas_res.data:
                sub = saas_res.data[0]
                plan_id = str(sub.get("plan_id", "")).lower()
                status = str(sub.get("status", "")).lower()
                if plan_id == "pro" and status in ("active", "trialing"):
                    is_pro = True
        except Exception as e:
            print(f"Error checking SaaS subscription for user {req.user_id}: {e}")

        # 1. Enforce max 2 active subscriptions per user ONLY for Free users
        if not is_pro:
            subs_res = stock_ai.supabase.table("bot_subscriptions").select("id").eq("user_id", req.user_id).execute()
            if len(subs_res.data or []) >= 2:
                raise HTTPException(
                    status_code=400,
                    detail="لقد وصلت للحد الأقصى للاشتراك في البوتات (2 بوت بحد أقصى في الخطة المجانية). يرجى الترقية إلى الخطة الاحترافية (Pro) للحصول على بوتات غير محدودة."
                )
            
        # 2. Insert subscription
        payload = {
            "user_id": req.user_id,
            "bot_id": req.bot_id,
            "service_type": req.service_type or "ai_bot",
            "notifications_enabled": True
        }
        if req.telegram_chat_id:
            payload["telegram_chat_id"] = req.telegram_chat_id
        else:
            try:
                profile_res = (
                    stock_ai.supabase.table("profiles")
                    .select("telegram_chat_id")
                    .eq("id", req.user_id)
                    .maybe_single()
                    .execute()
                )
                profile_chat_id = (profile_res.data or {}).get("telegram_chat_id")
                if profile_chat_id:
                    payload["telegram_chat_id"] = profile_chat_id
            except Exception as e:
                print(f"Error fetching profile telegram_chat_id for subscription: {e}")

        res = stock_ai.supabase.table("bot_subscriptions").insert(payload).execute()
        return {"status": "subscribed", "data": res.data[0] if res.data else {}}
    except HTTPException:
        raise
    except Exception as e:
        err_msg = str(e)
        if "duplicate key" in err_msg.lower():
            raise HTTPException(status_code=400, detail="أنت مشترك بالفعل في هذا البوت.")
        raise HTTPException(status_code=400, detail=err_msg)

@router.post("/unsubscribe")
def unsubscribe_from_bot(req: UnsubscribeRequest):
    try:
        _init_supabase()
        if not stock_ai.supabase:
            raise HTTPException(status_code=500, detail="Supabase client not initialized")
            
        q = stock_ai.supabase.table("bot_subscriptions").delete().eq("user_id", req.user_id).eq("bot_id", req.bot_id)
        if req.service_type:
            q = q.eq("service_type", req.service_type)
        res = q.execute()
        return {"status": "unsubscribed"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/subscription/update")
def update_subscription(req: SubscriptionUpdateRequest):
    try:
        _init_supabase()
        if not stock_ai.supabase:
            raise HTTPException(status_code=500, detail="Supabase client not initialized")
            
        updates = {}
        if req.telegram_chat_id is not None:
            updates["telegram_chat_id"] = req.telegram_chat_id
        if req.notifications_enabled is not None:
            updates["notifications_enabled"] = req.notifications_enabled
        if req.target_pct is not None:
            updates["target_pct"] = req.target_pct
        if req.stop_loss_pct is not None:
            updates["stop_loss_pct"] = req.stop_loss_pct
        if req.max_open_positions is not None:
            updates["max_open_positions"] = req.max_open_positions
        if req.pct_cash_per_trade is not None:
            updates["pct_cash_per_trade"] = req.pct_cash_per_trade
            
        if not updates:
            return {"status": "no_change"}
            
        q = stock_ai.supabase.table("bot_subscriptions").update(updates).eq("user_id", req.user_id).eq("bot_id", req.bot_id)
        if req.service_type:
            q = q.eq("service_type", req.service_type)
        res = q.execute()
        return {"status": "updated", "data": res.data[0] if res.data else {}}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

class BotCreateRequest(BaseModel):
    bot_id: str
    name: str
    user_id: str

@router.post("/create")
def create_new_bot(req: BotCreateRequest):
    # Check limits
    max_bots = 4
    try:
        admin_config_path = Path("admin_config.json")
        if admin_config_path.exists():
            with open(admin_config_path, "r") as f:
                admin_config = json.load(f)
                max_bots = admin_config.get("maxBotsPerUser", 4)
    except Exception as e:
        print(f"Error reading admin_config.json: {e}")
            
    # Count user bots
    user_bots_count = sum(1 for b in bot_manager._bots.values() if getattr(b.config, "user_id", None) == req.user_id)
    if user_bots_count >= max_bots:
        raise HTTPException(status_code=400, detail=f"لقد وصلت للحد الأقصى لعدد البوتات المسموح به ({max_bots})")
        
    try:
        bot = bot_manager.create_bot(bot_id=req.bot_id, name=req.name, user_id=req.user_id)
        bot.config.execution_mode = "VIRTUAL"
        bot.config.save_to_supabase = False
        bot.config.save_trades_to_supabase = True
        bot_manager.save_bots()
        return {"status": "created", "bot_id": req.bot_id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/start")
def start_bot(bot_id: str = "primary", user_id: str = None):
    try:
        bot = get_or_create_bot(bot_id, user_id=user_id)
        bot.start()
        bot.config.status = "running"
        bot_manager.save_bots()
        return {"status": "started", "bot_id": bot_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

def save_live_bot_history_to_backtest(bot):
    """
    Saves the live bot trade history to the backtests table.
    """
    try:
        from api.stock_ai import _init_supabase
        _init_supabase()
        if not stock_ai.supabase:
            print("Supabase client is not available. Cannot save bot history to backtests.")
            return

        # Fetch all trades for this bot from database
        try:
            res = stock_ai.supabase.table("bot_trades").select("*").eq("bot_id", bot.bot_id).order("timestamp", asc=True).execute()
            db_trades = res.data if (res and res.data) else []
        except Exception as e:
            print(f"Error fetching trades from database: {e}")
            db_trades = []

        # Fallback to in-memory trades
        if not db_trades:
            # get_safe_trades returns a list
            db_trades = list(bot.get_safe_trades(100))

        if not db_trades:
            print(f"No trade data found for bot {bot.bot_id}. Skipping backtest saving.")
            return

        # Sort trades chronologically
        db_trades = sorted(db_trades, key=lambda x: x.get("timestamp", ""))

        # Pair BUY and SELL signals
        paired_trades = []
        open_buys = {}
        for t in db_trades:
            sym = t.get("symbol")
            action = t.get("action", "").upper()
            price_val = t.get("price")
            price = float(price_val) if price_val is not None else 0.0
            timestamp = t.get("timestamp", "")
            
            if action == "BUY":
                if sym not in open_buys:
                    open_buys[sym] = []
                open_buys[sym].append(t)
            elif action == "SELL":
                if sym in open_buys and open_buys[sym]:
                    buy_t = open_buys[sym].pop(0)
                    buy_price_val = buy_t.get("price")
                    buy_price = float(buy_price_val) if buy_price_val is not None else price
                    sell_price = price
                    pnl_val = t.get("pnl")
                    pnl = float(pnl_val) if pnl_val is not None else 0.0
                    pnl_pct = 0.0
                    if buy_price > 0:
                        pnl_pct = (sell_price - buy_price) / buy_price
                    
                    result = "TIME EXIT"
                    target_pct = float(getattr(bot.config, "target_pct", 0.10) or 0.10)
                    stop_loss_pct = float(getattr(bot.config, "stop_loss_pct", 0.035) or 0.035)
                    
                    if pnl_pct >= target_pct - 0.005:
                        result = "TARGET HIT 🎯"
                    elif pnl_pct <= -stop_loss_pct + 0.005:
                        result = "STOP LOSS ❌"
                        
                    paired = {
                        "date": timestamp[:10] if timestamp else "",
                        "Entry_Date": buy_t.get("timestamp", "")[:10],
                        "Exit_Date": timestamp[:10] if timestamp else "",
                        "entry": buy_price,
                        "exit": sell_price,
                        "pnl_pct": pnl_pct,
                        "result": result,
                        "status": "Accepted",
                        "symbol": sym,
                        "Profit_Cash": pnl,
                        "Radar_Score": float(buy_t.get("king_conf") or 0.0),
                        "Validator_Score": float(buy_t.get("council_conf") or 0.0),
                    }
                    paired_trades.append(paired)

        if not paired_trades:
            print(f"No completed paired trades for bot {bot.bot_id}. Skipping backtest saving.")
            return

        total_trades = len(paired_trades)
        wins = sum(1 for t in paired_trades if t["pnl_pct"] > 0)
        win_rate = (wins / total_trades) * 100.0 if total_trades > 0 else 0.0
        # FIX: pnl_pct is already in percentage (0.08 = 8%), don't multiply by 100 again
        net_profit = sum(t["pnl_pct"] for t in paired_trades)
        avg_return = sum(t["pnl_pct"] for t in paired_trades) / total_trades if total_trades > 0 else 0.0

        model_name = getattr(bot.config, "king_model_path", "KING.pkl").split("/")[-1]
        exchange = "CRYPTO" if "CRYPTO" in model_name.upper() else "EGX"

        start_date = db_trades[0].get("timestamp", "")[:10]
        end_date = db_trades[-1].get("timestamp", "")[:10]

        insert_payload = {
            "model_name": model_name,
            "exchange": exchange,
            "council_model": getattr(bot.config, "council_model_path", "").split("/")[-1] if getattr(bot.config, "council_model_path", None) else None,
            "start_date": start_date,
            "end_date": end_date,
            "total_trades": total_trades,
            "win_rate": win_rate,
            "net_profit": net_profit,
            "avg_return_per_trade": avg_return,
            "trades_log": paired_trades,
            "status": "completed",
            "status_msg": "Live Bot Run",
            "is_public": True,
            "meta_threshold": getattr(bot.config, "king_threshold", 0.85),
            "council_threshold": getattr(bot.config, "council_threshold", 0.25),
            "target_pct": getattr(bot.config, "target_pct", 0.10),
            "stop_loss_pct": getattr(bot.config, "stop_loss_pct", 0.035),
            "capital": getattr(bot.config, "virtual_cash", 10000.0)
        }

        # Insert to database
        stock_ai.supabase.table("backtests").insert(insert_payload).execute()
        print(f"Successfully saved live bot run history to backtests for bot {bot.bot_id}", flush=True)

        # Fallback local copy
        try:
            import datetime as pydt
            from pathlib import Path
            project_root = Path(__file__).parent.parent
            local_dir = project_root / "backtests_local"
            local_dir.mkdir(exist_ok=True)
            fname = local_dir / f"live_bot_{bot.bot_id}_{pydt.datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.json"
            import json
            with open(fname, "w", encoding="utf-8") as fh:
                json.dump({"bot_id": bot.bot_id, "result": insert_payload, "saved_at": pydt.datetime.utcnow().isoformat()}, fh, ensure_ascii=False, indent=2)
        except Exception as e2:
            print(f"Failed to save fallback backtest result locally: {e2}")

    except Exception as e:
        print(f"Error in save_live_bot_history_to_backtest: {e}", flush=True)

@router.post("/stop")
def stop_bot(bot_id: str = "primary"):
    try:
        bot = get_bot_or_404(bot_id)
        # Gather trade history and save to backtests table
        save_live_bot_history_to_backtest(bot)
        
        bot.stop()
        bot.config.status = "stopped"
        bot_manager.save_bots()
        return {"status": "stopping", "bot_id": bot_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/clear_logs")
def clear_bot_logs(bot_id: str = "primary"):
    try:
        bot = get_bot_or_404(bot_id)
        bot.clear_logs()
        return {"status": "cleared", "bot_id": bot_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/reset_data")
def reset_bot_data(bot_id: str = "primary"):
    try:
        bot = get_bot_or_404(bot_id)
        bot.reset_all_data()
        return {"status": "success", "message": "All bot results and history cleared", "bot_id": bot_id}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/clean_dust")
def clean_bot_dust(bot_id: str = "primary"):
    try:
        bot = get_bot_or_404(bot_id)
        count = bot.clean_dust()
        return {"status": "success", "cleaned_count": count}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/test_notification")
def send_test_notification(notify_type: str, bot_id: str = "primary"):
    """Trigger a mock notification for testing purposes."""
    try:
        bot = get_bot_or_404(bot_id)
        
        ok, msg = bot.send_test_notification(notify_type)
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
            
        return {"status": "sent", "detail": msg}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/status")
def get_bot_status(bot_id: str = "primary"):
    try:
        bot = get_bot_or_404(bot_id)
        return bot.get_status()
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print(f"Error in get_bot_status: {e}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/config")
def get_bot_config(bot_id: str = "primary"):
    try:
        bot = get_or_create_bot(bot_id)
        from dataclasses import asdict
        return asdict(bot.config)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/config")
def update_bot_config(config: BotConfigUpdate, bot_id: str = "primary"):
    try:
        bot = get_or_create_bot(bot_id)
        
        updates = config.dict(exclude_unset=True)
        # Avoid charmap encoding errors on Windows when printing emojis
        try:
            print(f"DEBUG: Received config update for {bot_id}: {updates}")
        except UnicodeEncodeError:
            print(f"DEBUG: Received config update for {bot_id} (emojis simplified)")
        bot.update_config(updates)
        bot_manager.save_bots()
        status = bot.get_status()
        return {"status": "updated", "config": status["config"]}
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print(f"Error in update_bot_config: {e}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

class CornixWebhookPayload(BaseModel):
    action: str
    symbol: str
    price: float
    amount: Optional[float] = 0.0
    pnl: Optional[float] = 0.0

@router.post("/cornix_webhook")
async def cornix_webhook(payload: CornixWebhookPayload, bot_id: str = "primary"):
    """Webhook endpoint for Cornix updates."""
    try:
        bot = bot_manager.get_bot(bot_id)
        if not bot:
            raise HTTPException(status_code=404, detail=f"Bot {bot_id} not found")
        
        # Process event in background or synchronously depending on complexity
        # For now, synchronous is fine for internal state updates
        bot.handle_cornix_event(payload.dict())
        return {"ok": True}
    except Exception as e:
        import traceback
        print(f"Error in cornix_webhook: {e}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/countries")
def get_available_countries():
    """Returns a list of available countries and their symbol counts from summary files."""
    try:
        # Use absolute path relative to this file to work in all environments (HF, Vercel, Local)
        api_dir = Path(__file__).parent.parent
        base_dir = api_dir.parent
        
        # Check api/symbols_data first (HuggingFace), then project root
        if (api_dir / "symbols_data").exists():
            symbols_dir = api_dir / "symbols_data"
        else:
            symbols_dir = base_dir / "symbols_data"
        
        print(f"DEBUG: Checking countries in {symbols_dir}")
        
        if not symbols_dir.exists():
            print(f"DEBUG: symbols_data not found at {symbols_dir}")
            return []
            
        # Try to find country_summary_*.json
        summary_files = list(symbols_dir.glob("country_summary_*.json"))
        if summary_files:
            # Take the newest one
            newest = max(summary_files, key=os.path.getmtime)
            with open(newest, "r", encoding="utf-8") as f:
                data = json.load(f)
                # Return list of objects with name and count
                result = []
                for country_name, info in data.items():
                    count = info.get("TotalSymbols", 0)
                    if count > 0:
                        result.append({"name": country_name, "count": count})
                return sorted(result, key=lambda x: x["name"])
        
        # Fallback: Parse filenames if summary is missing
        country_files = list(symbols_dir.glob("*_all_symbols_*.json"))
        countries = set()
        for f in country_files:
            name = f.name.split("_all_symbols_")[0]
            if name and name != "all":
                countries.add(name)
        return [{"name": c, "count": 0} for c in sorted(list(countries))]
    except Exception as e:
        print(f"Error fetching countries: {e}")
        return []

@router.get("/models")
def get_available_models():
    """Returns a list of model files (.pkl) from the api/models directory, filtering out crypto and validator models."""
    try:
        # Use absolute path relative to this file
        api_dir = Path(__file__).parent.parent
        models_dir = api_dir / "models"
        
        if not models_dir.exists():
            return []
            
        # Find all .pkl files and model cards
        model_files = list(models_dir.glob("*.pkl"))
        card_files = list(models_dir.glob("*.pkl.model_card.json"))
        
        base_dir = api_dir.parent
        res = set()
        for f in model_files:
            path_str = str(f.relative_to(base_dir)).replace("\\", "/")
            name_upper = f.name.upper()
            if "CRYPTO" in name_upper or "COUNCIL" in name_upper or "VALIDATOR" in name_upper or "ADVISOR" in name_upper:
                continue
            res.add(path_str)
        for f in card_files:
            pkl_name = f.name.replace(".model_card.json", "")
            path_str = str(f.relative_to(base_dir)).replace("\\", "/").replace(".model_card.json", "")
            name_upper = pkl_name.upper()
            if "CRYPTO" in name_upper or "COUNCIL" in name_upper or "VALIDATOR" in name_upper or "ADVISOR" in name_upper:
                continue
            res.add(path_str)
            
        return sorted(list(res))
    except Exception as e:
        print(f"Error fetching models: {e}")
        return []

@router.get("/model_cards")
def get_model_cards():
    """Returns detailed model information including model card metadata for each .pkl model, filtering out crypto/validator models."""
    try:
        from api.routers.admin import list_local_models
        res = list_local_models()
        models = res.get("models", [])
        
        filtered = []
        for m in models:
            name_upper = m.get("name", "").upper()
            exchange_upper = (m.get("exchange") or "").upper()
            
            # Skip crypto
            if "CRYPTO" in name_upper or exchange_upper == "CRYPTO":
                continue
            # Skip validator / advisor / council
            if "COUNCIL" in name_upper or "VALIDATOR" in name_upper or "ADVISOR" in name_upper:
                continue
            if m.get("model_type") == "council_validator":
                continue
                
            filtered.append(m)

        from api.model_catalog import select_canonical_model_cards
        return select_canonical_model_cards(filtered)
    except Exception as e:
        print(f"Error fetching model cards: {e}")
        return []

@router.get("/available_coins")
def get_available_coins(
    source: Optional[str] = None, 
    limit: int = 0, 
    country: Optional[str] = None, 
    pair_type: Optional[str] = None,
    q: Optional[str] = None
):
    """Fetches available coins from various sources including local files."""
    try:
        api_dir = Path(__file__).parent.parent
        base_dir = api_dir.parent


        if source == "global" and country:
            # Check api/symbols_data first (HuggingFace), then project root
            if (api_dir / "symbols_data").exists():
                symbols_dir = api_dir / "symbols_data"
            else:
                symbols_dir = base_dir / "symbols_data"
            
            # Find the file for this country - be case-insensitive
            country_files = list(symbols_dir.glob(f"{country}_all_symbols_*.json"))
            if not country_files:
                # Try partial match or alternate case if exactly country name glob fails
                all_files = list(symbols_dir.glob("*_all_symbols_*.json"))
                country_files = [f for f in all_files if f.name.lower().startswith(country.lower())]

            if country_files:
                # Take the newest
                newest = max(country_files, key=os.path.getmtime)
                with open(newest, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    # Some files use "Symbol", some use "Code"
                    symbols = [item.get("Symbol") or item.get("Code") for item in data if item.get("Symbol") or item.get("Code")]
                    
                    # Ensure limit=0 returns all
                    effective_limit = len(symbols) if limit <= 0 else limit
                    return sorted(list(set(symbols)))[:effective_limit]
            return []

        if source == "binance":
            raise RuntimeError("BINANCE market support has been removed")
            return fetch_all_binance_symbols(quote_asset="USDT", limit=limit)
        
        if source == "simulated_crypto" or source == "virtual":
            # Load from CRYPTO.json — check multiple locations for local dev & HF
            symbols = ["BTC/USDT", "ETH/USDT", "SOL/USDT"]  # minimal fallback
            try:
                candidates = [
                    base_dir / "symbols_data" / "CRYPTO.json",      # local dev (project root)
                    api_dir / "symbols_data" / "CRYPTO.json",       # HF (api/ is root)
                    Path.cwd() / "symbols_data" / "CRYPTO.json",    # CWD fallback
                ]
                for crypto_path in candidates:
                    if crypto_path.exists():
                        with open(crypto_path, "r", encoding="utf-8") as f:
                            symbols = json.load(f)
                        break
            except Exception as e:
                print(f"Error loading CRYPTO.json: {e}")

            
            # Apply pair_type filter
            if pair_type and pair_type != "ALL":
                target = pair_type.upper()
                filtered = []
                for s in symbols:
                    s_up = s.upper()
                    if "/" in s_up:
                        # Extract quote (portion between / and .)
                        quote_part = s_up.split("/")[1]
                        quote = quote_part.split(".")[0]
                        if quote == target:
                            filtered.append(s)
                symbols = filtered
            
            # Apply search query filter
            if q:
                q_low = q.lower()
                symbols = [s for s in symbols if q_low in s.lower()]
            
            return sorted(list(set(symbols)))[:limit] if limit > 0 else sorted(list(set(symbols)))
            
        tickers = get_cached_tickers()
        # Convert set of (symbol, exchange) to formatted strings
        out = []
        for symbol, exchange in tickers:
            s_up = symbol.upper()
            e_up = exchange.upper()
            
            if e_up in ["CRYPTO", "US", "CCC"] or "/" in s_up:
                if "/" in s_up:
                    out.append(s_up)
                elif e_up == "CRYPTO":
                    out.append(f"{s_up}/USD")
                else:
                    out.append(s_up)
            else:
                 out.append(s_up)
                 
        return sorted(list(set(out)))
    except Exception as e:
        print(f"Error fetching coins: {e}")
        return []

from pydantic import BaseModel
class BotCreate(BaseModel):
    bot_id: str
    name: str

@router.get("/list")
def list_bots():
    return {"bots": bot_manager.list_bots()}

@router.post("/create")
def create_bot(req: BotCreate):
    try:
        bot_manager.create_bot(req.bot_id, req.name)
        return {"status": "created", "bot_id": req.bot_id}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.delete("/delete/{bot_id}")
def delete_bot(bot_id: str):
    try:
        bot_manager.delete_bot(bot_id)
        return {"status": "deleted"}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/virtual_watchlist")
def get_virtual_watchlist(bot_id: str = "primary"):
    raise HTTPException(status_code=410, detail="virtual integration removed. Watchlists are no longer supported.")

@router.get("/performance")
def get_bot_performance(bot_id: str = "primary"):
    """Comprehensive analysis of bot performance from log files"""
    try:
        # Try to fetch from Supabase first
        _init_supabase()
        if stock_ai.supabase:
            try:
                # Query bot_trades table for this bot
                response = stock_ai.supabase.table("bot_trades").select("*").eq("bot_id", bot_id).order("timestamp", desc=True).execute()
                trades = response.data or []
                
                print(f"[Performance] Fetched {len(trades)} total trades for bot {bot_id}")
                
                # Normalize trade values using broker snapshots so legacy rows with
                # missing fill price/PnL don't appear as +0.00/$0.00 in analytics.
                bot = get_bot_or_404(bot_id)
                closed_order_by_id: Dict[str, Dict[str, Any]] = {}
                if bot and getattr(bot, "api", None):
                    try:
                        # Only fetch if it's a real API/Broker client, not a dummy
                        if hasattr(bot.api, "list_orders"):
                            for o in (bot.api.list_orders(status="closed") or []):
                                oid = str(getattr(o, "id", "") or "")
                                if not oid:
                                    continue
                                closed_order_by_id[oid] = {
                                    "price": safe_float(getattr(o, "filled_avg_price", 0)),
                                    "qty": safe_float(getattr(o, "filled_qty", 0)),
                                    "symbol": str(getattr(o, "symbol", "") or ""),
                                }
                    except Exception as e:
                        print(f"[Performance] Closed-orders enrichment skipped: {e}")

                normalized_trades: List[Dict[str, Any]] = []
                for t in trades:
                    trade = dict(t)
                    action = str(trade.get("action") or "").upper()
                    
                    # Include SIGNAL actions as BUYs for statistics if they have price data
                    is_buy = action == "BUY" or action == "SIGNAL"
                    is_sell = action == "SELL"

                    if not (is_buy or is_sell):
                        normalized_trades.append(trade)
                        continue

                    order_id = str(trade.get("order_id") or "")
                    linked = closed_order_by_id.get(order_id) if order_id else None

                    price = safe_float(trade.get("price"))
                    if price <= 0 and linked:
                        price = safe_float(linked.get("price"))
                    if price > 0:
                        trade["price"] = price

                    if is_sell:
                        qty = safe_float(trade.get("amount"))
                        if qty <= 0 and linked:
                            qty = safe_float(linked.get("qty"))

                        entry = safe_float(trade.get("entry_price"))
                        pnl = safe_float(trade.get("pnl"))
                        if entry > 0 and price > 0:
                            # If amount/qty is missing for signal_only, assume 1 unit for PnL % calculation or use amount if present
                            calc_qty = qty if qty > 0 else 1.0
                            derived_pnl = (price - entry) * calc_qty
                            # Prefer derived value when stored pnl is missing/zero-like.
                            if abs(pnl) < 1e-12:
                                pnl = derived_pnl
                            trade["pnl"] = pnl

                    normalized_trades.append(trade)

                trades = normalized_trades

                # ── Enrich execution trades with confidence from signal records ──
                # Build index of signal_only records by (symbol, approx_timestamp)
                from datetime import timedelta
                _signal_index = {}
                for t in trades:
                    if str(t.get("order_id") or "").startswith("signal_"):
                        sym = str(t.get("symbol") or "")
                        ts_raw = t.get("timestamp") or ""
                        _signal_index.setdefault(sym, []).append(t)

                for t in trades:
                    oid = str(t.get("order_id") or "")
                    if oid.startswith("virt_oid_") and not t.get("king_conf"):
                        sym = str(t.get("symbol") or "")
                        t_ts = t.get("timestamp") or ""
                        # Find matching signal within ±10 seconds
                        for sig in _signal_index.get(sym, []):
                            try:
                                from datetime import datetime as _dt
                                t1 = _dt.fromisoformat(str(t_ts).replace("Z", "+00:00"))
                                t2 = _dt.fromisoformat(str(sig.get("timestamp", "")).replace("Z", "+00:00"))
                                if abs((t1 - t2).total_seconds()) <= 10:
                                    if sig.get("king_conf") and not t.get("king_conf"):
                                        t["king_conf"] = sig["king_conf"]
                                    if sig.get("council_conf") and not t.get("council_conf"):
                                        t["council_conf"] = sig["council_conf"]
                                    break
                            except Exception:
                                continue

                # ── Helper: detect placeholder trades ──
                def _is_placeholder(t):
                    """Trade with price=1.0, entry_price=1.0, pnl=0 is a phantom fill."""
                    p = safe_float(t.get("price"))
                    ep = safe_float(t.get("entry_price"))
                    pnl = safe_float(t.get("pnl"))
                    return (abs(p - 1.0) < 1e-6 and abs(ep - 1.0) < 1e-6 and abs(pnl) < 1e-6)

                # ── Filter for statistics: exclude signal_only AND placeholder trades ──
                def _is_real_trade(t):
                    oid = str(t.get("order_id") or "")
                    if oid == "signal_only" or oid.startswith("signal_"):
                        return False
                    if _is_placeholder(t):
                        return False
                    return True

                # Re-filter buys/sells after normalization — only real execution trades
                all_buys = [t for t in trades if str(t.get("action") or "").upper() in ("BUY", "SIGNAL")]
                all_sells = [t for t in trades if str(t.get("action") or "").upper() == "SELL"]
                buys = [t for t in all_buys if _is_real_trade(t)]
                sells = [t for t in all_sells if _is_real_trade(t)]
                
                print(f"[Performance] BUY trades: {len(buys)} (of {len(all_buys)} total), SELL trades: {len(sells)} (of {len(all_sells)} total)")
                
                # Calculate wins/losses with proper type conversion
                wins = []
                losses = []
                for t in sells:
                    pnl = safe_float(t.get("pnl"))
                    if pnl > 0:
                        wins.append(t)
                    else:
                        losses.append(t)
                
                total_pnl = sum(safe_float(t.get("pnl")) for t in sells)
                
                print(f"[Performance] Wins: {len(wins)}, Losses: {len(losses)}, Total P/L: ${total_pnl:.2f}")
                
                # Exit reasons from Supabase metadata or action
                exit_reasons = {}
                for trade in sells:
                    reason = trade.get("metadata", {}).get("reason") or "Manual/Unknown"
                    exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
                
                # Symbol stats
                symbols_stats = {}
                for trade in sells:
                    symbol = trade.get("symbol", "Unknown")
                    if symbol not in symbols_stats:
                        symbols_stats[symbol] = {"trades": 0, "profit": 0.0, "wins": 0}
                    symbols_stats[symbol]["trades"] += 1
                    pnl = safe_float(trade.get("pnl"))
                    symbols_stats[symbol]["profit"] += pnl
                    if pnl > 0:
                        symbols_stats[symbol]["wins"] += 1
                
                for s in symbols_stats:
                    symbols_stats[s]["win_rate"] = (symbols_stats[s]["wins"] / symbols_stats[s]["trades"] * 100) if symbols_stats[s]["trades"] > 0 else 0

                # Open positions from bot state (real-time)
                open_positions = []
                if bot:
                    for s, pos_data in bot._pos_state.items():
                         display_symbol = str(s)
                         # Get actual current price from virtual broker or cached data
                         current_price = safe_float(pos_data.get("entry_price")) # Default
                         try:
                             if bot.api:
                                 # virtual crypto latest-trade expects BASE/QUOTE format (e.g. BTC/USD).
                                 # _pos_state keys are often normalized like BTCUSD, so convert safely.
                                 raw_sym = str(s or "").upper().replace("-", "").replace("_", "")
                                 if "/" in raw_sym:
                                     req_sym = raw_sym
                                 elif raw_sym.endswith("USDT") and len(raw_sym) > 4:
                                     req_sym = f"{raw_sym[:-4]}/USDT"
                                 elif raw_sym.endswith("USD") and len(raw_sym) > 3:
                                     req_sym = f"{raw_sym[:-3]}/USD"
                                 else:
                                     req_sym = raw_sym
                                 display_symbol = req_sym

                                 if "/" in req_sym:
                                     method = getattr(bot.api, "get_latest_crypto_trade", None)
                                     latest_trade = method(req_sym) if method else None
                                 else:
                                     method = getattr(bot.api, "get_latest_trade", None)
                                     latest_trade = method(req_sym) if method else None
                                     
                                 if latest_trade:
                                     current_price = float(getattr(latest_trade, "price", 0))
                         except Exception as e:
                             print(f"[Performance] Error fetching latest price for {s}: {e}")
                         
                         entry_price = safe_float(pos_data.get("entry_price"))
                         pl_pct = ((current_price / entry_price) - 1) * 100 if entry_price > 0 else 0
                         # _pos_state stores 'notional' (USD invested), not 'amount' (qty).
                         # Derive qty from notional/entry to compute correct unrealized P/L.
                         qty = safe_float(pos_data.get("amount", 0))
                         if qty <= 0 and entry_price > 0:
                             notional = safe_float(pos_data.get("notional", 0))
                             qty = notional / entry_price if notional > 0 else 0
                         pl_usd = (current_price - entry_price) * qty

                         open_positions.append({
                            "symbol": display_symbol,
                            "entry_price": entry_price,
                            "current_price": current_price,
                            "target_price": safe_float(pos_data.get("target_price")),
                            "stop_price": safe_float(pos_data.get("current_stop")),
                            "pl_pct": pl_pct,
                            "pl_usd": pl_usd,
                            "entry_time": pos_data.get("entry_time") or pos_data.get("entry_ts"),
                            "bars_held": pos_data.get("bars_held", 0),
                            "trail_mode": pos_data.get("trail_mode", "NONE"),
                            "amount": safe_float(pos_data.get("amount", 0))
                        })

                win_rate = (len(wins) / len(sells) * 100) if sells else 0.0
                avg_profit = (total_pnl / len(sells)) if sells else 0.0
                
                print(f"[Performance] Win Rate: {win_rate:.1f}%, Avg Profit: ${avg_profit:.2f}")

                result = {
                    "total_trades": len(buys),
                    "win_rate": round(win_rate, 2),
                    "profit_loss": round(total_pnl, 2),
                    "profit_loss_pct": 0, # Could be calculated if balance is tracked in DB
                    "avg_trade_profit": round(avg_profit, 2),
                    "exit_reasons": exit_reasons,
                    "symbol_performance": symbols_stats,
                    "open_positions": open_positions,
                    "trades": trades,
                    "last_updated": datetime.now().isoformat(),
                    "source": "supabase"
                }
                
                print(f"[Performance] Returning: total_trades={result['total_trades']}, win_rate={result['win_rate']}%, profit_loss=${result['profit_loss']}")
                
                return result
            except HTTPException:
                raise
            except Exception as e:
                print(f"Supabase performance fetch error: {e}")
                import traceback
                traceback.print_exc()
                # Fallback to local files below...

        base_dir = Path(os.getcwd())
        logs_dir = base_dir / "logs"
        state_dir = base_dir / "state"
        
        # Read log files relevant to this bot
        trades_file = logs_dir / f"{bot_id}_trades.json"
        performance_file = logs_dir / f"{bot_id}_performance.json"
        alerts_file = logs_dir / "alerts.json" # تنبيهات عامة أو يمكن تخصيصها لاحقاً
        state_file = state_dir / "bot_state.json" # قديم، BotConfig يخزن الحالة الآن
        
        def load_json_file(filepath):
            if filepath.exists():
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        return json.load(f)
                except:
                    return {}
            return {}
        
        trades_data = load_json_file(trades_file)
        performance_data = load_json_file(performance_file)
        alerts_data = load_json_file(alerts_file)
        state_data = load_json_file(state_file)
        
        # Trade analysis
        trades = trades_data.get("trades", [])
        buys = [t for t in trades if t.get("action") == "BUY"]
        sells = [t for t in trades if t.get("action") == "SELL"]
        
        wins = [t for t in sells if t.get("pnl", 0) > 0]
        losses = [t for t in sells if t.get("pnl", 0) <= 0]
        
        total_pnl = sum(t.get("pnl", 0) for t in sells)
        avg_win = sum(t.get("pnl", 0) for t in wins) / len(wins) if wins else 0
        avg_loss = sum(t.get("pnl", 0) for t in losses) / len(losses) if losses else 0
        
        # Exit reasons
        exit_reasons = {}
        for trade in sells:
            reason = trade.get("reason", "Unknown")
            exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
        
        # Trades by symbol
        symbols_stats = {}
        for trade in sells:
            symbol = trade.get("symbol", "Unknown")
            if symbol not in symbols_stats:
                symbols_stats[symbol] = {"count": 0, "pnl": 0, "wins": 0}
            symbols_stats[symbol]["count"] += 1
            symbols_stats[symbol]["pnl"] += trade.get("pnl", 0)
            if trade.get("pnl", 0) > 0:
                symbols_stats[symbol]["wins"] += 1
        
        # Calculate win rate for each symbol
        for symbol in symbols_stats:
            count = symbols_stats[symbol]["count"]
            symbols_stats[symbol]["win_rate"] = (symbols_stats[symbol]["wins"] / count * 100) if count > 0 else 0
        
        # Daily performance
        daily_stats = {
            "date": performance_data.get("date", datetime.now().strftime("%Y-%m-%d")),
            "trades_count": performance_data.get("trades_count", 0),
            "wins": performance_data.get("wins", 0),
            "losses": performance_data.get("losses", 0),
            "total_pnl": performance_data.get("total_pnl", 0),
            "starting_balance": performance_data.get("starting_balance", 0),
            "current_balance": performance_data.get("current_balance", 0),
        }
        
        if daily_stats["starting_balance"] > 0:
            daily_stats["daily_return_pct"] = ((daily_stats["current_balance"] - daily_stats["starting_balance"]) / daily_stats["starting_balance"] * 100)
        else:
            daily_stats["daily_return_pct"] = 0
        
        # Alerts
        alerts = alerts_data.get("alerts", [])
        recent_alerts = alerts[-10:] if len(alerts) > 10 else alerts
        
        alerts_by_type = {}
        for alert in alerts:
            alert_type = alert.get("type", "Unknown")
            alerts_by_type[alert_type] = alerts_by_type.get(alert_type, 0) + 1
        
        # Open positions
        open_positions = []
        for symbol, pos_data in state_data.items():
            if isinstance(pos_data, dict) and "entry_price" in pos_data:
                open_positions.append({
                    "symbol": symbol,
                    "entry_price": pos_data.get("entry_price"),
                    "entry_time": pos_data.get("entry_time"),
                    "bars_held": pos_data.get("bars_held", 0),
                    "trail_mode": pos_data.get("trail_mode", "NONE"),
                })
        
        # Best and worst trade
        best_trade = max(sells, key=lambda x: x.get("pnl", 0)) if sells else None
        worst_trade = min(sells, key=lambda x: x.get("pnl", 0)) if sells else None
        
        return {
            "total_trades": len(buys),
            "win_rate": (len(wins) / len(sells) * 100) if sells else 0,
            "profit_loss": total_pnl,
            "profit_loss_pct": daily_stats.get("daily_return_pct", 0),
            "avg_trade_profit": (total_pnl / len(sells)) if sells else 0,
            "exit_reasons": exit_reasons,
            "symbol_performance": symbols_stats,
            "open_positions": open_positions,
            "trades": trades[::-1], # Reversed to show newest first
            "last_updated": datetime.now().isoformat(),
        }
    except Exception as e:
        import traceback
        print(f"Error in get_bot_performance: {e}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/logs")
def get_bot_logs(bot_id: str = "primary", lines: int = 100):
    """Returns the last N lines of logs from the running bot."""
    try:
        bot = get_bot_or_404(bot_id)
        
        # Get logs from deque (last N)
        requested_logs = bot.get_safe_logs(lines)
        
        return {
            "bot_id": bot_id,
            "count": len(requested_logs),
            "logs": requested_logs
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# Simple cache for candles
candle_cache = {} # (symbol, bot_id, limit): (timestamp, data)

@router.get("/candles")
def get_candles(symbol: str, bot_id: str = "primary", limit: int = 150, exchange: Optional[str] = None):
    """Fetch OHLC candle data + entry/exit markers for a symbol."""
    try:
        now = datetime.now()
        cache_key = (symbol, bot_id, limit, exchange)
        
        # Check cache: 5 minutes (300s) for stocks, 15s for crypto to reduce database load
        is_crypto_guess = "/" in symbol or symbol.upper().endswith("USD") or symbol.upper().endswith("USDT")
        is_stock = not is_crypto_guess and (not exchange or exchange.upper() in ("EGX", "US"))
        cache_duration = 300 if is_stock else 15
        
        if cache_key in candle_cache:
            ts, cached_data = candle_cache[cache_key]
            if (now - ts).total_seconds() < cache_duration:
                return cached_data

        # Gulf/metal candles have their own market database and never depend
        # on the Egyptian virtual-bot registry. An EGX outage must not prevent
        # the independent, market-scoped loader below from serving these charts.
        explicit_exchange = (exchange or "").upper()
        separate_market = explicit_exchange in (
            "TADAWUL", "TASI", "SR", "DFM", "ADX", "UAE", "QSE", "QATAR", "COMMODITIES"
        ) or symbol.upper() in ("XAUUSD", "XAGUSD")
        if not separate_market:
            _init_supabase()
            if not stock_ai.supabase and explicit_exchange != "EGX":
                raise HTTPException(status_code=503, detail="Supabase not available")

        # Public historical prices are available without a virtual bot.
        bot = None
        if not separate_market:
            try:
                bot = get_bot_or_404(bot_id)
            except HTTPException:
                if explicit_exchange != "EGX":
                    raise

        # Try to resolve normalized symbol (e.g. BATUSD -> BAT/USD) using bot config
        if bot and hasattr(bot.config, "coins") and bot.config.coins:
            # Create map of normalized -> original
            norm_map = {c.upper().replace("/", "").replace("-", "").replace("_", ""): c for c in bot.config.coins}
            clean_sym = symbol.upper().replace("/", "").replace("-", "").replace("_", "")
            if clean_sym in norm_map:
                symbol = norm_map[clean_sym]
                print(f"DEBUG: Resolved {clean_sym} to {symbol}")

        # Crypto symbols keep their /USD suffix in local OHLCV storage.
        db_symbol = symbol

        # Get the bot's timeframe config so we query the right data
        timeframe = "15Min"
        if bot:
            raw_tf = getattr(bot.config, "timeframe", "15Min") or "15Min"
            # Map common formats to DB format (matching supabase keys)
            tf_map = {
                "1min": "1m", "5min": "5m", "15min": "15m", "30min": "30m",
                "1h": "1h", "1hour": "1h", "4h": "4h", "4hour": "4h",
                "1d": "1d", "1day": "1d",
            }
            timeframe = tf_map.get(raw_tf.lower(), raw_tf) if raw_tf else "15m"

        # Determine exchange if not provided
        if not exchange:
            is_crypto = "/" in symbol or symbol.upper().endswith("USD") or symbol.upper().endswith("USDT")
            exchange = "CRYPTO" if is_crypto else "US"
            if bot:
                ds = getattr(bot.config, "data_source", "").lower()
                # If virtual is source but it doesn't look like crypto, assume US Stock
                if "virtual" in ds and not is_crypto:
                    exchange = "US"
        else:
            exchange = exchange.upper()

        raw_candles = []
        if exchange == "CRYPTO":
            from api.local_storage import load_crypto_bars_local
            raw_candles = load_crypto_bars_local(db_symbol, timeframe, limit=limit)
            # Already chronological
        elif exchange == "EGX":
            # The HF Dataset holds the versioned historical series; Supabase
            # only supplies a small correction tail.  This is deliberately the
            # same merge policy used by the scanner and training pipeline.
            def fetch_prices(sb, candidate_symbol=db_symbol):
                query = sb.table("stock_prices") \
                    .select("date,open,high,low,close,volume") \
                    .eq("symbol", candidate_symbol) \
                    .eq("exchange", "EGX")
                try:
                    from api.hf_history_cache import load_symbol_history_snapshot, tail_start_date
                    snapshot = load_symbol_history_snapshot("EGX", candidate_symbol)
                    tail_start = tail_start_date(snapshot, days=int(os.getenv("HF_HISTORY_LIVE_TAIL_DAYS", "45")))
                    if tail_start:
                        query = query.gte("date", tail_start)
                    live_response = query.order("date", desc=True).limit(1000).execute()
                    from api.hf_history_cache import merge_snapshot_with_live
                    live_rows = [
                        {**row, "symbol": candidate_symbol.upper(), "exchange": "EGX"}
                        for row in (live_response.data or [])
                    ]
                    merged = merge_snapshot_with_live(snapshot, live_rows)
                    symbol_history = merged.tail(limit)
                    return symbol_history.assign(date=symbol_history["date"].dt.strftime("%Y-%m-%d")).to_dict("records")
                except Exception as history_error:
                    print(f"[HF-HISTORY] Candle merge unavailable: {history_error}")
                    return query.order("date", desc=True).limit(limit).execute()

            def hf_only_rows(candidate_symbol):
                from api.hf_history_cache import load_symbol_history_snapshot
                rows = load_symbol_history_snapshot("EGX", candidate_symbol).tail(limit).copy()
                if rows.empty:
                    return []
                rows["date"] = rows["date"].astype(str).str[:10]
                return rows.to_dict("records")

            if stock_ai.supabase:
                try:
                    prices_resp = _supabase_read_with_retry(fetch_prices, table_name="stock_prices")
                    raw_candles = (
                        prices_resp if isinstance(prices_resp, list)
                        else (prices_resp.data or [] if prices_resp else [])
                    )
                except Exception as history_error:
                    print(f"[HF-HISTORY] Live candle overlay unavailable: {history_error}")
                    raw_candles = hf_only_rows(db_symbol)
            else:
                raw_candles = hf_only_rows(db_symbol)
            
            # Suffix/class alternative fallback (e.g. AREHA -> AREH)
            if not raw_candles and len(db_symbol) > 3:
                alternatives = []
                if db_symbol.endswith("A"):
                    alternatives.append(db_symbol[:-1])
                elif db_symbol.endswith("B"):
                    alternatives.append(db_symbol[:-1])
                elif db_symbol.endswith("CB"):
                    alternatives.append(db_symbol[:-2])
                
                for alt_sym in alternatives:
                    if stock_ai.supabase:
                        alt_resp = _supabase_read_with_retry(
                            lambda sb: fetch_prices(sb, alt_sym), table_name="stock_prices"
                        )
                        alt_rows = alt_resp if isinstance(alt_resp, list) else (alt_resp.data or [] if alt_resp else [])
                    else:
                        alt_rows = hf_only_rows(alt_sym)
                    if alt_rows:
                        raw_candles = alt_rows
                        db_symbol = alt_sym
                        print(f"DEBUG: resolved {symbol} -> {alt_sym} in unified EGX history")
                        break
            
            # If still no data, try on-the-fly TradingView sync
            if not raw_candles and stock_ai.supabase:
                try:
                    from api.tradingview_integration import fetch_tradingview_prices
                    full_ticker = f"{db_symbol}.EGX"
                    print(f"DEBUG: Ticker {full_ticker} not found in Supabase. Attempting on-the-fly TV sync...")
                    ok, msg = fetch_tradingview_prices(full_ticker, max_days=365)
                    if ok:
                        # Re-query Supabase
                        prices_resp = _supabase_read_with_retry(fetch_prices, table_name="stock_prices")
                        raw_candles = (
                            prices_resp if isinstance(prices_resp, list)
                            else (prices_resp.data or [] if prices_resp else [])
                        )
                        print(f"DEBUG: On-the-fly TV sync succeeded for {full_ticker}. Loaded {len(raw_candles)} candles.")
                except Exception as tv_ex:
                    print(f"DEBUG: On-the-fly TV sync failed for {db_symbol}: {tv_ex}")

            # HF merging returns ascending rows; database fallback returns
            # descending rows. Normalize both to chronological chart order.
            raw_candles.sort(key=lambda candle: str(candle.get("date", "")))
        elif exchange in ("TADAWUL", "TASI", "SR", "DFM", "ADX", "UAE", "QSE", "QATAR", "COMMODITIES") or db_symbol.upper() in ("XAUUSD", "XAGUSD"):
            from api.routers.offload import _load_tasi_candles_payload

            eff_market = (
                "commodities"
                if (exchange == "COMMODITIES" or db_symbol.upper() in ("XAUUSD", "XAGUSD"))
                else (
                    "tasi"
                    if exchange in ("TADAWUL", "TASI", "SR")
                    else ("uae" if exchange in ("DFM", "ADX", "UAE") else "qatar")
                )
            )
            eff_exch = (
                "COMMODITIES"
                if eff_market == "commodities"
                else (
                    "TADAWUL"
                    if eff_market == "tasi"
                    else (exchange if exchange in ("DFM", "ADX") else ("UAE" if eff_market == "uae" else "QSE"))
                )
            )
            clean_sym = db_symbol.upper()
            for sfx in (".SR", ".SA", ".TADAWUL", ".AE", ".DU", ".AD", ".QA", ".DFM", ".ADX", ".QSE", ".COMMODITIES"):
                if clean_sym.endswith(sfx):
                    clean_sym = clean_sym[: -len(sfx)]
                    break
            return _load_tasi_candles_payload(
                clean_sym, eff_exch, bot_id, limit, market=eff_market
            )
        else:
            # Non-EGX intraday persistence was retired. The in-memory bot bar
            # fallback below remains available for active virtual bots.
            raw_candles = []

        # ── Fallback to in-memory chart bars if Supabase has no data ──
        # This allows charts to work even when "Save to Supabase" is disabled.
        if not raw_candles and bot and hasattr(bot, "_chart_bars"):
            # Try exact symbol first, then normalized lookup
            mem_bars = bot._chart_bars.get(symbol) or bot._chart_bars.get(db_symbol)
            if not mem_bars:
                # Try all keys with normalized comparison
                from api.live_bot import _normalize_symbol
                target_norm = _normalize_symbol(symbol)
                for key, val in bot._chart_bars.items():
                    if _normalize_symbol(key) == target_norm:
                        mem_bars = val
                        break
            if mem_bars:
                raw_candles = mem_bars[-limit:]
                print(f"DEBUG: /candles using in-memory cache for {symbol} ({len(raw_candles)} bars)")

        # Format for lightweight-charts: time as unix timestamp
        candles = []
        from datetime import timezone as dt_timezone
        for c in raw_candles:
            try:
                ts = c.get("ts") or c.get("date")
                # Parse ISO timestamp or daily date string to unix seconds
                if ts:
                    if "T" in ts or " " in ts:
                        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                        unix_ts = int(dt.timestamp())
                    else:
                        # Date format 'YYYY-MM-DD'
                        dt = datetime.strptime(ts, "%Y-%m-%d")
                        unix_ts = int(dt.replace(tzinfo=dt_timezone.utc).timestamp())
                else:
                    continue
                candles.append({
                    "time": unix_ts,
                    "open": float(c.get("open", 0)),
                    "high": float(c.get("high", 0)),
                    "low": float(c.get("low", 0)),
                    "close": float(c.get("close", 0)),
                    "volume": int(c.get("volume", 0) or 0),
                })
            except Exception:
                continue

        # Query entry/exit markers from bot_trades with retry logic
        def fetch_markers(sb):
            return sb.table("bot_trades") \
                .select("timestamp,action,price,entry_price,pnl") \
                .eq("bot_id", bot_id) \
                .eq("symbol", symbol) \
                .order("timestamp", desc=False) \
                .execute()

        markers_resp = (
            _supabase_read_with_retry(fetch_markers, table_name="bot_trades")
            if stock_ai.supabase else None
        )

        raw_markers = markers_resp.data or [] if markers_resp else []
        print(f"DEBUG: /candles for {symbol} - Found {len(raw_candles)} candles and {len(raw_markers)} markers")
        
        # Deduplicate markers by time, giving priority to BUY/SELL over SIGNAL
        temp_markers = {} # unix_ts -> marker
        for m in raw_markers:
            try:
                ts = m.get("timestamp", "")
                if ts:
                    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                    unix_ts = int(dt.timestamp())
                else:
                    continue

                action = m.get("action", "").upper()
                price = float(m.get("price", 0) or 0)
                pnl = m.get("pnl")
                
                # Simple priority: BUY/SELL override SIGNAL/PARTIAL_SELL at the same timestamp
                marker_type = "REAL" if action in ("BUY", "SELL") else "SIGNAL"
                
                if unix_ts in temp_markers:
                    existing = temp_markers[unix_ts]
                    if marker_type == "SIGNAL" and existing["type"] == "REAL":
                        continue # Keep the real one
                
                marker_obj = {
                    "time": unix_ts,
                    "type": marker_type,
                    "action": action,
                    "price": price,
                    "pnl": pnl
                }
                
                if action in ("BUY", "SIGNAL"):
                    marker_obj.update({
                        "position": "belowBar",
                        "color": "#22c55e",
                        "shape": "arrowUp",
                        "text": f"BUY ${price:.2f}" if action == "BUY" else f"SIG ${price:.2f}",
                    })
                elif action == "SELL":
                    pnl_txt = f" P&L: ${float(pnl):.2f}" if pnl is not None else ""
                    marker_obj.update({
                        "position": "aboveBar",
                        "color": "#ef4444" if (pnl or 0) <= 0 else "#22c55e",
                        "shape": "arrowDown",
                        "text": f"SELL ${price:.2f}{pnl_txt}",
                    })
                else:
                    continue # Skip partials or unknowns to keep it clean
                
                temp_markers[unix_ts] = marker_obj
            except Exception:
                continue
        
        markers = sorted(temp_markers.values(), key=lambda x: x["time"])

        # Get current entry/exit levels if position is open
        entry_price = None
        target_price = None
        stop_price = None
        
        if bot:
            from api.live_bot import _normalize_symbol
            symbol_norm = _normalize_symbol(symbol)
            pos = bot._pos_state.get(symbol_norm)
            if pos:
                entry_price = safe_float(pos.get("entry_price"))
                target_price = safe_float(pos.get("target_price"))
                stop_price = safe_float(pos.get("current_stop"))

            # Fallback: if entry wasn't stored yet, read from live virtual position
            if entry_price is None or entry_price <= 0:
                try:
                    live_pos = bot._get_open_position(symbol)
                    if live_pos is not None:
                        entry_price = safe_float(getattr(live_pos, "avg_entry_price", 0))
                except Exception:
                    pass

            if entry_price and entry_price > 0 and (target_price is None or target_price <= 0 or stop_price is None or stop_price <= 0):
                bars_limit = getattr(bot.config, "bars_limit", 200)
                bars = bot._get_bars(symbol, limit=bars_limit)
                if not bars.empty:
                    tp, sl = bot._calculate_atr_exits(bars, entry_price)
                else:
                    # Fallback to config percentages if ATR bars are unavailable
                    target_pct = float(getattr(bot.config, "target_pct", 0.03) or 0.03)
                    stop_loss_pct = float(getattr(bot.config, "stop_loss_pct", 0.02) or 0.02)
                    tp = float(entry_price) * (1 + target_pct)
                    sl = float(entry_price) * (1 - stop_loss_pct)

                if target_price <= 0:
                    target_price = safe_float(tp)
                if stop_price <= 0:
                    stop_price = safe_float(sl)

        if entry_price is None or entry_price <= 0:
            entry_price = None
        if target_price is None or target_price <= 0:
            target_price = None
        if stop_price is None or stop_price <= 0:
            stop_price = None

        result = {
            "symbol": symbol,
            "candles": candles,
            "markers": markers,
            "entry_price": entry_price,
            "target_price": target_price,
            "stop_price": stop_price,
            "timeframe": timeframe,
            "count": len(candles),
        }
        if exchange == 'EGX' and stock_ai.supabase and raw_candles:
            try:
                tech = (stock_ai.supabase.table('stock_technical_indicators')
                        .select('date,calculated_at').eq('symbol', db_symbol).eq('exchange', 'EGX')
                        .order('date', desc=True).limit(1).execute())
                row = (tech.data or [None])[0]
                last_date = str(raw_candles[-1].get('date', ''))[:10]
                if row and str(row.get('date', ''))[:10] == last_date:
                    result['updated_at'] = row.get('calculated_at')
                    result['price_date'] = last_date
            except Exception as timestamp_error:
                print(f"[CANDLES] Update timestamp unavailable: {type(timestamp_error).__name__}")
        candle_cache[cache_key] = (now, result)
        return result
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        print(f"Error in get_candles: {e}")
        print(traceback.format_exc())
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/supabase-stats")
def get_supabase_stats():
    """Returns durable daily-price stats; intraday data is local-only."""
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=503, detail="Supabase not configured")
    
    try:
        # Get count of daily prices
        prices_res = stock_ai.supabase.table("stock_prices").select("*", count="exact").limit(1).execute()
        prices_total = prices_res.count if prices_res else 0
        
        # Last daily price date
        last_daily = stock_ai.supabase.table("stock_prices").select("date").order("date", desc=True).limit(1).execute()
        last_date = last_daily.data[0]["date"] if last_daily.data else "n/a"

        return {
            "stock_bars_intraday": {
                "rows": 0,
                "by_timeframe": {},
                "storage": "retired_local_crypto_only",
            },
            "stock_prices": {
                "rows": prices_total,
                "last_date": last_date
            }
        }
    except Exception as e:
        print(f"Error in supabase-stats: {e}")
        return {
            "stock_bars_intraday": {"rows": 0, "by_timeframe": {}},
            "stock_prices": {"rows": 0, "last_date": "error"}
        }

@router.get("/crypto_symbols_stats")
def get_crypto_symbols_stats(timeframe: str = "1h"):
    """Returns detailed stats for each crypto symbol in local storage."""
    try:
        from api.local_storage import get_crypto_symbols_stats_local
        return get_crypto_symbols_stats_local(timeframe)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class CryptoDeleteBarsRequest(BaseModel):
    symbols: list[str]
    timeframe: str = "1h"

@router.post("/crypto_delete_bars")
def crypto_delete_bars(req: CryptoDeleteBarsRequest):
    """Deletes intraday bars for specific crypto symbols and timeframe locally."""
    if not req.symbols:
        return {"success": True, "deleted": 0, "symbols": 0, "timeframe": req.timeframe}

    try:
        from api.local_storage import delete_crypto_bars_local
        total_deleted = 0
        for symbol in req.symbols:
            if delete_crypto_bars_local(symbol, req.timeframe):
                total_deleted += 1
        return {
            "success": True,
            "deleted": total_deleted,
            "symbols": len(req.symbols),
            "timeframe": req.timeframe,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/telegram/bot_username")
def get_telegram_bot_username():
    """Returns the username of the linked Telegram bot."""
    import os
    bridge = bot_manager._telegram_bridge if hasattr(bot_manager, "_telegram_bridge") else None
    username = getattr(bridge, "bot_username", None)
    if not username:
        username = os.getenv("TELEGRAM_BOT_USERNAME") or "egxbots_bot"
    return {"username": username}


class TestNotificationRequest(BaseModel):
    channel: str          # "telegram"
    user_id: Optional[str] = None


@router.post("/telegram/test_notification")
def send_test_channel_notification(req: TestNotificationRequest):
    """
    Sends a test notification message to the user's linked channel.
    Returns {ok: true, channel, message} or {ok: false, error}.
    """
    _init_supabase()
    from api.recommendation_events import telegram_recommendations_read_only
    if telegram_recommendations_read_only():
        return {"ok": False, "status": "blocked_read_only", "error": "Telegram delivery is read-only/disabled"}

    channel = (req.channel or "").lower().strip()
    if channel != "telegram":
        raise HTTPException(status_code=400, detail="channel must be 'telegram'")

    # ── Telegram test ──────────────────────────────────────────────────
    if channel == "telegram":
        bridge = getattr(bot_manager, "_telegram_bridge", None)
        if not bridge:
            return {"ok": False, "channel": channel, "error": "Telegram bridge not running"}

        # Try to find the chat_id for this user from Supabase
        chat_id = None
        if req.user_id and stock_ai.supabase:
            try:
                row = stock_ai.supabase.table("profiles") \
                    .select("telegram_chat_id") \
                    .eq("id", req.user_id) \
                    .maybe_single().execute()
                chat_id = (row.data or {}).get("telegram_chat_id")
            except Exception as e:
                print(f"[test_notification] Supabase lookup failed: {e}")

        # Fall back to the bridge's configured group chat
        if not chat_id:
            chat_id = getattr(bridge, "chat_id", None)

        if not chat_id:
            return {"ok": False, "channel": "telegram", "error": "No Telegram chat ID linked. Please connect via /start first."}

        test_msg = (
            "🔔 *اختبار الإشعارات — Test Notification*\n\n"
            "✅ قناة تيليجرام متصلة وتعمل بشكل صحيح!\n"
            "✅ Telegram channel is connected and working!\n\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "🤖 *EGX Bots* — نظام الإشعارات الذكي"
        )
        try:
            bridge._reply(int(chat_id), test_msg)
            return {"ok": True, "channel": "telegram", "message": f"Test message sent to chat {chat_id}"}
        except Exception as e:
            return {"ok": False, "channel": "telegram", "error": str(e)}

    return {"ok": False, "error": "Unknown channel"}


# ── RECOMMENDATIONS ENDPOINT WITH CACHING ────────────────────────────
import time

RECOMMENDATIONS_CACHE = {
    "data": None,
    "expiry": 0
}
RECOMMENDATIONS_CACHE_DURATION = 600  # 10 minutes cache

@router.get("/recommendations")
def get_recommendations(is_landing: bool = False, limit: int = 200, force_refresh: bool = False):
    """
    Exposes in-memory cached AI bot recommendations from scan_results table to avoid Supabase egress exhaustion.
    Caches results for 10 minutes.
    """
    global RECOMMENDATIONS_CACHE
    now = time.time()
    
    if not force_refresh and RECOMMENDATIONS_CACHE["data"] is not None and now < RECOMMENDATIONS_CACHE["expiry"]:
        print("[CACHE] Serving recommendations from in-memory cache")
        return [r for r in RECOMMENDATIONS_CACHE["data"] if r.get("model_name") != "manual_reviewed"]
        
    print("[CACHE] Cache expired or force_refresh. Fetching recommendations from Supabase...")
    _init_supabase()
    if not stock_ai.supabase:
        raise HTTPException(status_code=500, detail="Supabase not initialized")
        
    try:
        # Fetch only public recommendations to serve all requests efficiently
        # Include features column for fallback extraction of technical_score, fundamental_score, sentiment_score
        query = stock_ai.supabase.table("scan_results").select(
            "id, batch_id, user_id, symbol, exchange, name, model_name, country, last_close, precision, signal, status, entry_price, target_price, stop_loss, risk_adjusted_return, is_public, created_at, updated_at, exit_price, profit_loss_pct, top_reasons, adjustments, features"
        )
        
        query = query.or_("model_name.is.null,model_name.neq.manual_reviewed")
        if is_landing:
            query = query.eq("is_public", True)
            
        res = query.order("created_at", desc=True).limit(limit + 10).execute()
        data = [r for r in (res.data or []) if str(r.get("status") or "").lower() != "cancelled"
                and r.get("model_name") != "manual_reviewed"][:limit]
        
        # Cache the result
        RECOMMENDATIONS_CACHE["data"] = data
        RECOMMENDATIONS_CACHE["expiry"] = now + RECOMMENDATIONS_CACHE_DURATION
        print(f"[CACHE] Cached {len(data)} recommendations. Expiry in {RECOMMENDATIONS_CACHE_DURATION}s")
        return data
        
    except Exception as e:
        print(f"[CACHE] Error fetching recommendations from Supabase: {e}")
        # Return stale cache as fallback if database is down/rate-limited
        if RECOMMENDATIONS_CACHE["data"] is not None:
            print("[CACHE] Serving stale recommendations cache as fallback")
            return [r for r in RECOMMENDATIONS_CACHE["data"] if r.get("model_name") != "manual_reviewed"]
        raise HTTPException(status_code=500, detail=str(e))


