import ccxt
import json
import time
from dotenv import load_dotenv
import os
import requests

load_dotenv()
API_KEY = os.getenv("BINANCE_API_KEY")
API_SECRET = os.getenv("BINANCE_SECRET")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

exchange = ccxt.binance({
    'apiKey': API_KEY,
    'secret': API_SECRET,
    'enableRateLimit': True,
    'options': {'defaultType': 'future'}
})
exchange.load_markets()

RANKED_SIGNALS = "/root/trading-bot/logs/ranked_signals.jsonl"
OPEN_POSITIONS = "/root/trading-bot/logs/open_futures_positions.json"

ALLOWED_REGIME = "downtrend"
LEVERAGE = 3
TRADE_SIZE = 30  # USDT per short
TP_PCT = 0.03    # 3% take profit
SL_PCT = 0.03    # 3% stop loss

def send_telegram(msg):
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        requests.get(url, params={"chat_id": TELEGRAM_CHAT_ID, "text": msg})
    except Exception as e:
        print(f"Telegram error: {e}")

def load_signals():
    try:
        with open(RANKED_SIGNALS) as f:
            return [json.loads(line) for line in f if line.strip()]
    except Exception as e:
        print(f"Signal load error: {e}")
        return []

def load_open_positions():
    try:
        with open(OPEN_POSITIONS) as f:
            return json.load(f)
    except:
        return {}

def save_open_positions(positions):
    try:
        with open(OPEN_POSITIONS, "w") as f:
            json.dump(positions, f, indent=2)
    except Exception as e:
        print(f"Position save error: {e}")

def place_short(symbol, size):
    try:
        exchange.set_leverage(LEVERAGE, symbol)
        price = exchange.fetch_ticker(symbol)['last']
        qty = size / price
        qty = float(exchange.amount_to_precision(symbol, qty))
        order = exchange.create_market_sell_order(symbol, qty)
        msg = f"🔴 Shorted {symbol} | {qty:.5f} contracts @ {price:.4f} (size: {size} USDT, lev: {LEVERAGE}x)"
        print(msg)
        send_telegram(msg)
        return order, price, qty
    except Exception as e:
        msg = f"❌ Failed to short {symbol}: {e}"
        print(msg)
        send_telegram(msg)
        return None, None, None

def close_position(symbol, amount, reason):
    try:
        order = exchange.create_market_buy_order(symbol, amount)
        msg = f"🟢 Closed {symbol} SHORT | {amount:.5f} contracts ({reason})"
        print(msg)
        send_telegram(msg)
        return order
    except Exception as e:
        msg = f"❌ Error closing {symbol} short: {e}"
        print(msg)
        send_telegram(msg)
        return None

def main():
    print("🚀 Futures bot starting...")
    while True:
        signals = load_signals()
        open_positions = load_open_positions()
        updated = False

        # Open new shorts if signal
        for sig in signals:
            if sig.get("regime") != ALLOWED_REGIME:
                continue
            symbol = sig["symbol"]
            if symbol in open_positions:
                continue  # Already short

            order, price, qty = place_short(symbol, TRADE_SIZE)
            if order:
                open_positions[symbol] = {
                    "entry_price": price,
                    "amount": qty,
                    "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S")
                }
                updated = True

        # Check for TP/SL
        to_close = []
        for symbol, pos in open_positions.items():
            try:
                price = exchange.fetch_ticker(symbol)['last']
                entry = pos["entry_price"]
                amt = pos["amount"]

                pnl_pct = (entry - price) / entry
                # For shorts: TP when price drops, SL when price rises
                if pnl_pct >= TP_PCT:
                    close_position(symbol, amt, f"TP {TP_PCT*100:.1f}%")
                    to_close.append(symbol)
                elif pnl_pct <= -SL_PCT:
                    close_position(symbol, amt, f"SL {SL_PCT*100:.1f}%")
                    to_close.append(symbol)
            except Exception as e:
                print(f"TP/SL check error {symbol}: {e}")

        # Remove closed positions
        for symbol in to_close:
            if symbol in open_positions:
                del open_positions[symbol]
                updated = True

        if updated:
            save_open_positions(open_positions)

        print("Sleeping 180s before next check...")
        time.sleep(180)

if __name__ == "__main__":
    main()
