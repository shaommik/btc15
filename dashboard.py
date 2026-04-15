"""
dashboard.py — Terminal PnL dashboard for BTC15 paper trader.
Runs as a separate process. Reads paper_trades.csv and state.json every 5s.
Requires: rich >= 13.0.0
"""
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta

import pytz
from rich import box
from rich.columns import Columns
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

ET = pytz.timezone("US/Eastern")

TRADES_FILE = os.path.join(os.path.dirname(__file__), "paper_trades.csv")
STATE_FILE  = os.path.join(os.path.dirname(__file__), "state.json")
LOG_FILE    = os.path.join(os.path.dirname(__file__), "bot.log")

STARTING_BANKROLL = 200.0
REFRESH_SECS      = 5

# ASCII bar characters, darkest → brightest
BAR_CHARS = "▁▂▃▄▅▆▇█"


# ── Data loading ───────────────────────────────────────────────────────────────

def load_state() -> dict:
    defaults = {
        "bankroll":          STARTING_BANKROLL,
        "starting_bankroll": STARTING_BANKROLL,
        "total_trades":      0,
        "total_wins":        0,
        "total_pnl":         0.0,
        "last_updated":      "",
    }
    if not os.path.exists(STATE_FILE):
        return defaults
    try:
        with open(STATE_FILE) as f:
            data = json.load(f)
        defaults.update(data)
        return defaults
    except Exception:
        return defaults


def load_trades() -> list[dict]:
    if not os.path.exists(TRADES_FILE):
        return []
    try:
        import csv
        with open(TRADES_FILE, newline="") as f:
            reader = csv.DictReader(f)
            return list(reader)
    except Exception:
        return []


def load_log_tail(n: int = 5) -> list[str]:
    if not os.path.exists(LOG_FILE):
        return ["Waiting for bot to start..."]
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        return [l.rstrip() for l in lines[-n:]] if lines else ["No log entries yet."]
    except Exception:
        return ["Could not read log file."]


# ── Equity curve ───────────────────────────────────────────────────────────────

def build_equity_curve(trades: list[dict], width: int = 55) -> str:
    """
    Build an ASCII equity curve from the last 50 completed trades.
    Uses ▁▂▃▄▅▆▇█ scaled to the bankroll range.
    """
    completed = [t for t in trades if t.get("bankroll_after", "") not in ("", "PENDING")]
    values = [STARTING_BANKROLL]
    for t in completed[-50:]:
        try:
            values.append(float(t["bankroll_after"]))
        except (ValueError, TypeError):
            pass

    if len(values) < 2:
        return "  [dim]Not enough trades yet for equity curve[/dim]"

    lo = min(values)
    hi = max(values)
    rng = hi - lo if hi != lo else 1.0

    bars = []
    for v in values[-width:]:
        idx = int((v - lo) / rng * (len(BAR_CHARS) - 1))
        idx = max(0, min(idx, len(BAR_CHARS) - 1))
        bars.append(BAR_CHARS[idx])

    # Axis labels
    lo_label = f"${lo:.0f}"
    hi_label = f"${hi:.0f}"
    bar_str  = "".join(bars)

    line1 = f"  [bright_white]{bar_str}[/bright_white]"
    line2 = f"  [dim]{lo_label}{'─' * (len(bar_str) - len(lo_label) - len(hi_label))}{hi_label}[/dim]"
    return line1 + "\n" + line2


# ── Time until next window ─────────────────────────────────────────────────────

