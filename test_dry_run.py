"""
test_dry_run.py — End-to-end dry run without any network calls.

Simulates:
  1. Three candles representing a real window
  2. Signal fires correctly on candle 2 (confirmation candle)
  3. Kelly math produces correct sizes
  4. CSV row written correctly
  5. state.json updates correctly
  6. Dashboard can load and parse the written data
"""
import csv
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from decimal import Decimal

import pytz

# ── Redirect file paths to a temp directory ───────────────────────────────────
TMP = tempfile.mkdtemp()
STATE_PATH  = os.path.join(TMP, "state.json")
TRADES_PATH = os.path.join(TMP, "paper_trades.csv")

# Monkey-patch paths before importing bot modules
import paper_trader as pt
pt.STATE_FILE  = STATE_PATH
pt.TRADES_FILE = TRADES_PATH

import dashboard as dash
dash.STATE_FILE  = STATE_PATH
dash.TRADES_FILE = TRADES_PATH

from math_engine import kelly_fraction, size_primary, size_hedge, expected_value, breakeven_prob
from signal import Signal, Candle, generate_signal, current_window_start, confirmation_candle_time

ET = pytz.timezone("US/Eastern")

PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"
errors = []

def check(label, condition, detail=""):
    if condition:
        print(f"  {PASS} {label}")
    else:
        print(f"  {FAIL} {label}" + (f" — {detail}" if detail else ""))
        errors.append(label)

print("\n" + "="*60)
print("  DRY RUN TEST")
print("="*60)

# ── Test 1: Three candles, signal fires on candle 2 ───────────────────────────
print("\n[1] Signal fires on confirmation candle (minute+1 of window)")

# Window opens at a :15 boundary in UTC
win_utc = datetime(2026, 4, 15, 18, 15, 0, tzinfo=timezone.utc)  # 14:15 ET

candle_0 = Candle(
    open_time = int(win_utc.timestamp() * 1000),
    open=74000.0, high=74050.0, low=73990.0, close=74010.0, volume=1.5,
)
candle_1 = Candle(  # confirmation candle — bullish
    open_time = int((win_utc + timedelta(minutes=1)).timestamp() * 1000),
    open=74010.0, high=74100.0, low=74005.0, close=74080.0, volume=2.1,
)
candle_2 = Candle(  # minute+2, should not trigger
    open_time = int((win_utc + timedelta(minutes=2)).timestamp() * 1000),
    open=74080.0, high=74120.0, low=74060.0, close=74090.0, volume=1.8,
)

# Confirm candle time helper
conf_time = confirmation_candle_time(win_utc)
check("confirmation_candle_time = window_start + 1min",
      conf_time == win_utc + timedelta(minutes=1))

# Candle 0 should NOT be the confirmation candle
c0_utc = datetime.fromtimestamp(candle_0.open_time / 1000, tz=timezone.utc)
check("Candle 0 is NOT confirmation candle",
      c0_utc != conf_time)

# Candle 1 IS the confirmation candle
c1_utc = datetime.fromtimestamp(candle_1.open_time / 1000, tz=timezone.utc)
check("Candle 1 IS confirmation candle",
      c1_utc == conf_time)

# Candle 2 should NOT be the confirmation candle
c2_utc = datetime.fromtimestamp(candle_2.open_time / 1000, tz=timezone.utc)
check("Candle 2 is NOT confirmation candle",
      c2_utc != conf_time)

# Signal from bullish confirmation candle = UP
sig = generate_signal(candle_1)
check("Bullish confirm candle → Signal.UP",
      sig == Signal.UP, f"got {sig}")

# Bearish candle → DOWN
bearish = Candle(open_time=0, open=74100.0, high=74110.0, low=73900.0, close=73950.0, volume=1.0)
check("Bearish confirm candle → Signal.DOWN",
      generate_signal(bearish) == Signal.DOWN)

# Flat candle → SKIP
flat = Candle(open_time=0, open=74000.0, high=74010.0, low=73990.0, close=74000.0, volume=0.5)
check("Flat confirm candle → Signal.SKIP",
      generate_signal(flat) == Signal.SKIP)

# ── Test 2: Kelly math produces correct sizes ─────────────────────────────────
print("\n[2] Kelly math and position sizing")

kf = kelly_fraction(0.597, 0.50)
check(f"kelly_fraction(0.597, 0.50) == 0.194",
      abs(kf - 0.194) < 1e-10, f"got {kf}")

# With $200 bankroll, half-Kelly, 8% cap:
#   raw = 200 * 0.194 * 0.5 = 19.40
#   cap = 200 * 0.08 = 16.00
#   result = 16.00
primary = size_primary(200.0, kf, half_kelly=True, max_fraction=0.08)
check(f"size_primary(200, 0.194, half=True, cap=8%) == $16.00",
      abs(primary - 16.00) < 0.01, f"got {primary}")

# Hedge: p_market=0.50 → ratio=0.20 → 16*0.20=3.20
hedge = size_hedge(primary, 0.50)
check(f"size_hedge($16.00, p=0.50) == $3.20",
      abs(hedge - 3.20) < 0.01, f"got {hedge}")

# EV must be positive with validated edge
ev = expected_value(primary, hedge, 0.50, 0.50, 0.597)
check(f"EV > 0 at fair 50/50 odds with p_true=0.597",
      ev > 0, f"ev={ev:.4f}")

