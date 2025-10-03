import ccxt
import time
import json
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
import os
import requests
import pandas as pd
import pandas_ta as ta
import traceback

# --- ENV SETUP ---
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

exchange = ccxt.binance({
    'apiKey': os.getenv("BINANCE_API_KEY"),
    'secret': os.getenv("BINANCE_SECRET"),
    'enableRateLimit': True
})

# --- PATHS ---
BASE_PATH = Path("/root/trading-bot/logs")
OPEN_POSITIONS_FILE = BASE_PATH / "open_positions_log.json"
CLOSED_POSITIONS_FILE = BASE_PATH / "closed_positions_log.json"

# --- BLACKLIST & RULES ---
BLACKLIST = ["MUBARAK", "PNUT", "PENGU", "SAHARA", "SYRUP", "BANANAS31", "VIRTUAL"]
DUST_THRESHOLD = 1.0  # $1

MAJOR_COINS = ["BTC", "ETH", "BNB", "SOL"]

ASSET_RULES = {
    "BTC": {"max_loss": -3.0},
    "ETH": {"max_loss": -3.0},
    "BNB": {"max_loss": -3.0},
    "DEFAULT": {"max_loss": -3.0},
}

# --- PEAK PRICE MEMORY FOR TRAILING STOP ---
PEAK_PRICES = {}
ATR_CACHE = {}

# --- TELEGRAM ---
def send_telegram_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"}
    try:
        requests.post(url, json=payload)
    except Exception as e:
        print(f"❌ Telegram failed: {e}")

# --- IO HELPERS ---
def load_positions(path):
    if path.exists():
        with open(path) as f:
            return json.load(f)
    return {}

def save_positions(data, path):
    temp_path = path.with_suffix('.tmp')
    with open(temp_path, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(temp_path, path)

def load_closed_positions():
    if CLOSED_POSITIONS_FILE.exists():
        with open(CLOSED_POSITIONS_FILE) as f:
            return json.load(f)
    return []

# --- INDICATORS ---
def fetch_atr(symbol, timeframe="15m", limit=20):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe, limit=limit)
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        atr = ta.atr(df.high, df.low, df.close, length=14).iloc[-1]
        ATR_CACHE[symbol] = atr
        return atr
    except Exception as e:
        print(f"❌ Failed ATR for {symbol}: {e}")
        return ATR_CACHE.get(symbol)

def calculate_volatility_multiplier(atr, entry):
    ratio = atr / entry
    if ratio > 0.04: return 2.5
    elif ratio > 0.02: return 2.0
    elif ratio > 0.01: return 1.5
    return 1.2

def is_uptrend(symbol):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, "15m", limit=20)
        closes = pd.Series([x[4] for x in ohlcv])
        return ta.ema(closes, 21).iloc[-1] > ta.ema(closes, 50).iloc[-1]
    except:
        return True

def get_position_age_factor(minutes_held, symbol):
    """
    Dynamically scale stop-loss tightness over time.
    - Returns a multiplier based on age of the position.
    - 1.0x for first hour, increases slowly to 2.0x after 4h+
    """
    if minutes_held < 60:
        return 1.0
    elif minutes_held < 120:
        return 1.05
    elif minutes_held < 180:
        return 1.1
    elif minutes_held < 240:
        return 1.8
    else:
        return 2.0

# --- POSITION MANAGEMENT ---
def validate_position(symbol, amount):
    base = symbol.split("/")[0]
    available = exchange.fetch_balance().get(base, {}).get("free", 0)
    return available >= amount * 0.95

def sell(symbol, base, amount):
    try:
        balance = exchange.fetch_balance()
        available = balance.get(base, {}).get("free", 0) * 0.998
        amount_prec = exchange.amount_to_precision(symbol, min(amount, available))
        order = exchange.create_market_sell_order(symbol, float(amount_prec))
        print(f"✅ Sold {symbol} ({amount_prec})")
        PEAK_PRICES.pop(symbol, None)
        return order, amount_prec
    except Exception as e:
        print(f"❌ SELL FAILURE: {symbol} - {e}")
        return None, None

