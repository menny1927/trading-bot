import requests
import time
import hmac
import hashlib
import os
from urllib.parse import urlencode
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv('BINANCE_API_KEY')
API_SECRET = os.getenv('BINANCE_SECRET')

BASE_URL = "https://api.binance.com"

def binance_request(method, path, params=None, is_signed=False):
    if params is None:
        params = {}
    headers = {"X-MBX-APIKEY": API_KEY}
    if is_signed:
        params['timestamp'] = int(time.time() * 1000)
        query_string = urlencode(params)
        signature = hmac.new(
            API_SECRET.encode("utf-8"),
            query_string.encode("utf-8"),
            hashlib.sha256
        ).hexdigest()
        params['signature'] = signature
    else:
        query_string = urlencode(params)
    url = BASE_URL + path
    if method == "GET":
        response = requests.get(url, headers=headers, params=params)
    else:
        response = requests.post(url, headers=headers, params=params)
    data = response.json()
    if response.status_code != 200:
        raise Exception(f"Binance API error: {data}")
    return data

def get_convert_quote(from_asset, to_asset, from_amount):
    """Step 1: Get convert quote"""
    params = {
        "fromAsset": from_asset,
        "toAsset": to_asset,
        "fromAmount": str(from_amount)
    }
    data = binance_request(
        "POST",
        "/sapi/v1/convert/getQuote",
        params,
        is_signed=True
    )
    print(f"Quote: {data['fromAmount']} {from_asset} -> {data['toAmount']} {to_asset} (Quote ID: {data['quoteId']})")
    return data["quoteId"], float(data["toAmount"])

def accept_convert_quote(quote_id):
    """Step 2: Accept quote to execute convert"""
    params = {"quoteId": quote_id}
    data = binance_request(
        "POST",
        "/sapi/v1/convert/acceptQuote",
        params,
        is_signed=True
    )
    print(f"Convert Order: {data}")
    return data

def main():
    amount_usdc = float(input("Enter amount of USDC to convert to USDT: "))
    quote_id, usdt_received = get_convert_quote("USDC", "USDT", amount_usdc)
    input(f"Press Enter to accept and execute this quote (will receive {usdt_received:.2f} USDT)...")
    accept_convert_quote(quote_id)
    print(f"Done! Converted {amount_usdc:.2f} USDC to {usdt_received:.2f} USDT.")

if __name__ == "__main__":
    main()
