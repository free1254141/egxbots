import os
import json
import numpy as np
import pandas as pd
from datetime import datetime, timedelta, timezone
import joblib
import lightgbm as lgb
from api import stock_ai
from api.stock_ai import _init_supabase
from api.recommendation_events import telegram_recommendations_read_only

class SupabaseWrapper:
    def __getattr__(self, name):
        return getattr(stock_ai.supabase, name)
    def __bool__(self):
        return stock_ai.supabase is not None

supabase = SupabaseWrapper()

# Global constants often used
PREDICTORS = ["open", "high", "low", "close", "volume"] # Fallback

def _log(msg, cb=None):
    print(f"DEBUG: {msg}")
    if cb:
        cb({"phase": "logging", "message": msg})

class ActiveLearner:
    def __init__(self, exchange="EGX", model_path=None, log_cb=None):
        self.exchange = exchange
        self.log_cb = log_cb
        self.model = None
        self.predictors = PREDICTORS
        self.is_booster = False
        self._load_and_setup_model(model_path)
        _init_supabase()

    def _load_and_setup_model(self, model_path=None):
        """Loads model and handles sklearn wrapper, lgbm_booster, and meta_labeling_system artifacts."""
        try:
            self.model_path = None
            self._artifact = None
            if not model_path:
                api_dir = os.path.dirname(os.path.abspath(__file__))
                base_dir = os.path.dirname(api_dir)
                candidates = [
                    os.path.join(api_dir, "models", f"model_{self.exchange}.pkl"),
                    os.path.join(api_dir, "models", f"model_{self.exchange}.bin"),
                    os.path.join(base_dir, "models", f"model_{self.exchange}.pkl"),
                    os.path.join(base_dir, "models", f"model_{self.exchange}.bin"),
                ]
                model_path = next((p for p in candidates if os.path.exists(p)), None)

            if not model_path or not os.path.exists(model_path):
                _log(f"Model not found for {self.exchange} (tried .pkl/.bin under api/models and models)", self.log_cb)
                return

            data = joblib.load(model_path)

            if isinstance(data, dict) and data.get("kind") == "meta_labeling_system":
                primary_art = data.get("primary_model") or {}
                if primary_art.get("kind") != "lgbm_booster" or not primary_art.get("model_str"):
                    _log(f"Invalid meta_labeling_system artifact at {model_path}", self.log_cb)
                    return
                self.model = lgb.Booster(model_str=primary_art["model_str"])
                self.predictors = primary_art.get("feature_names") or PREDICTORS
                self.is_booster = True
                self.model_path = model_path
                self._artifact = data
                _log(f"Loaded Native LGBM Booster (meta_labeling_system) for {self.exchange} from {model_path}", self.log_cb)
            elif isinstance(data, dict) and data.get("kind") == "lgbm_booster":
                # It's my new booster artifact
                self.model = lgb.Booster(model_str=data["model_str"])
                self.predictors = data.get("feature_names", PREDICTORS)
                self.is_booster = True
                self.model_path = model_path
                self._artifact = data
                _log(f"Loaded Native LGBM Booster for {self.exchange} from {model_path}", self.log_cb)
            else:
                self.model = data
                self.is_booster = False
                self.model_path = model_path
                _log(f"Loaded Sklearn LGBM Model for {self.exchange} from {model_path}", self.log_cb)

        except Exception as e:
            _log(f"ActiveLearner failed to load model: {e}", self.log_cb)

    def predict_with_uncertainty(self, X_row, symbol, date_str):
        if self.model is None: return None
        
        # Format X_row as 2D array
        X = np.array(X_row).reshape(1, -1)
        
        if self.is_booster:
            prob = self.model.predict(X)[0]
        else:
            # predict_proba returns [p0, p1]
            prob = self.model.predict_proba(X)[0][1]
            
        prediction = 1 if prob > 0.5 else 0
        uncertainty = 1.0 - (abs(prob - 0.5) * 2) 

        self._log_to_db(symbol, date_str, prediction, prob, uncertainty, X_row)

        return {
            "prediction": prediction,
            "confidence": prob,
            "uncertainty": uncertainty
        }

    def _log_to_db(self, symbol, date, prediction, confidence, uncertainty, features):
        if not supabase: return
        try:
            feat_list = features.tolist() if hasattr(features, "tolist") else list(features)
            data = {
                "from_date": date,
                "symbol": symbol,
                "exchange": self.exchange,
                "prediction": int(prediction),
                "confidence": float(confidence),
                "uncertainty_score": float(uncertainty),
                "features": json.dumps(feat_list),
                "status": "open",
                "model_version": "v2_lgbm_native" 
            }
            supabase.table("scan_results").insert(data).execute()
        except Exception as e:
            _log(f"Warning: Failed to log prediction: {e}", self.log_cb)

