import ccxt
import json
import time
import os
import math
from datetime import datetime
from dotenv import load_dotenv
load_dotenv()

RANKED_SIGNALS = "/root/trading-bot/logs/ranked_signals.jsonl"
GRID_STATE_FILE = "/root/trading-bot/logs/grid_state.json"
ALLOWED_REGIME = "sideways"

API_KEY = os.getenv("BINANCE_API_KEY")
API_SECRET = os.getenv("BINANCE_SECRET")

exchange = ccxt.binance({
    'apiKey': API_KEY,
    'secret': API_SECRET,
    'enableRateLimit': True,
    'options': {'defaultType': 'spot'}
})
exchange.load_markets()

GRID_LEVELS = 7           # Odd number for symmetrical grid
GRID_RANGE_PCT = 0.04      # +/-4% from signal price
BASE_AMOUNT = 15           # USDC amount per grid order
SLEEP_SEC = 300            # Reduce API calls
MIN_PROFIT_PCT = 0.005     # 0.5% min profit per grid level

def load_signals():
    try:
        with open(RANKED_SIGNALS) as f:
            return [json.loads(line) for line in f if line.strip()]
    except FileNotFoundError:
        return []
    except json.JSONDecodeError as e:
        print(f"JSON error: {e}")
        return []

def load_grid_state():
    try:
        if os.path.exists(GRID_STATE_FILE):
            with open(GRID_STATE_FILE) as f:
                return json.load(f)
    except Exception as e:
        print(f"State load error: {e}")
    return {}

def save_grid_state(state):
    try:
        with open(GRID_STATE_FILE, "w") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"State save error: {e}")

def calculate_grid_prices(price):
    min_price = price * (1 - GRID_RANGE_PCT)
    max_price = price * (1 + GRID_RANGE_PCT)
    return [
        min_price + i * (max_price - min_price) / (GRID_LEVELS - 1)
        for i in range(GRID_LEVELS)
    ]

def setup_grid(symbol, price):
    grid = []
    grid_prices = calculate_grid_prices(price)
    market = exchange.market(symbol)
    
    for grid_price in grid_prices:
        base_amount = BASE_AMOUNT / grid_price
        # Apply exchange lot precision
        base_amount = float(exchange.amount_to_precision(symbol, base_amount))
        
        if grid_price < price:
            grid.append({
                "side": "buy",
                "price": round(grid_price, 8),
                "base_amount": base_amount,
                "status": "pending",
                "order_id": None
            })
        else:
            # Ensure profitable sells
            sell_price = max(grid_price, price * (1 + MIN_PROFIT_PCT))
            grid.append({
                "side": "sell",
                "price": round(sell_price, 8),
                "base_amount": base_amount,
                "status": "pending",
                "order_id": None
            })
    return grid

def cancel_all_grid_orders(symbol, grid):
    for level in grid:
        if level["order_id"]:
            try:
                exchange.cancel_order(level["order_id"], symbol)
                print(f"Cancelled {level['side']} order {level['order_id']}")
                level["status"] = "cancelled"
                level["order_id"] = None
            except ccxt.OrderNotFound:
                level["status"] = "cancelled"
                level["order_id"] = None
            except Exception as e:
                print(f"Cancel error: {type(e).__name__} {e}")

def get_balance(currency):
    try:
        balance = exchange.fetch_balance()
        return balance[currency]['free'] if currency in balance else 0
    except Exception as e:
        print(f"Balance error: {e}")
        return 0

def place_order(symbol, level):
    try:
        market = exchange.market(symbol)
        params = {'type': 'limit'}
        
        if level["side"] == "buy":
            # Check quote currency balance
            quote_bal = get_balance(market['quote'])
            if quote_bal < BASE_AMOUNT:
                return False
                
            order = exchange.create_limit_buy_order(
                symbol, level["base_amount"], level["price"], params
            )
            level["order_id"] = order['id']
            level["status"] = "open"
            print(f"Placed buy: {level['base_amount']} @ {level['price']}")
            return True
            
        else:  # Sell order
            # Check base currency balance
            base_bal = get_balance(market['base'])
            if base_bal < level["base_amount"]:
                return False
                
            order = exchange.create_limit_sell_order(
                symbol, level["base_amount"], level["price"], params
            )
            level["order_id"] = order['id']
            level["status"] = "open"
            print(f"Placed sell: {level['base_amount']} @ {level['price']}")
            return True
            
    except ccxt.InsufficientFunds:
        level["status"] = "insufficient_funds"
    except Exception as e:
        print(f"Order error: {type(e).__name__} {e}")
    return False

def check_filled_orders(symbol, grid):
    updated = False
    for level in grid:
        if level["status"] == "open" and level["order_id"]:
            try:
                order = exchange.fetch_order(level["order_id"], symbol)
                if order["status"] == "closed":
                    level["status"] = "filled"
                    print(f"Filled {level['side']} @ {level['price']}")
                    updated = True
            except ccxt.OrderNotFound:
                level["status"] = "filled"
                updated = True
            except Exception as e:
                print(f"Order check error: {e}")
    return updated

def reconcile_orders(symbol, grid):
    """Match existing orders with grid state"""
    try:
        open_orders = exchange.fetch_open_orders(symbol)
        for order in open_orders:
            for level in grid:
                # Match by price and side
                if (math.isclose(float(order['price']), level['price'], rel_tol=1e-5) and
                    order['side'] == level['side'] and
                    level['status'] == 'pending'):
                    level["order_id"] = order['id']
                    level["status"] = "open"
                    print(f"Reconciled: {order['id']}")
    except Exception as e:
        print(f"Reconcile error: {e}")

def manage_grid(symbol, grid):
    """Handle all grid operations for one symbol"""
    # Reconcile with exchange first
    reconcile_orders(symbol, grid)
    
    # Check for filled orders
    check_filled_orders(symbol, grid)
    
    # Place pending orders
    placed = False
    for level in grid:
        if level["status"] == "pending" and not level["order_id"]:
            if place_order(symbol, level):
                placed = True
                time.sleep(0.5)  # Rate limit
    

def main():
    grid_state = load_grid_state()
    
    while True:
        start_time = time.time()
        signals = load_signals()
        current_symbols = [s["symbol"] for s in signals 
                          if s.get("regime") == ALLOWED_REGIME]
        
        # Process active grids
        for symbol in list(grid_state.keys()):
            if symbol not in current_symbols:
                print(f"Removing grid: {symbol}")
                cancel_all_grid_orders(symbol, grid_state[symbol])
                del grid_state[symbol]
            else:
                manage_grid(symbol, grid_state[symbol])
        
        # Add new grids
        for sig in signals:
            if sig.get("regime") != ALLOWED_REGIME:
                continue
            symbol = sig["symbol"]
            price = float(sig["price"])
            
            if symbol not in grid_state:
                print(f"Creating grid: {symbol} @ {price}")
                grid_state[symbol] = setup_grid(symbol, price)
                save_grid_state(grid_state)
        
        # Save state and sleep
        save_grid_state(grid_state)
        elapsed = time.time() - start_time
        sleep_time = max(5, SLEEP_SEC - elapsed)
        print(f"Cycle complete. Sleeping {sleep_time:.1f}s")
        time.sleep(sleep_time)

if __name__ == "__main__":
    main()
