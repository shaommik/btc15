"""
math_engine.py — Pure Kelly/EV math for BTC15 paper trader.
No I/O, no side effects. All bankroll arithmetic uses Decimal.
"""
import math
from decimal import Decimal, ROUND_HALF_UP


def kelly_fraction(p_true: float, p_market: float) -> float:
    """
    Binary Kelly for prediction markets.
    f* = (p_true - p_market) / (1 - p_market)
    Returns 0.0 if edge <= 0.
    Raises ValueError if either input is outside (0.0, 1.0) exclusive.
    """
    if not (0.0 < p_true < 1.0):
        raise ValueError(f"p_true must be in (0.0, 1.0), got {p_true}")
    if not (0.0 < p_market < 1.0):
        raise ValueError(f"p_market must be in (0.0, 1.0), got {p_market}")

    edge = p_true - p_market
    if edge <= 0.0:
        return 0.0
    return edge / (1.0 - p_market)


def size_primary(
    bankroll: float,
    kelly_frac: float,
    half_kelly: bool = True,
    max_fraction: float = 0.08,
    min_bet: float = 5.0,
) -> float:
    """
    Compute primary bet size.
    primary = bankroll * kelly_frac * (0.5 if half_kelly else 1.0)
    primary = min(primary, bankroll * max_fraction)
    Returns 0.0 if result < min_bet.
    """
    if bankroll <= 0.0:
        raise ValueError(f"bankroll must be positive, got {bankroll}")
    if kelly_frac < 0.0:
        raise ValueError(f"kelly_frac must be >= 0, got {kelly_frac}")
    if not (0.0 < max_fraction <= 1.0):
        raise ValueError(f"max_fraction must be in (0.0, 1.0], got {max_fraction}")
    if min_bet < 0.0:
        raise ValueError(f"min_bet must be >= 0, got {min_bet}")

    multiplier = 0.5 if half_kelly else 1.0
    primary = bankroll * kelly_frac * multiplier
    primary = min(primary, bankroll * max_fraction)

    # Use Decimal for the final rounding to avoid float drift
    primary_d = Decimal(str(primary)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    primary = float(primary_d)

    return 0.0 if primary < min_bet else primary


def size_hedge(primary: float, p_market_primary: float) -> float:
    """
    Compute hedge bet size tiered on p_market_primary.
      >= 0.75 → ratio = 0.10
      >= 0.45 → ratio = 0.20
      <  0.45 → ratio = 0.40
    Returns primary * ratio, rounded to 2 dp.
    """
    if primary < 0.0:
        raise ValueError(f"primary must be >= 0, got {primary}")
    if not (0.0 < p_market_primary < 1.0):
        raise ValueError(f"p_market_primary must be in (0.0, 1.0), got {p_market_primary}")

    if p_market_primary >= 0.75:
        ratio = 0.10
    elif p_market_primary >= 0.45:
        ratio = 0.20
    else:
        ratio = 0.40

    hedge_d = (Decimal(str(primary)) * Decimal(str(ratio))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    return float(hedge_d)


def expected_value(
    primary: float,
    hedge: float,
    p_market_primary: float,
    p_market_hedge: float,
    p_true: float,
    fee: float = 0.02,
) -> float:
    """
    EV of the combined primary + hedge position.

    profit_if_primary_wins = (primary / p_market_primary) * (1-fee) - primary - hedge
    profit_if_hedge_wins   = (hedge   / p_market_hedge)   * (1-fee) - hedge   - primary
    EV = p_true * profit_primary + (1 - p_true) * profit_hedge
    """
    if primary < 0.0:
        raise ValueError(f"primary must be >= 0, got {primary}")
    if hedge < 0.0:
        raise ValueError(f"hedge must be >= 0, got {hedge}")
    if not (0.0 < p_market_primary < 1.0):
        raise ValueError(f"p_market_primary must be in (0.0, 1.0), got {p_market_primary}")
    if not (0.0 < p_market_hedge < 1.0):
        raise ValueError(f"p_market_hedge must be in (0.0, 1.0), got {p_market_hedge}")
    if not (0.0 < p_true < 1.0):
        raise ValueError(f"p_true must be in (0.0, 1.0), got {p_true}")
    if not (0.0 <= fee < 1.0):
        raise ValueError(f"fee must be in [0.0, 1.0), got {fee}")

    profit_primary = (primary / p_market_primary) * (1.0 - fee) - primary - hedge
    profit_hedge   = (hedge   / p_market_hedge)   * (1.0 - fee) - hedge   - primary
    return p_true * profit_primary + (1.0 - p_true) * profit_hedge


def breakeven_prob(
    p_market_primary: float,
    p_market_hedge: float,
    hedge_ratio: float,
    fee: float = 0.02,
) -> float:
    """
    Breakeven win probability for the combined position, normalized to primary=1.0.

    profit_primary = (1 / p_market_primary)*(1-fee) - 1 - hedge_ratio
    profit_hedge   = (hedge_ratio / p_market_hedge)*(1-fee) - hedge_ratio - 1
    breakeven = -profit_hedge / (profit_primary - profit_hedge)
    """
    if not (0.0 < p_market_primary < 1.0):
        raise ValueError(f"p_market_primary must be in (0.0, 1.0), got {p_market_primary}")
    if not (0.0 < p_market_hedge < 1.0):
        raise ValueError(f"p_market_hedge must be in (0.0, 1.0), got {p_market_hedge}")
    if hedge_ratio < 0.0:
        raise ValueError(f"hedge_ratio must be >= 0, got {hedge_ratio}")
    if not (0.0 <= fee < 1.0):
        raise ValueError(f"fee must be in [0.0, 1.0), got {fee}")

    profit_primary = (1.0 / p_market_primary) * (1.0 - fee) - 1.0 - hedge_ratio
    profit_hedge   = (hedge_ratio / p_market_hedge) * (1.0 - fee) - hedge_ratio - 1.0

    denom = profit_primary - profit_hedge
    if denom == 0.0:
        raise ValueError("profit_primary == profit_hedge: breakeven undefined")

    return -profit_hedge / denom
