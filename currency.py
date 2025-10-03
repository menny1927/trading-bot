import ccxt
import os
from dotenv import load_dotenv

# Load env keys
load_dotenv()

exchange = ccxt.binance({
    'apiKey': os.getenv("BINANCE_API_KEY"),
    'secret': os.getenv("BINANCE_SECRET"),
    'enableRateLimit': True
})

def convert_usdc_to_usdt():
    try:
        balance = exchange.fetch_balance()
        usdc_amount = balance['USDC']['free']
        
        if usdc_amount < 1:
            print(f"❌ Not enough USDC to swap: {usdc_amount}")
            return

        symbol = "USDC/USDT"
        market = exchange.market(symbol)
        min_amount = market['limits']['amount']['min']

        if usdc_amount < min_amount:
            print(f"❌ Amount {usdc_amount} is below min trade amount ({min_amount})")
            return

        print(f"🔄 Swapping {usdc_amount} USDC → USDT")
        order = exchange.create_market_sell_order(symbol, usdc_amount)
        print(f"✅ Done! Order ID: {order['id']}")

    except Exception as e:
        print(f"💥 Error during swap: {str(e)}")

if __name__ == "__main__":
    convert_usdc_to_usdt()
