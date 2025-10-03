import json
import time
from datetime import datetime, timedelta

SIGNALS_FILE = "/root/trading-bot/logs/signals.jsonl"
RANKED_FILE = "/root/trading-bot/logs/ranked_signals.jsonl"
MAX_SIGNAL_AGE_MINUTES = 20
TOP_N = 5

def parse_signal(line):
    try:
        return json.loads(line)
    except Exception as e:
        print(f"Bad line: {e}")
        return None

def load_signals(path, max_age_min=20):
    now = datetime.utcnow()
    cutoff = now - timedelta(minutes=max_age_min)
    signals = []
    try:
        with open(path, "r") as f:
            for line in f:
                s = parse_signal(line)
                if not s or "timestamp" not in s or "regime" not in s:
                    continue
                try:
                    ts = datetime.strptime(s["timestamp"], "%Y-%m-%dT%H:%M:%S")
                except Exception as e:
                    continue
                if ts >= cutoff:
                    signals.append(s)
    except FileNotFoundError:
        print("Signals file not found. Waiting for first signals...")
        return []
    return signals

def get_active_regime(signals):
    if not signals:
        return None
    latest = sorted(signals, key=lambda s: s['timestamp'])[-1]
    return latest.get("regime", "unknown")

def rank_signals(signals, regime, top_n=5):
    if regime in ["uptrend", "sideways"]:
        signals = sorted(signals, key=lambda s: (s.get("volume_ratio", 0), -s.get("rsi", 99)), reverse=True)
    elif regime == "downtrend":
        signals = sorted(signals, key=lambda s: (s.get("volume_ratio", 0), -s.get("k", 99)), reverse=True)
    return signals[:top_n]

def main():
    while True:
        signals = load_signals(SIGNALS_FILE, max_age_min=MAX_SIGNAL_AGE_MINUTES)
        if not signals:
            print(f"[{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}] No valid signals found.")
        else:
            active_regime = get_active_regime(signals)
            if not active_regime or active_regime == "unknown":
                print(f"[{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}] No regime found in recent signals.")
            else:
                regime_signals = [s for s in signals if s.get("regime") == active_regime]
                if not regime_signals:
                    print(f"[{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}] No signals matching regime '{active_regime}'.")
                else:
                    top_signals = rank_signals(regime_signals, active_regime, top_n=TOP_N)
                    with open(RANKED_FILE, "w") as f:
                        for s in top_signals:
                            f.write(json.dumps(s) + "\n")
                    print(f"[{datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')}] Wrote {len(top_signals)} '{active_regime}' signals to {RANKED_FILE}")
        time.sleep(60)

if __name__ == "__main__":
    main()