# --- CORE EXIT LOGIC ---
def should_close_position(entry, current, minutes_held, symbol, info):
    base_asset = symbol.split("/")[0]
    asset_rule = ASSET_RULES.get(base_asset, ASSET_RULES["DEFAULT"])
    min_hold = asset_rule.get("min_hold", 30)
    max_loss = asset_rule.get("max_loss", -1.5)
    change_pct = (current - entry) / entry * 100

    # --- INSTANT EXIT CONDITIONS ---
    if any(b in base_asset for b in BLACKLIST):
        return "Blacklisted asset"
    if change_pct <= -3.0:
        return "Emergency stop loss (-3%)"
    if change_pct >= 3.0:
        return "Emergency take profit (+3%)"

    # --- 15-MIN GRACE PERIOD ---
    if minutes_held < 15:
        return None

    # --- MIN HOLD ENFORCEMENT ---
    if minutes_held < min_hold:
        if change_pct <= max_loss:
            return f"Emergency stop loss ({change_pct:.2f}%)"
        return None

    # --- FETCH ATR & VOLATILITY RULES ---
    atr = fetch_atr(symbol, "15m", limit=20)
    if not atr:
        return None

    volatility_multiplier = calculate_volatility_multiplier(atr, entry)
    base_sl = volatility_multiplier * (atr / entry) * 100
    time_factor = get_position_age_factor(minutes_held, symbol)
    effective_stop = min(base_sl * time_factor, max_loss, -1.5)
    volatility_target = min(8, 4.0 * (atr / entry) * 100)

    # --- TREND FILTER ---
    if not is_uptrend(symbol):
        if change_pct <= 0:
            return "Downtrend detected"

    # --- PROFIT LOCK AFTER 30 MIN ---
    if minutes_held > 30 and change_pct > 0.4:
        breakeven_stop = entry * 1.001
        if current < breakeven_stop:
            return "Profit lock triggered"

    # --- TRAILING STOP ---
    if change_pct > 1.5:
        if symbol not in PEAK_PRICES or current > PEAK_PRICES[symbol]:
            PEAK_PRICES[symbol] = current
        if current < PEAK_PRICES[symbol] * 0.995:
            return "Trailing stop hit (-0.5% from peak)"

    # --- DYNAMIC STOP LOSS ---
    if change_pct <= effective_stop:
        return f"Stop loss hit ({effective_stop:.2f}%)"

    # --- DYNAMIC TAKE PROFIT ---
    if change_pct >= volatility_target:
        return "Take profit hit"

    # --- TIME-BASED PROFIT TARGETS ---
    if 60 <= minutes_held < 120 and change_pct >= 1.8:
        return "Time profit target: +1.8% after 1h"
    if 120 <= minutes_held < 180 and change_pct >= 1.0:
        return "Time profit target: +1.2% after 2h"
    if 180 <= minutes_held < 240 and change_pct >= 0.5:
        return "Time profit target: +0.5% after 3h"

    # --- 4H EXIT WITH PROFIT ---
    if minutes_held >= 240 and change_pct >= 1.0:
        return "Scalp exit after 4h with profit"

    # --- 8H NO MOVEMENT EXIT ---
    if minutes_held >= 480 and -1 < change_pct < 1:
        return "No movement for 8h"

    return None