class ManualRetrainer:
    def __init__(self, exchange="EGX", log_cb=None):
        self.exchange = exchange
        self.log_cb = log_cb
        _init_supabase()

    def fetch_mistakes(self, lookback_days=90, model_name=None):
        """
        Fetch recently verified losing predictions for adaptive retraining.
        Supports both historical schemas used by this project.
        """
        if not supabase:
            return []

        try:
            cutoff = (datetime.now() - timedelta(days=lookback_days)).strftime("%Y-%m-%d")
            query = (
                supabase.table("scan_results")
                .select("*")
                .eq("exchange", self.exchange)
                .eq("status", "loss")
                .gte("created_at", cutoff)
                .order("created_at", desc=True)
            )
            if model_name:
                query = query.or_(
                    f"model_name.eq.{model_name},model_version.eq.{model_name}"
                )

            res = query.execute()
            rows = res.data or []
            cleaned = []
            for row in rows:
                if row.get("model_name") == "manual_reviewed":
                    continue
                features = row.get("features")
                if not features:
                    continue
                if isinstance(features, str):
                    try:
                        json.loads(features)
                    except Exception:
                        continue
                elif isinstance(features, list):
                    row["features"] = json.dumps(features)
                else:
                    continue
                cleaned.append(row)
            _log(f"Fetched {len(cleaned)} retraining mistakes.", self.log_cb)
            return cleaned
        except Exception as e:
            _log(f"Failed to fetch mistakes: {e}", self.log_cb)
            return []

    def retrain_on_mistakes(self, active_learner: ActiveLearner, mistakes):
        """
        Performs native LightGBM incremental training using the 'init_model' parameter.
        """
        if not mistakes or not active_learner.model:
            _log("No mistakes or model available for retraining.", self.log_cb)
            return None

        _log(f"Retraining on {len(mistakes)} mistakes...", self.log_cb)
        if self.log_cb:
            self.log_cb({"phase": "adaptive_learning", "message": f"Pre-processing {len(mistakes)} mistakes...", "stats": {"mistakes_count": len(mistakes)}})
        
        X = []
        y = []
        for m in mistakes:
            # Reconstruct feature vector
            feats = json.loads(m['features'])
            X.append(feats)
            y.append(m.get('actual_target', 1 if m['status'] == 'win' else 0))
            
        X = np.array(X)
        y = np.array(y)
        
        try:
            # Native LightGBM incremental update
            train_data = lgb.Dataset(X, label=y, free_raw_data=False)
            
            # Use current booster as init_model
            current_booster = active_learner.model if active_learner.is_booster else active_learner.model.booster_
            
            # Update params: very small learning rate for "fine-tuning"
            params = {
                "objective": "binary",
                "learning_rate": 0.01,
                "verbose": -1
            }
            
            # Continue training for a few iterations
            if self.log_cb:
                self.log_cb({"phase": "adaptive_learning", "message": "Running incremental LightGBM update...", "stats": {"mistakes_count": len(mistakes)}})

            new_booster = lgb.train(
                params,
                train_data,
                num_boost_round=10,
                init_model=current_booster
            )
            
            _log("Incremental update successful.", self.log_cb)
            return new_booster
        except Exception as e:
            _log(f"Retraining failed: {e}", self.log_cb)
            return None

