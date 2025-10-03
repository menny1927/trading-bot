import ccxt
import time
import json
from datetime import datetime
from pathlib import Path
from dotenv import load_dotenv
import os
import pandas as pd
import pandas_ta as ta
import numpy as np

# Load environment variables
load_dotenv()

# Setup exchange
exchange = ccxt.binance({
    'apiKey': os.getenv("BINANCE_API_KEY"),
    'secret': os.getenv("BINANCE_SECRET"),
    'enableRateLimit': True,
    'options': {'defaultType': 'spot'}
})

# Configuration
STABLECOINS = {"USDT", "USDC", "DAI", "TUSD", "BUSD", "FDUSD", "EUR", "GBP"}
BLACKLIST = {"MUBARAK", "PNUT", "PENGU", "SAHARA", "SYRUP", "BANANAS31", "VIRTUAL"}
LOG_PATH = Path("/root/trading-bot/logs/signals.log")
SIGNALS_FILE = Path("/root/trading-bot/logs/signals.jsonl")
LOG_PATH.parent.mkdir(parents=True, exist_ok=True)

# Performance parameters
BATCH_SIZE = 80
SLEEP_BETWEEN_BATCHES = 45
DEBUG_MODE = True

def log_message(message):
    timestamp = datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')
    full_msg = f"[{timestamp}] {message}"
    print(full_msg)
    with open(LOG_PATH, "a") as log_file:
        log_file.write(full_msg + "\n")

def fetch_ohlcv(symbol, timeframe="15m", limit=100):
    try:
        ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
        if not ohlcv or len(ohlcv) < 30:
            log_message(f"⚠️ Insufficient data for {symbol}: {len(ohlcv) if ohlcv else 0} candles")
            return None
        df = pd.DataFrame(ohlcv, columns=["timestamp", "open", "high", "low", "close", "volume"])
        df['timestamp'] = pd.to_datetime(df['timestamp'], unit='ms')
        return df
    except ccxt.RequestTimeout:
        log_message(f"⌛ Timeout fetching {symbol}, retrying later")
        return None
    except Exception as e:
        log_message(f"❌ Error fetching {symbol}: {str(e)}")
        return None

def calculate_indicators(df):
    try:
        # Bollinger Bands (with bfill)
        bb = ta.bbands(df['close'], length=10, std=1.5)
        df['basis'] = bb['BBM_10_1.5'].bfill()
        df['lower'] = bb['BBL_10_1.5'].bfill()

        # RSI (with fillna for early candles)
        df['rsi'] = ta.rsi(df['close'], length=14).fillna(50)

        # StochRSI with zero-division protection
        rsi_min = df['rsi'].rolling(14).min()
        rsi_max = df['rsi'].rolling(14).max()
        stoch_rsi = np.where(
            (rsi_max - rsi_min) > 0,
            (df['rsi'] - rsi_min) / (rsi_max - rsi_min),
            0.5
        )
        df['k'] = pd.Series(stoch_rsi).rolling(3).mean() * 100
        df['d'] = df['k'].rolling(3).mean()

        # Volume and volatility
        df['vol_avg'] = df['volume'].rolling(20).mean().fillna(df['volume'].mean())
        df['atr'] = ta.atr(df['high'], df['low'], df['close'], length=14).bfill()

        # Trend indicators
        df['sma_50'] = df['close'].rolling(50).mean().bfill()
        df['ema_20'] = df['close'].ewm(span=20, adjust=False).mean().bfill()
        df['trend_strength'] = np.where(
            df['sma_50'] > 0,
            (df['close'] - df['sma_50']) / df['sma_50'],
            0
        )

        return df
    except Exception as e:
        log_message(f"❌ Indicator error: {str(e)}")
        return None


def classify_market_regime(df):
    """Improved regime detection with NaN handling"""
    if len(df) < 50:
        return "uncertain"
    try:
        last = df.iloc[-1]
        # Handle potential NaN values
        if any(np.isnan([last['close'], last['sma_50'], last['ema_20'], last['trend_strength']])):
            return "uncertain"
        if (last['close'] > last['sma_50'] and last['close'] > last['ema_20'] and last['trend_strength'] > 0.005):
            return "uptrend"
        if (last['close'] < last['sma_50'] and last['close'] < last['ema_20'] and last['trend_strength'] < -0.005):
            return "downtrend"
        if abs(last['trend_strength']) < 0.01:
            return "sideways"
        return "uncertain"
    except:
        return "uncertain"

def clean_symbol(symbol):
    base = symbol.split("/")[0]
    return f"{base}/USDC"