# Breakeven must be > 0.50 (fee) but < 0.597 (our edge)
hr = hedge / primary
be = breakeven_prob(0.50, 0.50, hr)
check(f"breakeven in (0.50, 0.597): {be:.4f}",
      0.50 < be < 0.597, f"be={be:.4f}")

# Kelly=0 when no edge → primary=0 → skip
kf_no_edge = kelly_fraction(0.50, 0.597)  # market gives better odds than we have
check("Kelly=0 when no edge (market > p_true)",
      kf_no_edge == 0.0, f"got {kf_no_edge}")
primary_skip = size_primary(200.0, kf_no_edge)
check("size_primary=0 when kelly=0",
      primary_skip == 0.0, f"got {primary_skip}")

# ── Test 3: CSV row written correctly ─────────────────────────────────────────
print("\n[3] CSV row written and parseable")

pt.ensure_csv()
check("CSV file created", os.path.exists(TRADES_PATH))

row = {
    "trade_id":         "PT00001",
    "timestamp_et":     "2026-04-15 14:15:05",
    "window_start_et":  "2026-04-15 14:15:00",
    "signal":           "UP",
    "p_market_primary": 0.50,
    "p_market_hedge":   0.50,
    "p_true":           0.597,
    "primary_size":     16.00,
    "hedge_size":       3.20,
    "total_risk":       19.20,
    "expected_ev":      round(ev, 4),
    "breakeven_prob":   round(be, 4),
    "outcome":          "PRIMARY_WIN",
    "actual_pnl":       round((16.0 / 0.50) * 0.98 - 16.0 - 3.20, 4),
    "bankroll_after":   round(200.0 + (16.0 / 0.50) * 0.98 - 16.0 - 3.20, 2),
    "odds_source":      "FALLBACK",
    "notes":            "dry_run_test",
}
pt.append_trade(row)

# Read it back
with open(TRADES_PATH, newline="") as f:
    rows = list(csv.DictReader(f))

check("CSV has exactly 1 data row", len(rows) == 1, f"got {len(rows)}")
check("trade_id correct",    rows[0]["trade_id"] == "PT00001")
check("signal correct",      rows[0]["signal"] == "UP")
check("primary_size correct",abs(float(rows[0]["primary_size"]) - 16.00) < 0.01)
check("hedge_size correct",  abs(float(rows[0]["hedge_size"]) - 3.20) < 0.01)
check("outcome correct",     rows[0]["outcome"] == "PRIMARY_WIN")

pnl_expected = (16.0 / 0.50) * 0.98 - 16.0 - 3.20  # 31.36 - 19.20 = 12.16
check(f"actual_pnl correct ({pnl_expected:.4f})",
      abs(float(rows[0]["actual_pnl"]) - pnl_expected) < 0.001)

# ── Test 4: state.json updates correctly ──────────────────────────────────────
print("\n[4] state.json persistence")

state = pt.load_state()
check("state.json created on load_state()", os.path.exists(STATE_PATH))
check("starting bankroll = 200.00",
      abs(state["bankroll"] - 200.0) < 0.01, f"got {state['bankroll']}")
check("total_trades starts at 0", state["total_trades"] == 0)

# Simulate a winning trade update
state["bankroll"]      = round(200.0 + pnl_expected, 2)
state["total_trades"]  = 1
state["total_wins"]    = 1
state["total_pnl"]     = round(pnl_expected, 2)
pt.save_state(state)

state2 = pt.load_state()
check("bankroll persists after save",
      abs(state2["bankroll"] - (200.0 + pnl_expected)) < 0.01)
check("total_trades persists", state2["total_trades"] == 1)
check("total_wins persists",   state2["total_wins"] == 1)
check("last_updated is set",   bool(state2.get("last_updated")))

# ── Test 5: Dashboard reads and displays data ─────────────────────────────────
print("\n[5] Dashboard data loading")

st = dash.load_state()
check("dashboard load_state() reads bankroll",
      abs(st["bankroll"] - (200.0 + pnl_expected)) < 0.01)
check("dashboard load_state() reads total_trades",
      st["total_trades"] == 1)

trade_rows = dash.load_trades()
check("dashboard load_trades() reads 1 row", len(trade_rows) == 1)
check("dashboard sees correct signal",        trade_rows[0]["signal"] == "UP")

today_pnl, today_cnt = dash.today_stats(trade_rows)
# The row timestamp is today 2026-04-15
check("today_stats returns pnl > 0",  today_pnl > 0, f"got {today_pnl}")
check("today_stats returns 1 trade",  today_cnt == 1, f"got {today_cnt}")

curve = dash.build_equity_curve(trade_rows)
check("build_equity_curve returns non-empty string", len(curve) > 0)

nw_str, countdown = dash.time_to_next_window()
check("next window string is HH:MM format",
      len(nw_str) == 5 and nw_str[2] == ":")
check("countdown is MM:SS format",
      len(countdown) == 5 and countdown[2] == ":")

# ── Final summary ─────────────────────────────────────────────────────────────
shutil.rmtree(TMP)

print("\n" + "="*60)
if errors:
    print(f"  {FAIL} {len(errors)} test(s) FAILED:")
    for e in errors:
        print(f"       • {e}")
    sys.exit(1)
else:
    total_checks = 31
    print(f"  {PASS} All checks passed ({total_checks} assertions)")
    print("="*60 + "\n")