# --- MAIN BOT LOOP ---
def main():
    print("🚀 Sellbot starting with upgraded logic...")
    BASE_PATH.mkdir(parents=True, exist_ok=True)
    send_telegram_message("🔔 Enhanced Sellbot started successfully!")
    send_telegram_message(f"⚙️ Active Rules:\n- Blacklist: {', '.join(BLACKLIST)}\n- Asset Rules: {json.dumps(ASSET_RULES)}")

    initial_cleanup_done = False

    while True:
        open_positions = load_positions(OPEN_POSITIONS_FILE)
        closed_positions = load_closed_positions()
        updated_open_positions = {}

        # One-time validation/cleanup
        if not initial_cleanup_done:
            print("🧹 Running initial position validation...")
            validated_positions = {}
            for symbol, entries in open_positions.items():
                if isinstance(entries, dict):
                    entries = [entries]
                valid_entries = []
                for info in entries:
                    base_asset = symbol.split("/")[0]
                    if any(b in base_asset for b in BLACKLIST):
                        print(f"  ⏭️ Removing blacklisted: {symbol}")
                        continue
                    amount = info["amount"]
                    if validate_position(symbol, amount):
                        valid_entries.append(info)
                    else:
                        print(f"  🧹 Removing invalid position: {symbol}")
                if valid_entries:
                    validated_positions[symbol] = valid_entries
            if validated_positions != open_positions:
                save_positions(validated_positions, OPEN_POSITIONS_FILE)
                removed = sum(len(open_positions[s]) for s in open_positions) - sum(len(validated_positions[s]) for s in validated_positions)
                print(f"🧹 Removed {removed} invalid positions")
                send_telegram_message(f"🧹 Removed {removed} positions during startup cleanup")
            initial_cleanup_done = True
            open_positions = validated_positions

        print(f"🔍 Checking {len(open_positions)} open positions...")
        for symbol, entries in open_positions.items():
            updated_entries = []

            if isinstance(entries, dict):
                entries = [entries]

            for info in entries:
                try:
                    entry = info["entry_price"]
                    amount = info["amount"]
                    ts = datetime.fromisoformat(info["timestamp"])
                    if ts.tzinfo is None:
                        ts = ts.replace(tzinfo=timezone.utc)
                    now = datetime.now(timezone.utc)
                    mins_held = (now - ts).total_seconds() / 60

                    ticker = exchange.fetch_ticker(symbol)
                    current_price = ticker["last"]
                    position_value = amount * current_price

                    if position_value < DUST_THRESHOLD:
                        print(f"  🧹 Removing dust position: {symbol} (Value: ${position_value:.2f})")
                        continue
                    if not validate_position(symbol, amount):
                        print(f"  🧹 Removing invalid position: {symbol}")
                        continue

                    reason = should_close_position(entry, current_price, mins_held, symbol, info)
                    if reason:
                        print(f"  🔻 Closing {symbol}: {reason}")
                        base = symbol.split("/")[0]
                        order, amount_sold = sell(symbol, base, amount)
                        if order and amount_sold:
                            profit_pct = (current_price - entry) / entry * 100
                            closed_record = {
                                "symbol": symbol,
                                "entry_price": entry,
                                "exit_price": current_price,
                                "amount_sold": amount_sold,
                                "timestamp_open": info["timestamp"],
                                "timestamp_close": now.isoformat(),
                                "reason": reason,
                                "pnl_pct": round(profit_pct, 2)
                            }
                            closed_positions.append(closed_record)
                            msg = (
                                f"🔻 *SOLD* {symbol}\n"
                                f"⚡️ Price: ${current_price:.4f}\n"
                                f"📊 PnL: {profit_pct:.2f}%\n"
                                f"⏱ Held: {mins_held:.1f} minutes\n"
                                f"📌 Reason: {reason}"
                            )
                            send_telegram_message(msg)
                        else:
                            if validate_position(symbol, amount):
                                print(f"  ⚠️ Keeping {symbol} (temporary sell failure)")
                                updated_entries.append(info)
                            else:
                                print(f"  🧹 Removing {symbol} (position invalid after sell attempt)")
                    else:
                        updated_entries.append(info)

                except Exception as e:
                    print(f"❌ CRITICAL ERROR: {symbol} - {e}\n{traceback.format_exc()}")
                    if validate_position(symbol, info.get("amount", 0)):
                        updated_entries.append(info)
                    else:
                        print(f"  🧹 Removing {symbol} due to error")

            if updated_entries:
                updated_open_positions[symbol] = updated_entries

        save_positions(updated_open_positions, OPEN_POSITIONS_FILE)
        if closed_positions:
            with open(CLOSED_POSITIONS_FILE, "w") as f:
                json.dump(closed_positions, f, indent=2)
            print(f"💾 Saved {len(closed_positions)} closed positions")

        print(f"🔄 Cycle complete: {len(updated_open_positions)} open, {len(closed_positions)} closed")
        print("😴 Sleeping fr 5 minutes...")
        time.sleep(300)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("🛑 Script terminated by user")
    except Exception as e:
        error_msg = f"🚨 *SELLBOT CRASHED*:\n```\n{str(e)}\n```"
        print(f"💥 UNHANDLED EXCEPTION: {e}\n{traceback.format_exc()}")
        send_telegram_message(error_msg)