def update_actuals(exchange="EGX", look_forward_days=20, target_pct=2.0, stop_loss_pct=1.0, log_cb=None):
    """
    Verify historical training predictions, not the public EGX Medium ledger.
    A prediction is a 'win' only if target is hit BEFORE stop-loss is hit.
    """
    if not supabase: return
    
    try:
        # 1. Get open predictions that have enough history
        cutoff = (datetime.now() - timedelta(days=look_forward_days + 2)).strftime("%Y-%m-%d")
        query = supabase.table("scan_results")\
            .select("*")\
            .eq("exchange", exchange)\
            .eq("status", "open")\
            .or_("model_name.is.null,model_name.neq.manual_reviewed")\
            .lte("created_at", cutoff)
        egx = str(exchange).upper() == "EGX"
        if egx:
            # NOT IS TRUE includes legacy NULL training rows, but no public
            # Medium trade may be relabeled or closed by this administrative job.
            query = query.not_.is_("is_public", "true")
        res = query.execute()
            
        pending = [r for r in (res.data or [])
                   if r.get("model_name") != "manual_reviewed"
                   and not (egx and r.get("is_public") is True)]
        if not pending:
            _log("No pending predictions to verify.", log_cb)
            return

        _log(f"Verifying {len(pending)} predictions with SL/TP logic...", log_cb)
        
        processed_count = 0
        total_to_verify = len(pending)
        
        for i, pred in enumerate(pending):
            sym = pred['symbol']
            if log_cb:
                log_cb({
                    "phase": "adaptive_verifying", 
                    "message": f"Checking {sym} ({i+1}/{total_to_verify})",
                    "stats": {
                        "symbols_processed": i + 1,
                        "symbols_total": total_to_verify
                    }
                })
            pred_date = pd.to_datetime(pred.get('created_at') or pred.get('from_date'))
            pred_date_str = pred_date.strftime("%Y-%m-%d")
            
            # Fetch sufficient price history for this symbol
            end_date = (pred_date + timedelta(days=look_forward_days + 10)).strftime("%Y-%m-%d")
            p_res = supabase.table("stock_prices")\
                .select("date, open, high, low, close")\
                .eq("symbol", sym)\
                .eq("exchange", exchange)\
                .gte("date", pred_date_str)\
                .lte("date", end_date)\
                .order("date", desc=False)\
                .execute()
                
            df = pd.DataFrame(p_res.data)
            if df.empty or len(df) < 2: continue
            
            df['date'] = pd.to_datetime(df['date'])
            df = df.set_index('date').sort_index()
            
            try:
                # Entry is Next Day Open (to match training logic)
                loc = df.index.get_loc(pred_date)
                if loc + 1 >= len(df): continue
                
                entry_price = df.iloc[loc + 1]['open']
                
                # Window for checking
                window = df.iloc[loc + 1 : loc + 1 + look_forward_days]
                if window.empty: continue
                
                # Logic: Find first day where high/low hits target or stop
                # Use ATR-based barriers if ATR_14 is available
                import ta
                atr_series = None
                try:
                    full_high = df['high'].astype(float)
                    full_low = df['low'].astype(float)
                    full_close = df['close'].astype(float)
                    atr_series = ta.volatility.average_true_range(full_high, full_low, full_close, window=14)
                except Exception:
                    pass
                
                is_win = 0
                exit_price = None
                entry_idx = loc + 1
                atr_at_entry = float(atr_series.iloc[entry_idx]) if atr_series is not None and entry_idx < len(atr_series) and np.isfinite(atr_series.iloc[entry_idx]) else 0
                
                if atr_at_entry > 0:
                    tp_price = entry_price + (atr_at_entry * target_pct)
                    sl_price = entry_price - (atr_at_entry * stop_loss_pct)
                else:
                    # Fallback to 2% / 1%
                    tp_price = entry_price * 1.02
                    sl_price = entry_price * 0.99
                
                for _, row in window.iterrows():
                    # Stop loss hit?
                    if row['low'] <= sl_price:
                        is_win = 0
                        exit_price = sl_price
                        break
                    # Target hit?
                    if row['high'] >= tp_price:
                        is_win = 1
                        exit_price = tp_price
                        break
                
                exit_price = exit_price if exit_price is not None else float(df.iloc[loc + 1]['open'])
                status_val = "win" if is_win else "loss"
                pl_pct = ((exit_price / entry_price) - 1) * 100.0 if entry_price else 0.0

                # Update DB
                update_query = supabase.table("scan_results")\
                    .update({
                        "status": status_val,
                        "exit_price": exit_price,
                        "profit_loss_pct": round(pl_pct, 4),
                        "actual_target": is_win,
                        "updated_at": datetime.now(timezone.utc).isoformat(),
                    })\
                    .eq("id", pred['id'])\
                    .eq("exchange", exchange)\
                    .eq("status", "open")\
                    .or_("model_name.is.null,model_name.neq.manual_reviewed")
                if egx:
                    # Publication between SELECT and UPDATE must not bypass
                    # the production lifecycle or queue a stale close notice.
                    update_query = update_query.not_.is_("is_public", "true")
                update_result = update_query.execute()
                if not getattr(update_result, "data", None):
                    continue
                processed_count += 1

                # Keep Telegram consistent with adaptive-verification closes so a
                # trade shown as closed on the website is also announced there.
                if not telegram_recommendations_read_only():
                    try:
                        from api.recommendation_events import record_event, update_telegram_delivery, claim_event_delivery, event_values
                        from api.daily_bot_run import _send_telegram_exit
                        ev = record_event(
                            supabase,
                            pred['id'],
                            "recommendation_closed",
                            old_values=event_values({"symbol": pred.get("symbol"), "exchange": exchange, "status": "open"}),
                            new_values={"status": status_val, "exit_price": exit_price, "profit_loss_pct": round(pl_pct, 4)},
                            price_at_event=exit_price,
                            source="adaptive_learning",
                        )
                        if ev and ev.get("id"):
                            claim_token = claim_event_delivery(supabase, ev["id"])
                            if claim_token:
                                delivered = _send_telegram_exit(
                                    pred.get("symbol", ""),
                                    exchange,
                                    entry_price,
                                    exit_price,
                                    pl_pct,
                                    status_val,
                                    created_at=str(pred.get("created_at") or "")[:10],
                                    event_id=ev["id"],
                                    claim_token=claim_token,
                                    event_client=supabase,
                                )
                                update_telegram_delivery(supabase, ev["id"], success=delivered, claim_token=claim_token)
                    except Exception as ev_err:
                        _log(f"Telegram close sync failed for {pred.get('symbol')}: {ev_err}", log_cb)
                
            except Exception:
                continue
                    
        _log(f"Verification complete. Updated {processed_count} predictions.", log_cb)

    except Exception as e:
        _log(f"Update actuals failed: {e}", log_cb)