def generate_signal(symbol, df):
    base = symbol.split("/")[0]
    if base in BLACKLIST:
        if DEBUG_MODE:
            log_message(f"⏭️ Skipping blacklisted: {symbol}")
        return None

    try:
        # Ensure we have enough data
        if len(df) < 30:
            return None

        last = df.iloc[-1]
        prev = df.iloc[-2]
        two_ago = df.iloc[-3] if len(df) > 2 else prev

        # Market regime detection with fallback
        try:
            regime = classify_market_regime(df)
        except:
            regime = "uncertain"
        downtrend = regime == "downtrend"

        # Calculate metrics with safe division
        vol_ratio = last['volume'] / last['vol_avg'] if last['vol_avg'] > 0 else 1
        volatility_ratio = last['atr'] / last['close'] if last['close'] > 0 else 0

        # Pattern 1: Uptrend/Sideways Mean Reversion
        pattern1 = (
            regime in ["uptrend", "sideways"] and
            last['low'] <= last['lower'] * 1.005 and
            last['k'] > last['d'] and
            prev['k'] < prev['d'] and
            last['k'] < 35 and
            vol_ratio > 1.3 and
            last['rsi'] < 45 and
            volatility_ratio > 0.0025
        )

        # Pattern 2: Counter-trend bounce (fixed hammer detection)
        body_size = abs(last['close'] - last['open'])
        lower_wick = (last['open'] - last['low']) if last['close'] > last['open'] else (last['close'] - last['low'])
        upper_wick = (last['high'] - last['close']) if last['close'] > last['open'] else (last['high'] - last['open'])

        is_hammer = (
            body_size > 0 and
            lower_wick > 2 * body_size and
            lower_wick > 2 * upper_wick
        )

        pattern2 = (
            downtrend and
            last['close'] > last['open'] and
            is_hammer and
            (last['low'] < prev['low']) and
            (last['close'] > prev['close']) and
            vol_ratio > 1.8 and
            last['k'] < 30 and
            last['k'] > last['d'] and
            last['k'] > prev['k']
        )

        if pattern1:
            signal = {
                "symbol": clean_symbol(symbol),
                "timestamp": last['timestamp'].strftime('%Y-%m-%dT%H:%M:%S'),
                "price": round(last['close'], 6),
                "volume_ratio": round(vol_ratio, 2),
                "rsi": round(last['rsi'], 1),
                "volatility": round(volatility_ratio, 4),
                "stoch_k": round(last['k'], 1),
                "pattern": 1,
                "regime": regime
            }
            log_message(f"✅ Signal: {symbol} (P1 | {regime} | RSI:{last['rsi']:.1f} K:{last['k']:.1f})")
            return signal

        elif pattern2:
            signal = {
                "symbol": clean_symbol(symbol),
                "timestamp": last['timestamp'].strftime('%Y-%m-%dT%H:%M:%S'),
                "price": round(last['close'], 6),
                "volume_ratio": round(vol_ratio, 2),
                "rsi": round(last['rsi'], 1),
                "volatility": round(volatility_ratio, 4),
                "stoch_k": round(last['k'], 1),
                "pattern": 2,
                "regime": regime
            }
            log_message(f"🔄 Signal: {symbol} (P2 | {regime} | RSI:{last['rsi']:.1f} K:{last['k']:.1f})")
            return signal

        elif DEBUG_MODE:
            log_message(f"⏩ No signal: {symbol} | {regime} | RSI:{last['rsi']:.1f} K:{last['k']:.1f}")

    except Exception as e:
        log_message(f"❌ Signal error for {symbol}: {str(e)}")
    return None

def save_signal(signal):
    try:
        with open(SIGNALS_FILE, "a") as f:
            f.write(json.dumps(signal) + "\n")
    except Exception as e:
        log_message(f"❌ Failed to save signal: {str(e)}")

def run_scan():
    log_message("🚀 Starting signal scan cycle")
    try:
        markets = exchange.load_markets()
        symbols = [s for s in markets 
                  if markets[s]['active'] 
                  and "/USDC" in s
                  and s.split("/")[0] not in BLACKLIST
                  and not any(stable in s.split("/")[0] for stable in STABLECOINS)]
        log_message(f"📊 Scanning {len(symbols)} active USDC pairs")
        for i in range(0, len(symbols), BATCH_SIZE):
            batch = symbols[i:i+BATCH_SIZE]
            log_message(f"🔍 Batch {i+1}-{min(i+BATCH_SIZE, len(symbols))}: {len(batch)} pairs")
            for symbol in batch:
                try:
                    df = fetch_ohlcv(symbol)
                    if df is None:
                        continue
                    df = calculate_indicators(df)
                    if df is None:
                        continue
                    signal = generate_signal(symbol, df)
                    if signal:
                        save_signal(signal)
                except Exception as e:
                    log_message(f"💥 Processing error for {symbol}: {str(e)}")
            log_message(f"😴 Sleeping {SLEEP_BETWEEN_BATCHES}s")
            time.sleep(SLEEP_BETWEEN_BATCHES)
    except Exception as e:
        log_message(f"💥 CRITICAL SCAN ERROR: {str(e)}")
        return False
    log_message("✅ Scan cycle completed")
    return True

def emergency_fallback():
    log_message("⚠️ ACTIVATING EMERGENCY SIGNAL MODE")
    top_symbols = [
        "BTC/USDC", "ETH/USDC", "BNB/USDC", "SOL/USDC", "XRP/USDC",
        "DOGE/USDC", "TON/USDC", "ADA/USDC", "AVAX/USDC", "DOT/USDC"
    ]
    for symbol in top_symbols:
        try:
            df = fetch_ohlcv(symbol)
            if df is None:
                continue
            last = df.iloc[-1]
            signal = {
                "symbol": clean_symbol(symbol),
                "timestamp": datetime.utcnow().strftime('%Y-%m-%dT%H:%M:%S'),
                "price": round(last['close'], 6),
                "volume_ratio": 1.0,
                "rsi": 0,
                "volatility": 0,
                "stoch_k": 0,
                "pattern": 99,
                "emergency": True
            }
            save_signal(signal)
            log_message(f"⚠️ EMERGENCY SIGNAL: {symbol}")
        except:
            continue
    return True

def main():
    no_signal_count = 0
    while True:
        success = run_scan()
        if success:
            try:
                with open(SIGNALS_FILE, "r") as f:
                    lines = f.readlines()
                    if lines:
                        last_signal_time = json.loads(lines[-1])['timestamp']
                        log_message(f"📩 Last signal at {last_signal_time}")
                        no_signal_count = 0
                        continue
            except:
                pass
        no_signal_count += 1
        log_message(f"⚠️ No signals detected ({no_signal_count} consecutive scans)")
        if no_signal_count >= 8:
            emergency_fallback()
            no_signal_count = 0
        log_message(f"⏳ Waiting 5 minutes before next cycle")
        time.sleep(300)

if __name__ == "__main__":
    main()
