"""HTX ETH-USDT perpetual paper trader using closed five-minute candles."""
import argparse
import json
import sqlite3
import sys
import time
from decimal import Decimal, InvalidOperation
from urllib.request import urlopen

INTERVAL = 300
URL = ("https://api.hbdm.com/linear-swap-ex/market/history/kline"
       "?contract_code=ETH-USDT&period=5min&size=100")
FEE = Decimal("0.0006")
STOP = Decimal("0.01")
TAKE = Decimal("0.02")


def market():
    with urlopen(URL, timeout=10) as response:
        payload = json.load(response, parse_float=Decimal)
    if payload.get("status") != "ok":
        raise ValueError("HTX returned an unsuccessful market response")
    now = int(time.time())
    bars = sorted((int(item["id"]), Decimal(item["close"]))
                  for item in payload["data"] if int(item["id"]) + INTERVAL <= now)
    recent = bars[-21:]
    if (len(recent) != 21 or now >= recent[-1][0] + 2 * INTERVAL
            or any(not price.is_finite() or price <= 0 for _, price in recent)
            or any(b[0] - a[0] != INTERVAL for a, b in zip(recent, recent[1:]))):
        raise ValueError("Missing, invalid or stale closed candles")
    return recent


def signal(bars):
    closes = [price for _, price in bars]

    def spread(window):
        return 4 * sum(window[-5:]) - sum(window[-20:])

    previous = spread(closes[:-1])
    current = spread(closes)
    return int(previous <= 0 < current) - int(previous >= 0 > current)


def process(db, bars, notional):
    candle, price = bars[-1]
    side = signal(bars)
    events = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        last, position, entry, quantity, total = db.execute(
            "SELECT candle, side, entry, quantity, pnl FROM account WHERE id=1"
        ).fetchone()
        if candle <= last:
            return events
        entry, quantity, total = map(Decimal, (entry, quantity, total))

        def record(action, direction, size, pnl, reason):
            db.execute(
                "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)",
                (candle, action, direction, str(price), str(size), str(pnl), reason),
            )
            events.append(f"{action} {'LONG' if direction == 1 else 'SHORT'} "
                          f"ETH={size:.6f} price={price} pnl={pnl:.4f} {reason}")

        reason = ""
        if position:
            change = position * (price / entry - 1)
            if change <= -STOP:
                reason = "stop_loss"
            elif change >= TAKE:
                reason = "take_profit"
            elif side == -position:
                reason = "opposing_signal"
        if reason:
            pnl = position * (price - entry) * quantity - price * quantity * FEE
            total += pnl
            record("CLOSE", position, quantity, pnl, reason)
            position, entry, quantity = 0, Decimal(0), Decimal(0)
        if side and not position and reason in ("", "opposing_signal"):
            position, entry, quantity = side, price, notional / price
            total -= notional * FEE
            record("OPEN", side, quantity, -notional * FEE, "moving_average_cross")
        db.execute("UPDATE account SET candle=?, side=?, entry=?, quantity=?, pnl=? WHERE id=1",
                   (candle, position, str(entry), str(quantity), str(total)))
    return events


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS account (
            id INTEGER PRIMARY KEY, candle INTEGER, side INTEGER,
            entry TEXT, quantity TEXT, pnl TEXT
        );
        INSERT OR IGNORE INTO account VALUES (1, 0, 0, '0', '0', '0');
        CREATE TABLE IF NOT EXISTS orders (
            candle INTEGER, action TEXT, side INTEGER, price TEXT,
            quantity TEXT, pnl TEXT, reason TEXT, PRIMARY KEY (candle, action)
        );
    """)
    return db


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="paper.sqlite3")
    parser.add_argument("--notional", type=Decimal, default=Decimal(100))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not args.notional.is_finite() or not Decimal(0) < args.notional <= 1000:
        parser.error("--notional must be greater than 0 and at most 1000 USDT")
    with connect(args.db) as db:
        while True:
            try:
                bars = market()
                events = process(db, bars, args.notional)
                print(f"PAPER candle={bars[-1][0]} close={bars[-1][1]}", flush=True)
                for event in events:
                    print(event, flush=True)
            except (OSError, ValueError, KeyError, TypeError, InvalidOperation) as error:
                print(f"Market unavailable: {error}", file=sys.stderr, flush=True)
                if args.once:
                    return 1
            if args.once:
                return 0
            time.sleep(20)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