def time_to_next_window() -> tuple[str, str]:
    """Returns (next_window_et_str, countdown_str)."""
    now_et   = datetime.now(ET)
    minute   = now_et.minute
    next_min = ((minute // 15) + 1) * 15

    if next_min >= 60:
        next_win = now_et.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    else:
        next_win = now_et.replace(minute=next_min, second=0, microsecond=0)

    secs_left = int((next_win - now_et).total_seconds())
    mm, ss    = divmod(secs_left, 60)
    return next_win.strftime("%H:%M"), f"{mm:02d}:{ss:02d}"


# ── Today P&L ─────────────────────────────────────────────────────────────────

def today_stats(trades: list[dict]) -> tuple[float, int]:
    """Returns (today_pnl, today_trade_count)."""
    today_et = datetime.now(ET).date()
    pnl  = 0.0
    cnt  = 0
    for t in trades:
        try:
            ts = datetime.strptime(t["timestamp_et"], "%Y-%m-%d %H:%M:%S")
            if ts.date() == today_et:
                pnl_val = t.get("actual_pnl", "")
                if pnl_val not in ("", "PENDING"):
                    pnl += float(pnl_val)
                    cnt += 1
        except (ValueError, TypeError):
            pass
    return pnl, cnt


# ── Render ─────────────────────────────────────────────────────────────────────

def render(console: Console) -> Panel:
    state  = load_state()
    trades = load_trades()
    log_lines = load_log_tail(5)

    bankroll      = state["bankroll"]
    start_bank    = state["starting_bankroll"]
    total_trades  = state["total_trades"]
    total_wins    = state["total_wins"]
    total_pnl     = state["total_pnl"]
    total_losses  = total_trades - total_wins
    win_rate      = (total_wins / total_trades * 100) if total_trades > 0 else 0.0
    roi_pct       = ((bankroll - start_bank) / start_bank * 100) if start_bank > 0 else 0.0

    today_pnl, today_cnt = today_stats(trades)
    next_win_str, countdown = time_to_next_window()
    now_et_str = datetime.now(ET).strftime("%H:%M:%S ET")

    # ── Header ────────────────────────────────────────────────────────────────
    header = Text()
    header.append("  BTC15 PAPER TRADER", style="bold cyan")
    header.append("          ")
    header.append("[LIVE] ", style="bold green")
    header.append(now_et_str, style="dim white")

    # ── Stats row ─────────────────────────────────────────────────────────────
    def pnl_style(v: float) -> str:
        return "bright_green" if v >= 0 else "bright_red"

    stats_table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    stats_table.add_column(justify="center", min_width=16)
    stats_table.add_column(justify="center", min_width=16)
    stats_table.add_column(justify="center", min_width=16)
    stats_table.add_column(justify="center", min_width=16)

    bank_text = Text()
    bank_text.append("BANKROLL\n",        style="bold cyan")
    bank_text.append(f"${bankroll:,.2f}\n", style="bold white")
    bank_text.append(f"{'+' if roi_pct>=0 else ''}{roi_pct:.1f}% ROI", style=pnl_style(roi_pct))

    pnl_text = Text()
    pnl_text.append("TOTAL P&L\n",        style="bold cyan")
    pnl_text.append(f"{'+' if total_pnl>=0 else ''}{total_pnl:,.2f}\n",
                    style=pnl_style(total_pnl))
    pnl_text.append(f"{total_trades} trades", style="dim white")

    wr_text = Text()
    wr_text.append("WIN RATE\n",            style="bold cyan")
    wr_text.append(f"{win_rate:.1f}%\n",    style="bold white")
    wr_text.append(f"{total_wins}W / {total_losses}L", style="dim white")

    today_text = Text()
    today_text.append("TODAY P&L\n",  style="bold cyan")
    today_text.append(f"{'+' if today_pnl>=0 else ''}{today_pnl:,.2f}\n",
                      style=pnl_style(today_pnl))
    today_text.append(f"{today_cnt} trades", style="dim white")

    stats_table.add_row(bank_text, pnl_text, wr_text, today_text)

    # ── Kelly stats bar ───────────────────────────────────────────────────────
    kelly_line = Text()
    kelly_line.append("  Half-Kelly: ", style="dim white")
    kelly_line.append("9.29%", style="bold yellow")
    kelly_line.append("  │  Avg primary: ", style="dim white")
    avg_primary = (
        sum(float(t["primary_size"]) for t in trades if t.get("primary_size", ""))
        / max(len([t for t in trades if t.get("primary_size", "")]), 1)
    )
    kelly_line.append(f"${avg_primary:.2f}", style="bold white")
    kelly_line.append("  │  Breakeven: ", style="dim white")
    kelly_line.append("51.02%", style="bold yellow")
    kelly_line.append("  │  Next window: ", style="dim white")
    kelly_line.append(next_win_str, style="bold white")
    kelly_line.append("  in ", style="dim white")
    kelly_line.append(countdown, style="bold cyan")

    # ── Equity curve ──────────────────────────────────────────────────────────
    curve = build_equity_curve(trades)

    # ── Last 10 trades table ──────────────────────────────────────────────────
    trades_table = Table(
        box=box.SIMPLE_HEAD,
        show_header=True,
        header_style="bold cyan",
        padding=(0, 1),
    )
    trades_table.add_column("TIME",    min_width=7)
    trades_table.add_column("SIG",     min_width=5)
    trades_table.add_column("P_MKT",   min_width=6, justify="right")
    trades_table.add_column("PRIMARY", min_width=8, justify="right")
    trades_table.add_column("HEDGE",   min_width=7, justify="right")
    trades_table.add_column("PNL",     min_width=8, justify="right")
    trades_table.add_column("BANK",    min_width=7, justify="right")
    trades_table.add_column("SRC",     min_width=4)

    completed_trades = [t for t in trades if t.get("outcome", "PENDING") != "PENDING"]
    recent = list(reversed(completed_trades[-10:]))

    for t in recent:
        try:
            pnl_v = float(t.get("actual_pnl", 0) or 0)
            bank_v = float(t.get("bankroll_after", STARTING_BANKROLL) or STARTING_BANKROLL)
            row_style = "green" if pnl_v >= 0 else "red"
            ts = t.get("window_start_et", "")[:16]
            if len(ts) >= 16:
                time_str = ts[11:16]  # HH:MM
            else:
                time_str = ts

            pnl_str = f"{'+' if pnl_v>=0 else ''}{pnl_v:.2f}"
            trades_table.add_row(
                time_str,
                t.get("signal", ""),
                f"{float(t.get('p_market_primary', 0.5) or 0.5):.3f}",
                f"${float(t.get('primary_size', 0) or 0):.2f}",
                f"${float(t.get('hedge_size', 0) or 0):.2f}",
                pnl_str,
                f"${bank_v:.0f}",
                t.get("odds_source", "")[:3],
                style=row_style,
            )
        except (ValueError, TypeError):
            pass

    if not recent:
        trades_table.add_row(
            "–", "–", "–", "–", "–", "–", "–", "–",
            style="dim"
        )

    # ── Signal feed ───────────────────────────────────────────────────────────
    feed_text = Text()
    for line in log_lines:
        if "TRADE" in line or "SIGNAL" in line:
            feed_text.append(f"  {line}\n", style="bright_yellow")
        elif "SKIP" in line:
            feed_text.append(f"  {line}\n", style="dim white")
        elif "ERROR" in line or "error" in line:
            feed_text.append(f"  {line}\n", style="bright_red")
        elif "WIN" in line or "pnl=+" in line:
            feed_text.append(f"  {line}\n", style="bright_green")
        elif "pnl=-" in line:
            feed_text.append(f"  {line}\n", style="bright_red")
        else:
            feed_text.append(f"  {line}\n", style="dim white")

    # ── Assemble layout ───────────────────────────────────────────────────────
    sections = [
        Panel(header,       box=box.HORIZONTALS, padding=(0, 0)),
        Panel(stats_table,  title="", box=box.HORIZONTALS, padding=(0, 0)),
        Panel(kelly_line,   title="[bold cyan]KELLY STATS[/bold cyan]",
              box=box.HORIZONTALS, padding=(0, 0)),
        Panel(curve,        title="[bold cyan]EQUITY CURVE (last 50)[/bold cyan]",
              box=box.HORIZONTALS, padding=(0, 0)),
        Panel(trades_table, title="[bold cyan]LAST 10 TRADES[/bold cyan]",
              box=box.HORIZONTALS, padding=(0, 0)),
        Panel(feed_text,    title="[bold cyan]SIGNAL FEED[/bold cyan]",
              box=box.HORIZONTALS, padding=(0, 0)),
    ]

    body = "\n".join("")  # spacer
    return Panel(
        "\n".join(str(s) for s in sections),
        box=box.ROUNDED,
        border_style="cyan",
        padding=(0, 0),
    )


def make_renderable():
    """Build the full layout as a single renderable."""
    state     = load_state()
    trades    = load_trades()
    log_lines = load_log_tail(5)

    bankroll     = state["bankroll"]
    start_bank   = state["starting_bankroll"]
    total_trades = state["total_trades"]
    total_wins   = state["total_wins"]
    total_pnl    = state["total_pnl"]
    total_losses = total_trades - total_wins
    win_rate     = (total_wins / total_trades * 100) if total_trades > 0 else 0.0
    roi_pct      = ((bankroll - start_bank) / start_bank * 100) if start_bank > 0 else 0.0

    today_pnl, today_cnt = today_stats(trades)
    next_win_str, countdown = time_to_next_window()
    now_et_str = datetime.now(ET).strftime("%H:%M:%S ET")

    def pnl_style(v: float) -> str:
        return "bright_green" if v >= 0 else "bright_red"

    # Header panel
    header_text = Text(justify="center")
    header_text.append("BTC15 PAPER TRADER", style="bold cyan")
    header_text.append("   [LIVE] ", style="bold green")
    header_text.append(now_et_str, style="dim white")
    header_panel = Panel(header_text, box=box.HORIZONTALS, padding=(0, 1))

    # Stats panels
    def stat_panel(title, main, sub, main_style="bold white"):
        t = Text(justify="center")
        t.append(f"{main}\n", style=main_style)
        t.append(sub, style="dim white")
        return Panel(t, title=f"[bold cyan]{title}[/bold cyan]",
                     box=box.ROUNDED, padding=(0, 1))

    bank_panel  = stat_panel(
        "BANKROLL",
        f"${bankroll:,.2f}",
        f"{'+' if roi_pct>=0 else ''}{roi_pct:.1f}% ROI",
        pnl_style(roi_pct),
    )
    pnl_panel   = stat_panel(
        "TOTAL P&L",
        f"{'+' if total_pnl>=0 else ''}${total_pnl:,.2f}",
        f"{total_trades} trades",
        pnl_style(total_pnl),
    )
    wr_panel    = stat_panel(
        "WIN RATE",
        f"{win_rate:.1f}%",
        f"{total_wins}W / {total_losses}L",
    )
    today_panel = stat_panel(
        "TODAY P&L",
        f"{'+' if today_pnl>=0 else ''}${today_pnl:,.2f}",
        f"{today_cnt} trades",
        pnl_style(today_pnl),
    )

    stats_row = Columns([bank_panel, pnl_panel, wr_panel, today_panel], equal=True)

    # Kelly stats
    avg_primary_vals = [float(t["primary_size"]) for t in trades
                        if t.get("primary_size", "") not in ("", None)]
    avg_primary = sum(avg_primary_vals) / max(len(avg_primary_vals), 1)
    kelly_text = Text()
    kelly_text.append("  Half-Kelly: ", style="dim white")
    kelly_text.append("9.29%  ", style="bold yellow")
    kelly_text.append("│  Avg primary: ", style="dim white")
    kelly_text.append(f"${avg_primary:.2f}  ", style="bold white")
    kelly_text.append("│  Breakeven: ", style="dim white")
    kelly_text.append("51.02%  ", style="bold yellow")
    kelly_text.append("│  Next window: ", style="dim white")
    kelly_text.append(next_win_str, style="bold white")
    kelly_text.append(" in ", style="dim white")
    kelly_text.append(countdown, style="bold cyan")
    kelly_panel = Panel(kelly_text, title="[bold cyan]KELLY STATS[/bold cyan]",
                        box=box.HORIZONTALS, padding=(0, 0))

    # Equity curve
    curve_str = build_equity_curve(trades)
    curve_panel = Panel(
        Text.from_markup(curve_str),
        title="[bold cyan]EQUITY CURVE (last 50 trades)[/bold cyan]",
        box=box.HORIZONTALS, padding=(0, 0),
    )

    # Last 10 trades
    trades_table = Table(
        box=box.SIMPLE_HEAD, show_header=True,
        header_style="bold cyan", padding=(0, 1),
    )
    for col, w in [("TIME",7),("SIG",5),("P_MKT",6),
                   ("PRIMARY",8),("HEDGE",7),("PNL",9),("BANK",7),("SRC",5)]:
        trades_table.add_column(col, min_width=w,
                                justify="right" if col in ("P_MKT","PRIMARY","HEDGE","PNL","BANK") else "left")

    completed = [t for t in trades if t.get("outcome","PENDING") != "PENDING"]
    recent    = list(reversed(completed[-10:]))
    for t in recent:
        try:
            pnl_v  = float(t.get("actual_pnl", 0) or 0)
            bank_v = float(t.get("bankroll_after", STARTING_BANKROLL) or STARTING_BANKROLL)
            ts     = t.get("window_start_et", "")
            tstr   = ts[11:16] if len(ts) >= 16 else ts
            style  = "green" if pnl_v >= 0 else "red"
            trades_table.add_row(
                tstr,
                t.get("signal", ""),
                f"{float(t.get('p_market_primary',0.5) or 0.5):.3f}",
                f"${float(t.get('primary_size',0) or 0):.2f}",
                f"${float(t.get('hedge_size',0) or 0):.2f}",
                f"{'+' if pnl_v>=0 else ''}{pnl_v:.2f}",
                f"${bank_v:.0f}",
                (t.get("odds_source","") or "")[:3],
                style=style,
            )
        except (ValueError, TypeError):
            pass
    if not recent:
        trades_table.add_row("–","–","–","–","–","–","–","–", style="dim")

    trades_panel = Panel(trades_table,
                         title="[bold cyan]LAST 10 TRADES[/bold cyan]",
                         box=box.HORIZONTALS, padding=(0, 0))

    # Signal feed
    feed_text = Text()
    for line in log_lines:
        if "TRADE" in line:
            feed_text.append(f"  {line}\n", style="bright_yellow")
        elif "WIN" in line or "pnl=+" in line:
            feed_text.append(f"  {line}\n", style="bright_green")
        elif "pnl=-" in line or "LOSS" in line:
            feed_text.append(f"  {line}\n", style="bright_red")
        elif "SKIP" in line:
            feed_text.append(f"  {line}\n", style="dim")
        elif "ERROR" in line.upper():
            feed_text.append(f"  {line}\n", style="bright_red")
        else:
            feed_text.append(f"  {line}\n", style="dim white")
    feed_panel = Panel(feed_text,
                       title="[bold cyan]SIGNAL FEED[/bold cyan]",
                       box=box.HORIZONTALS, padding=(0, 0))

    # Outer wrapper — stack all panels vertically
    from rich.console import Group
    return Group(
        header_panel,
        stats_row,
        kelly_panel,
        curve_panel,
        trades_panel,
        feed_panel,
    )


def main():
    console = Console()
    console.print("[bold cyan]BTC15 Dashboard starting...[/bold cyan]")

    with Live(
        make_renderable(),
        console=console,
        refresh_per_second=1 / REFRESH_SECS,
        screen=True,
    ) as live:
        while True:
            time.sleep(REFRESH_SECS)
            try:
                live.update(make_renderable())
            except KeyboardInterrupt:
                break
            except Exception as e:
                # Never crash the dashboard — just log and keep going
                live.update(
                    Panel(f"[red]Dashboard error: {e}[/red]\nRetrying in {REFRESH_SECS}s...",
                          title="ERROR", border_style="red")
                )


if __name__ == "__main__":
    main()
