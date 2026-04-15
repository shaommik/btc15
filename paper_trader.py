"""
paper_trader.py — BTC15 paper trading bot.

PAPER TRADING ONLY. No real money, no real API calls, no wallet.
All trades are logged entries only.

Signal: feat_confirm_direction (confirmed 59.7% win rate out-of-sample).
p_true = 0.597 — fixed, do not change.
"""
import csv
import json
import logging
import os
import sys
import time
import threading
from collections import deque
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

import requests
import websocket
import pytz

from math_engine import (
    kelly_fraction,
    size_primary,
    size_hedge,
    expected_value,
    breakeven_prob,
)
from signal import Signal, Candle, generate_signal, current_window_start, confirmation_candle_time

# ── Constants ──────────────────────────────────────────────────────────────────

P_TRUE         = 0.597          # Validated win rate — do not change
STARTING_BANKROLL = Decimal("200.00")
FEE            = 0.02
MAX_FRACTION   = 0.08
MIN_BET        = 5.0
HALF_KELLY     = True

BINANCE_WS_URL  = "wss://data-stream.binance.vision/ws/btcusdt@kline_1m"
BINANCE_REST    = "https://api.binance.us/api/v3/klines"
POLYMARKET_CLOB = "https://clob.polymarket.com/markets"

STATE_FILE  = os.path.join(os.path.dirname(__file__), "state.json")
TRADES_FILE = os.path.join(os.path.dirname(__file__), "paper_trades.csv")
LOG_FILE    = os.path.join(os.path.dirname(__file__), "bot.log")

ET = pytz.timezone("US/Eastern")

TRADES_COLUMNS = [
    "trade_id", "timestamp_et", "window_start_et", "signal",
    "p_market_primary", "p_market_hedge", "p_true",
    "primary_size", "hedge_size", "total_risk",
    "expected_ev", "breakeven_prob",
    "outcome", "actual_pnl", "bankroll_after",
    "odds_source", "notes",
]

# ── Logging setup ──────────────────────────────────────────────────────────────

