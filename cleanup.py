import ccxt
import json
from pathlib import Path
from dotenv import load_dotenv
import os

# Load environment variables from the correct location
load_dotenv('/root/trading-bot/.env')  # Explicit path to your .env file

# Initialize exchange
exchange = ccxt.binance({
    'apiKey': os.getenv("BINANCE_API_KEY"),
    'secret': os.getenv("BINANCE_SECRET"),
    'enableRateLimit': True
})

# Paths
BASE_PATH = Path("/root/trading-bot/logs")
OPEN_POSITIONS_FILE = BASE_PATH / "open_positions_log.json"

def clean_open_positions():
    # Load current open positions
    if not OPEN_POSITIONS_FILE.exists():
        print("❌ No open positions file found")
        return
        
    with open(OPEN_POSITIONS_FILE) as f:
        open_positions = json.load(f)
    
    # Get actual balances
    try:
        actual_balances = exchange.fetch_balance()
    except Exception as e:
        print(f"❌ Failed to fetch balance: {e}")
        return
    
    # Create cleaned positions list
    cleaned_positions = {}
    removed_count = 0
    
    for symbol, info in open_positions.items():
        try:
            base = symbol.split("/")[0]
            amount = info["amount"]
            
            # Check if we actually hold this position
            if base in actual_balances:
                available = actual_balances[base]["free"]
                # 5% tolerance for rounding differences
                if available >= amount * 0.95:
                    cleaned_positions[symbol] = info
                    continue
            
            print(f"🧹 Removing invalid position: {symbol} ({amount} {base})")
            removed_count += 1
        except Exception as e:
            print(f"❌ Error processing {symbol}: {e}")
            # Keep position if we can't process it
            cleaned_positions[symbol] = info
    
    # Save cleaned positions
    with open(OPEN_POSITIONS_FILE, "w") as f:
        json.dump(cleaned_positions, f, indent=2)
    
    print(f"✅ Removed {removed_count} invalid positions")
    print(f"💾 Saved {len(cleaned_positions)} valid positions")

if __name__ == "__main__":
    print("🧹 Starting position cleanup...")
    clean_open_positions()
    print("✅ Cleanup complete!")
