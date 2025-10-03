import ccxt
import os
from dotenv import load_dotenv

load_dotenv()

exchange = ccxt.binance({
    'apiKey': os.getenv('BINANCE_API_KEY'),
    'secret': os.getenv('BINANCE_SECRET'),
})

# Fetch balances and prices
balances = exchange.fetch_balance()['total']
tickers = exchange.fetch_tickers()

usdc_balance = balances.get('USDC', 0)
print(f"💰 Available USDC: {round(usdc_balance, 2)}\n")

print("📊 Open Positions (Value > 5 USDC):")
for asset, amount in balances.items():
    if asset != 'USDC' and amount > 0:
        symbol = f"{asset}/USDC"
        if symbol in tickers:
            price = tickers[symbol]['last']
            value = amount * price
            if value > 5:
                print(f"- {asset}: {round(amount, 4)} (~{round(value, 2)} USDC)")
