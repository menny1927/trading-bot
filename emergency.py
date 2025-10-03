import ccxt
import os
from dotenv import load_dotenv

load_dotenv()

# Exchange setup
exchange = ccxt.binance({
    'apiKey': os.getenv('BINANCE_API_KEY'),
    'secret': os.getenv('BINANCE_SECRET'),
})

exchange.load_markets()

# Fetch balances
balances = exchange.fetch_balance()['free']

# Sell all assets except USDC
for asset, amount in balances.items():
    if asset != 'USDC' and amount > 0:
        symbol = f"{asset}/USDC"
        if symbol in exchange.markets:
            print(f"Selling {amount} {asset}...")
            try:
                exchange.create_market_sell_order(symbol, amount)
                print(f"Sold {asset} successfully.")
            except Exception as e:
                print(f"Error selling {asset}: {e}")
        else:
            print(f"Market {symbol} unavailable.")
