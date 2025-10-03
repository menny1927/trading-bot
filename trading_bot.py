import ccxt
import time
import json
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
import os
import requests

# --- ENV ---
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
BINANCE_API_KEY = os.getenv("BINANCE_API_KEY")
BINANCE_SECRET = os.getenv("BINANCE_SECRET")

# --- TELEGRAM ---
def send_telegram_message(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    params = {"chat_id": TELEGRAM_CHAT_ID, "text": message}
    try:
        requests.get(url, params=params)
    except Exception as e:
        print(f"Telegram send message exception: {e}")

# --- PATHS ---
RANKED_SIGNALS_FILE = Path("logs/ranked_signals.jsonl")
OPEN_POSITIONS_FILE = Path("logs/open_positions_log.json")

MIN_BALANCE_USDC = 15
SLEEP_SECONDS = 180  # 3 minutes

# --- CORRELATION GROUPS ---
CORRELATION_GROUPS = {
    "AI": ["FET", "AGIX", "OCEAN"],
    "MEME": ["PEPE", "DOGE", "SHIB", "BONK"],
    "L1": ["SOL", "AVAX", "ADA", "DOT"]
}

# --- EXCHANGE ---
exchange = ccxt.binance({
    'apiKey': BINANCE_API_KEY,
    'secret': BINANCE_SECRET,
    'enableRateLimit': True,
})

# --- LOADERS ---
def load_open_positions():
    try:
        with open(OPEN_POSITIONS_FILE, "r") as f:
            return json.load(f)
    except:
        return {}

def save_open_positions(data):
    with open(OPEN_POSITIONS_FILE, "w") as f:
        json.dump(data, f, indent=2)

def load_ranked_signals():
    try:
        with open(RANKED_SIGNALS_FILE, "r") as f:
            return [json.loads(line) for line in f.readlines()]
    except:
        return []

def get_usdc_balance(retries=3, delay=5):
    for attempt in range(retries):
        try:
            balance = exchange.fetch_balance()
            return balance.get("USDC", {}).get("free", 0)
        except ccxt.RequestTimeout:
            print(f"⚠️ Timeout fetching balance. Attempt {attempt + 1}/{retries}. Retrying in {delay}s...")
            time.sleep(delay)
        except Exception as e:
            print(f"❌ Failed to fetch USDC balance: {e}")
            break
    return 0

# --- VOLATILITY-BASED SIZING ---
def calculate_trade_size(symbol):
    """Volatility-based USDC position sizing."""
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, "15m", limit=20)
        highs = [x[2] for x in ohlcv]
        lows = [x[3] for x in ohlcv]
        atr = (sum(highs) - sum(lows)) / len(ohlcv)
        current_price = exchange.fetch_ticker(symbol)['last']
        volatility_ratio = atr / current_price
        if volatility_ratio > 0.03: return 35  # Smaller size for volatile assets
        elif volatility_ratio < 0.01: return 65  # Larger size for stable assets
        return 50
    except Exception as e:
        print(f"❌ Volatility sizing error for {symbol}: {e}")
        return 50

# --- ORDER ---
def buy(symbol, usdc_amount):
    try:
        market = exchange.market(symbol)
        price = exchange.fetch_ticker(symbol)["ask"]
        amount = usdc_amount / price
        order = exchange.create_market_buy_order(symbol, amount)
        return order, price
    except Exception as e:
        print(f"Error buying {symbol}: {e}")
        return None, None

# --- MAIN LOOP ---
# --- MAIN LOOP ---
def main():
    print("🚀 Trading bot starting...")
    while True:

        usdc_balance = get_usdc_balance()
        if usdc_balance < MIN_BALANCE_USDC:
            print("🛑 Not enough USDC to continue buying.")
            time.sleep(SLEEP_SECONDS)
            continue

        signals = load_ranked_signals()
        open_positions = load_open_positions()

        for signal in signals:
            if signal.get("regime") != "uptrend":
                continue  # Only trade uptrend signals
           
            symbol = signal["symbol"]
            asset = symbol.split("/")[0]
            signal_time = signal["timestamp"]

            # --- CORRELATION FILTER ---
            skip = False
            for group, assets in CORRELATION_GROUPS.items():
                if asset in assets:
                    if any(a in open_positions for a in assets if a != asset):
                        print(f"⏭️ Skipping {symbol} (correlation group: {group})")
                        skip = True
                        break
            if skip:
                continue

            # --- REBUY LOGIC ---
            if symbol in open_positions:
                existing_entries = open_positions[symbol]

                # Convert old dict format to list
                if isinstance(existing_entries, dict):
                    existing_entries = [existing_entries]
                    open_positions[symbol] = existing_entries

                # Prevent more than 2 active entries
                if len(existing_entries) >= 2:
                    print(f"⏭️ Skipping {symbol} (already 2 active positions)")
                    continue

                # Check if signal is newer than the latest entry
                latest_time = max(e["timestamp"] for e in existing_entries)
                if signal_time <= latest_time:
                    continue

            # --- SIZING & BALANCE CHECK ---
            trade_size = calculate_trade_size(symbol)
            usdc_balance = get_usdc_balance()
            if usdc_balance < trade_size:
                print(f"🛑 Not enough USDC for {symbol} (needed: {trade_size})")
                break

            # --- BUY ---
            order, price = buy(symbol, trade_size)
            if order:
                new_entry = {
                    "entry_price": price,
                    "amount": order['filled'],
                    "timestamp": datetime.utcnow().isoformat(timespec='seconds')
                }

                if symbol in open_positions:
                    open_positions[symbol].append(new_entry)
                else:
                    open_positions[symbol] = [new_entry]

                save_open_positions(open_positions)
                send_telegram_message(f"✅ Bought {symbol} at {price:.4f} USDC (size: {trade_size})")

        print(f"🕒 Sleeping {SLEEP_SECONDS}s before next scan...")
        time.sleep(SLEEP_SECONDS)

if __name__ == "__main__":
    main()