def setup_logging() -> logging.Logger:
    fmt = "[%(asctime)s ET] %(levelname)s %(message)s"
    datefmt = "%H:%M:%S"
    logger = logging.getLogger("btc15")
    logger.setLevel(logging.DEBUG)

    # Console handler
    ch = logging.StreamHandler(sys.stdout)
    ch.setLevel(logging.INFO)
    ch.setFormatter(logging.Formatter(fmt, datefmt=datefmt))

    # File handler
    fh = logging.FileHandler(LOG_FILE, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(logging.Formatter(fmt, datefmt=datefmt))

    logger.addHandler(ch)
    logger.addHandler(fh)
    return logger


log = setup_logging()

# Convert logging timestamps to ET
logging.Formatter.converter = lambda *args: datetime.now(ET).timetuple()

# ── State management ───────────────────────────────────────────────────────────

def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            state = json.load(f)
        # Ensure all required keys present (backward compat)
        state.setdefault("bankroll",          float(STARTING_BANKROLL))
        state.setdefault("starting_bankroll", float(STARTING_BANKROLL))
        state.setdefault("total_trades",      0)
        state.setdefault("total_wins",        0)
        state.setdefault("total_pnl",         0.0)
        state.setdefault("last_updated",      datetime.now(timezone.utc).isoformat())
        return state

    state = {
        "bankroll":          float(STARTING_BANKROLL),
        "starting_bankroll": float(STARTING_BANKROLL),
        "total_trades":      0,
        "total_wins":        0,
        "total_pnl":         0.0,
        "last_updated":      datetime.now(timezone.utc).isoformat(),
    }
    save_state(state)
    return state


def save_state(state: dict) -> None:
    state["last_updated"] = datetime.now(timezone.utc).isoformat()
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# ── CSV persistence ────────────────────────────────────────────────────────────

def ensure_csv() -> None:
    if not os.path.exists(TRADES_FILE):
        with open(TRADES_FILE, "w", newline="") as f:
            csv.DictWriter(f, fieldnames=TRADES_COLUMNS).writeheader()


def append_trade(row: dict) -> None:
    with open(TRADES_FILE, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRADES_COLUMNS)
        w.writerow(row)


# ── Polymarket odds fetching ───────────────────────────────────────────────────

def fetch_polymarket_odds(window_start_utc: datetime) -> tuple[float, float, str]:
    """
    Try to fetch live UP/DOWN odds for the current BTC 15-min window.

    Returns (p_up, p_down, source) where source is "POLYMARKET" or "FALLBACK".
    On any failure, returns (0.50, 0.50, "FALLBACK").
    """
    try:
        resp = requests.get(
            POLYMARKET_CLOB,
            params={"tag": "BTC", "closed": "false"},
            timeout=5,
        )
        resp.raise_for_status()
        markets = resp.json().get("data", [])

        # Look for an active BTC 15-min market that covers this window
        win_et = window_start_utc.astimezone(ET)
        win_str_variants = [
            win_et.strftime("%I:%M").lstrip("0"),   # "2:15"
            win_et.strftime("%I:%M %p"),             # "02:15 PM"
            win_et.strftime("%-I:%M"),               # "2:15" (Linux)
        ]

        for market in markets:
            question = market.get("question", "").lower()
            # Must be BTC, 15-min, and contain this window's time
            if "btc" not in question:
                continue
            if not any(t.lower() in question for t in win_str_variants):
                continue

            tokens = market.get("tokens", [])
            p_up, p_down = None, None
            for token in tokens:
                outcome = token.get("outcome", "").upper()
                price   = float(token.get("price", 0.0))
                if outcome in ("UP", "YES", "HIGHER"):
                    p_up = price
                elif outcome in ("DOWN", "NO", "LOWER"):
                    p_down = price

            if p_up and p_down and 0.01 < p_up < 0.99 and 0.01 < p_down < 0.99:
                return p_up, p_down, "POLYMARKET"

    except Exception as e:
        log.warning(f"Polymarket fetch failed: {e}")

    log.warning("POLYMARKET_UNAVAILABLE — using 50/50 fallback odds")
    return 0.50, 0.50, "FALLBACK"


# ── Binance REST: fetch outcome candle ────────────────────────────────────────

def fetch_outcome_price(window_start_utc: datetime) -> float | None:
    """
    Fetch the close price of the 1-min candle at window_start + 14 min.
    This is the window close price used to determine outcome.
    Returns None if fetch fails.
    """
    close_time_ms = int(
        (window_start_utc + timedelta(minutes=14)).timestamp() * 1000
    )
    try:
        resp = requests.get(
            BINANCE_REST,
            params={
                "symbol":    "BTCUSDT",
                "interval":  "1m",
                "startTime": close_time_ms,
                "limit":     1,
            },
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        if data:
            return float(data[0][4])  # close price
    except Exception as e:
        log.error(f"Failed to fetch outcome price: {e}")
    return None


# ── Trade outcome resolution ──────────────────────────────────────────────────

def resolve_trade(
    state:            dict,
    trade_id:         str,
    window_start_utc: datetime,
    signal:           Signal,
    primary:          float,
    hedge:            float,
    p_market_primary: float,
    p_market_hedge:   float,
    signal_open:      float,
    row_base:         dict,
) -> None:
    """
    Called ~15 minutes after signal fires, in a background thread.
    Fetches outcome, computes P&L, updates state and CSV.
    """
    # Wait until window close time + 5s buffer
    window_close_utc = window_start_utc + timedelta(minutes=15, seconds=5)
    now_utc = datetime.now(timezone.utc)
    wait_secs = (window_close_utc - now_utc).total_seconds()
    if wait_secs > 0:
        time.sleep(wait_secs)

    close_price = fetch_outcome_price(window_start_utc)
    if close_price is None:
        log.error(f"[{trade_id}] Could not fetch outcome price — trade marked UNKNOWN")
        row_base.update({"outcome": "UNKNOWN", "actual_pnl": 0.0,
                         "bankroll_after": state["bankroll"], "notes": "outcome_fetch_failed"})
        append_trade(row_base)
        return

    # Determine which direction won
    price_went_up = close_price >= signal_open

    if signal == Signal.UP:
        primary_wins = price_went_up
    else:  # Signal.DOWN
        primary_wins = not price_went_up

    if primary_wins:
        outcome    = "PRIMARY_WIN"
        actual_pnl = (primary / p_market_primary) * (1 - FEE) - primary - hedge
    else:
        outcome    = "HEDGE_WIN"
        actual_pnl = (hedge / p_market_hedge) * (1 - FEE) - hedge - primary

    # Bankroll update using Decimal for precision
    bankroll_d  = Decimal(str(state["bankroll"]))
    pnl_d       = Decimal(str(round(actual_pnl, 2)))
    new_bankroll = float((bankroll_d + pnl_d).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))

    state["bankroll"]     = new_bankroll
    state["total_trades"] += 1
    state["total_pnl"]    = round(state["total_pnl"] + float(pnl_d), 2)
    if primary_wins:
        state["total_wins"] += 1
    save_state(state)

    row_base.update({
        "outcome":        outcome,
        "actual_pnl":     round(actual_pnl, 4),
        "bankroll_after": new_bankroll,
    })
    append_trade(row_base)

    pnl_sign = "+" if actual_pnl >= 0 else ""
    log.info(
        f"[{trade_id}] {outcome} | close={close_price:.2f} signal_open={signal_open:.2f} "
        f"pnl={pnl_sign}{actual_pnl:.2f} bankroll=${new_bankroll:.2f}"
    )


# ── Main WebSocket bot ─────────────────────────────────────────────────────────

class BTC15Bot:
    def __init__(self):
        self.state           = load_state()
        self.candle_buffer   = deque(maxlen=3)   # last 3 closed 1-min candles
        self.ws              = None
        self.reconnect_delay = 1                  # seconds, exponential backoff
        self.trade_counter   = self.state["total_trades"]

        # Track which confirmation candle we've already fired on this window
        # (window_start_ms → True/False) to avoid double-firing
        self.fired_windows: set = set()

        ensure_csv()
        log.info("BTC15 Paper Trader starting up")
        log.info(f"Bankroll: ${self.state['bankroll']:.2f} | "
                 f"Total trades to date: {self.state['total_trades']}")

    # ── WebSocket handlers ────────────────────────────────────────────────────

    def on_open(self, ws):
        self.reconnect_delay = 1
        log.info("WebSocket connected to Binance US")

    def on_error(self, ws, error):
        log.error(f"WebSocket error: {error}")

    def on_close(self, ws, code, msg):
        log.warning(f"WebSocket closed (code={code}). Reconnecting in {self.reconnect_delay}s...")
        time.sleep(self.reconnect_delay)
        self.reconnect_delay = min(self.reconnect_delay * 2, 60)
        self._connect()

    def on_message(self, ws, message):
        import json as _json
        try:
            data = _json.loads(message)
            k = data.get("k", {})
            if not k.get("x", False):
                return  # Candle not closed yet — ignore

            candle = Candle(
                open_time = int(k["t"]),
                open      = float(k["o"]),
                high      = float(k["h"]),
                low       = float(k["l"]),
                close     = float(k["c"]),
                volume    = float(k["v"]),
            )
            self.candle_buffer.append(candle)
            self._process_candle(candle)

        except Exception as e:
            log.exception(f"Error processing message: {e}")

    # ── Signal logic ──────────────────────────────────────────────────────────

    def _process_candle(self, candle: Candle) -> None:
        candle_open_utc = datetime.fromtimestamp(candle.open_time / 1000, tz=timezone.utc)
        win_start_utc   = current_window_start(candle_open_utc)
        conf_time_utc   = confirmation_candle_time(win_start_utc)

        # Only act on the confirmation candle (minute +1 of the window)
        if candle_open_utc != conf_time_utc:
            return

        win_ms = int(win_start_utc.timestamp() * 1000)
        if win_ms in self.fired_windows:
            log.debug(f"Already fired for window {win_start_utc} — skipping duplicate")
            return
        self.fired_windows.add(win_ms)

        # Keep fired_windows from growing unbounded
        if len(self.fired_windows) > 200:
            oldest = min(self.fired_windows)
            self.fired_windows.discard(oldest)

        sig = generate_signal(candle)
        win_et_str = win_start_utc.astimezone(ET).strftime("%H:%M ET")

        if sig == Signal.SKIP:
            log.info(f"[{win_et_str}] SKIP — flat confirmation candle (open==close)")
            return

        self._file_paper_trade(sig, candle, win_start_utc)

    # ── Trade filing ──────────────────────────────────────────────────────────

    def _file_paper_trade(
        self,
        sig:             Signal,
        confirm_candle:  Candle,
        window_start_utc: datetime,
    ) -> None:
        win_et = window_start_utc.astimezone(ET)
        win_et_str = win_et.strftime("%H:%M ET")

        # Fetch market odds
        p_up, p_down, odds_source = fetch_polymarket_odds(window_start_utc)

        # Assign primary/hedge sides based on signal direction
        if sig == Signal.UP:
            p_market_primary = p_up
            p_market_hedge   = p_down
        else:
            p_market_primary = p_down
            p_market_hedge   = p_up

        # Size the position
        kf      = kelly_fraction(P_TRUE, p_market_primary)
        primary = size_primary(
            self.state["bankroll"], kf,
            half_kelly=HALF_KELLY, max_fraction=MAX_FRACTION, min_bet=MIN_BET,
        )

        if primary == 0.0:
            log.info(
                f"[{win_et_str}] SKIP — Kelly=0, no edge at p_mkt={p_market_primary:.3f} "
                f"(odds_source={odds_source})"
            )
            return

        hedge    = size_hedge(primary, p_market_primary)
        hedge_r  = hedge / primary if primary > 0 else 0.0
        ev       = expected_value(primary, hedge, p_market_primary, p_market_hedge, P_TRUE)
        be_prob  = breakeven_prob(p_market_primary, p_market_hedge, hedge_r)

        if ev <= 0.0:
            log.info(
                f"[{win_et_str}] SKIP — Negative EV: {ev:.4f} "
                f"at p_mkt={p_market_primary:.3f} (odds_source={odds_source})"
            )
            return

        # Signal open price = the candle just before the confirm candle
        # (the first candle of the window, i.e., minute 0).
        # We use it for outcome determination; approximate with confirm candle open.
        signal_open = confirm_candle.open

        self.trade_counter += 1
        trade_id = f"PT{self.trade_counter:05d}"
        now_et   = datetime.now(ET)

        log.info(
            f"[{win_et_str}] TRADE {trade_id} | SIGNAL={sig.value} "
            f"p_mkt={p_market_primary:.3f} primary=${primary:.2f} "
            f"hedge=${hedge:.2f} ev={'+' if ev>=0 else ''}{ev:.2f} "
            f"be={be_prob:.4f} source={odds_source}"
        )

        row = {
            "trade_id":         trade_id,
            "timestamp_et":     now_et.strftime("%Y-%m-%d %H:%M:%S"),
            "window_start_et":  win_et.strftime("%Y-%m-%d %H:%M:%S"),
            "signal":           sig.value,
            "p_market_primary": round(p_market_primary, 4),
            "p_market_hedge":   round(p_market_hedge, 4),
            "p_true":           P_TRUE,
            "primary_size":     primary,
            "hedge_size":       hedge,
            "total_risk":       round(primary + hedge, 2),
            "expected_ev":      round(ev, 4),
            "breakeven_prob":   round(be_prob, 4),
            "outcome":          "PENDING",
            "actual_pnl":       "",
            "bankroll_after":   "",
            "odds_source":      odds_source,
            "notes":            "",
        }

        # Write pending row immediately so dashboard knows a trade was filed
        append_trade(row)

        # Resolve outcome asynchronously after the window closes
        t = threading.Thread(
            target=resolve_trade,
            args=(
                self.state, trade_id, window_start_utc,
                sig, primary, hedge,
                p_market_primary, p_market_hedge,
                signal_open, row,
            ),
            daemon=True,
        )
        t.start()

    # ── WebSocket connection with exponential backoff ─────────────────────────

    def _connect(self) -> None:
        self.ws = websocket.WebSocketApp(
            BINANCE_WS_URL,
            on_open    = self.on_open,
            on_message = self.on_message,
            on_error   = self.on_error,
            on_close   = self.on_close,
        )
        self.ws.run_forever(ping_interval=30, ping_timeout=10)

    def run(self) -> None:
        log.info(f"Connecting to {BINANCE_WS_URL}")
        self._connect()


# ── Entry point ────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    bot = BTC15Bot()
    bot.run()
