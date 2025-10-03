import ccxt
import json
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv
import os

# Load environment variables
load_dotenv('/root/trading-bot/.env')

# Initialize exchange
exchange = ccxt.binance({
    'apiKey': os.getenv("BINANCE_API_KEY"),
    'secret': os.getenv("BINANCE_SECRET"),
    'enableRateLimit': True
})

# Absolute paths
BASE_PATH = Path("/root/trading-bot/logs")
OPEN_POSITIONS_FILE = BASE_PATH / "open_positions_log.json"
MIN_POSITION_VALUE = 5.0  # Minimum position value to include

def rebuild_open_positions():
    """Rebuild open positions log from actual account balance"""
    print("🔁 Rebuilding open positions log...")
    
    # Fetch current balance
    balance = exchange.fetch_balance()
    total = balance['total']
    
    # Create new positions dictionary
    new_positions = {}
    
    # Get current prices
    tickers = exchange.fetch_tickers()
    
    # Get USDT/USDC conversion rate
    usdt_usdc_rate = 1.0
    if "USDT/USDC" in tickers:
        usdt_usdc_rate = tickers["USDT/USDC"]['last']
    elif "USDC/USDT" in tickers:
        usdt_usdc_rate = 1 / tickers["USDC/USDT"]['last'] if tickers["USDC/USDT"]['last'] else 1.0
    
    for coin, amount in total.items():
        if amount <= 0:
            continue
            
        # Skip stablecoins
        if coin in ['USDC', 'USDT', 'BUSD', 'DAI', 'FDUSD', 'TUSD']:
            continue
            
        # Create symbols to check
        symbol_usdc = f"{coin}/USDC"
        symbol_usdt = f"{coin}/USDT"
        
        # Find price
        price = None
        
        # Check direct USDC pair
        if symbol_usdc in tickers and tickers[symbol_usdc]['last'] is not None:
            price = tickers[symbol_usdc]['last']
        # Check USDT pair and convert to USDC
        elif symbol_usdt in tickers and tickers[symbol_usdt]['last'] is not None:
            price = tickers[symbol_usdt]['last'] * usdt_usdc_rate
        else:
            print(f"❓ No price found for {coin}, skipping")
            continue
            
        # Calculate position value
        position_value = amount * price
        
        # Skip small positions
        if position_value < MIN_POSITION_VALUE:
            print(f"  🧹 Skipping {coin}: ${position_value:.2f} (< ${MIN_POSITION_VALUE})")
            continue
            
        print(f"  ✅ Adding {symbol_usdc}: {amount} {coin} @ ${price:.4f} (Value: ${position_value:.2f})")
        
        # Add to positions
        new_positions[symbol_usdc] = {
            "entry_price": price,
            "amount": amount,
            "timestamp": datetime.now(timezone.utc).isoformat()
        }
    
    # Save new positions
    with open(OPEN_POSITIONS_FILE, 'w') as f:
        json.dump(new_positions, f, indent=2)
    
    print(f"💾 Saved {len(new_positions)} positions to {OPEN_POSITIONS_FILE}")

if __name__ == "__main__":
    rebuild_open_positions()
