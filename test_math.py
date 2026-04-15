"""
test_math.py — pytest tests for math_engine.py
All must pass before the bot is built.
"""
import math
import pytest
from math_engine import (
    kelly_fraction,
    size_primary,
    size_hedge,
    expected_value,
    breakeven_prob,
)


# ── kelly_fraction ────────────────────────────────────────────────────────────

class TestKellyFraction:
    def test_spec_example_exact(self):
        """The spec mandates: kelly_fraction(0.597, 0.50) == 0.194 exactly."""
        result = kelly_fraction(0.597, 0.50)
        expected = (0.597 - 0.50) / (1.0 - 0.50)  # 0.194 exactly
        assert result == pytest.approx(expected, rel=1e-9)
        assert result == pytest.approx(0.194, rel=1e-9)

    def test_no_edge_returns_zero(self):
        assert kelly_fraction(0.50, 0.50) == 0.0

    def test_negative_edge_returns_zero(self):
        assert kelly_fraction(0.40, 0.60) == 0.0

    def test_positive_edge(self):
        # p_true=0.6, p_market=0.4 → edge=0.2, denom=0.6 → 0.333...
        result = kelly_fraction(0.6, 0.4)
        assert result == pytest.approx(0.2 / 0.6, rel=1e-9)

    def test_raises_p_true_zero(self):
        with pytest.raises(ValueError):
            kelly_fraction(0.0, 0.5)

    def test_raises_p_true_one(self):
        with pytest.raises(ValueError):
            kelly_fraction(1.0, 0.5)

    def test_raises_p_market_zero(self):
        with pytest.raises(ValueError):
            kelly_fraction(0.6, 0.0)

    def test_raises_p_market_one(self):
        with pytest.raises(ValueError):
            kelly_fraction(0.6, 1.0)

    def test_raises_p_true_negative(self):
        with pytest.raises(ValueError):
            kelly_fraction(-0.1, 0.5)

    def test_raises_p_market_above_one(self):
        with pytest.raises(ValueError):
            kelly_fraction(0.6, 1.1)

    def test_very_small_edge(self):
        result = kelly_fraction(0.501, 0.50)
        assert result == pytest.approx(0.001 / 0.50, rel=1e-9)

    def test_large_edge(self):
        result = kelly_fraction(0.9, 0.1)
        assert result == pytest.approx(0.8 / 0.9, rel=1e-9)


# ── size_primary ──────────────────────────────────────────────────────────────

class TestSizePrimary:
    def test_half_kelly_default(self):
        # bankroll=200, kelly=0.194, half=True → 200 * 0.194 * 0.5 = 19.40
        # max_fraction cap: 200 * 0.08 = 16.00 → capped at 16.00
        result = size_primary(200.0, 0.194)
        assert result == pytest.approx(16.0, abs=0.01)

    def test_full_kelly(self):
        # bankroll=200, kelly=0.194, half=False → 200 * 0.194 = 38.80
        # cap: 200 * 0.08 = 16.00 → capped at 16.00
        result = size_primary(200.0, 0.194, half_kelly=False)
        assert result == pytest.approx(16.0, abs=0.01)

    def test_small_kelly_no_cap_hit(self):
        # bankroll=200, kelly=0.02, half=True → 200 * 0.02 * 0.5 = 2.00 < min_bet=5 → 0.0
        result = size_primary(200.0, 0.02)
        assert result == 0.0

    def test_kelly_zero_returns_zero(self):
        result = size_primary(200.0, 0.0)
        assert result == 0.0

    def test_below_min_bet_returns_zero(self):
        # bankroll=10, kelly=0.01, half=True → 10*0.01*0.5 = 0.05 < 5.0
        result = size_primary(10.0, 0.01, min_bet=5.0)
        assert result == 0.0

    def test_exactly_at_min_bet(self):
        # We need bankroll * kelly * 0.5 >= 5.0
        # bankroll=200, kelly=0.05, half=True → 200*0.05*0.5=5.00 → exactly min_bet
        result = size_primary(200.0, 0.05, min_bet=5.0)
        assert result == pytest.approx(5.0, abs=0.01)

    def test_max_fraction_cap(self):
        # bankroll=1000, kelly=0.50, half=True → 1000*0.50*0.5=250, cap=1000*0.08=80
        result = size_primary(1000.0, 0.50, max_fraction=0.08)
        assert result == pytest.approx(80.0, abs=0.01)

    def test_raises_negative_bankroll(self):
        with pytest.raises(ValueError):
            size_primary(-100.0, 0.194)

    def test_raises_zero_bankroll(self):
        with pytest.raises(ValueError):
            size_primary(0.0, 0.194)

    def test_raises_negative_kelly(self):
        with pytest.raises(ValueError):
            size_primary(200.0, -0.1)


# ── size_hedge ────────────────────────────────────────────────────────────────

class TestSizeHedge:
    def test_high_prob_ratio_010(self):
        # p_market >= 0.75 → ratio = 0.10
        result = size_hedge(100.0, 0.80)
        assert result == pytest.approx(10.0, abs=0.01)

    def test_mid_prob_ratio_020(self):
        # 0.45 <= p_market < 0.75 → ratio = 0.20
        result = size_hedge(100.0, 0.50)
        assert result == pytest.approx(20.0, abs=0.01)

    def test_low_prob_ratio_040(self):
        # p_market < 0.45 → ratio = 0.40
        result = size_hedge(100.0, 0.30)
        assert result == pytest.approx(40.0, abs=0.01)

    def test_boundary_075_is_high(self):
        result = size_hedge(100.0, 0.75)
        assert result == pytest.approx(10.0, abs=0.01)

    def test_boundary_045_is_mid(self):
        result = size_hedge(100.0, 0.45)
        assert result == pytest.approx(20.0, abs=0.01)

    def test_boundary_just_below_045_is_low(self):
        result = size_hedge(100.0, 0.4499)
        assert result == pytest.approx(40.0, abs=0.01)

    def test_raises_negative_primary(self):
        with pytest.raises(ValueError):
            size_hedge(-10.0, 0.50)

    def test_raises_p_market_zero(self):
        with pytest.raises(ValueError):
            size_hedge(100.0, 0.0)

    def test_raises_p_market_one(self):
        with pytest.raises(ValueError):
            size_hedge(100.0, 1.0)

    def test_zero_primary_returns_zero(self):
        result = size_hedge(0.0, 0.50)
        assert result == 0.0


# ── expected_value ────────────────────────────────────────────────────────────

class TestExpectedValue:
    def test_fair_odds_positive_ev(self):
        # primary=16, hedge=3.2, p_mkt_primary=0.50, p_mkt_hedge=0.50, p_true=0.597
        # profit_primary = (16/0.50)*0.98 - 16 - 3.2 = 31.36 - 19.2 = 12.16
        # profit_hedge   = (3.2/0.50)*0.98 - 3.2 - 16 = 6.272 - 19.2 = -12.928
        # EV = 0.597*12.16 + 0.403*(-12.928)
        primary, hedge = 16.0, 3.2
        p_mp, p_mh, p_true = 0.50, 0.50, 0.597
        profit_primary = (primary / p_mp) * 0.98 - primary - hedge
        profit_hedge   = (hedge   / p_mh) * 0.98 - hedge   - primary
        expected = p_true * profit_primary + (1.0 - p_true) * profit_hedge
        result = expected_value(primary, hedge, p_mp, p_mh, p_true)
        assert result == pytest.approx(expected, rel=1e-9)
        assert result > 0.0  # should be positive with validated edge

    def test_zero_primary_zero_hedge(self):
        result = expected_value(0.0, 0.0, 0.50, 0.50, 0.597)
        assert result == 0.0

    def test_unfavorable_odds_negative_ev(self):
        # Even with p_true=0.597, if p_market_primary=0.90 there's no edge
        result = expected_value(10.0, 1.0, 0.90, 0.10, 0.597)
        assert result < 0.0

    def test_raises_invalid_p_true(self):
        with pytest.raises(ValueError):
            expected_value(10.0, 2.0, 0.50, 0.50, 1.0)

    def test_raises_invalid_p_market_primary(self):
        with pytest.raises(ValueError):
            expected_value(10.0, 2.0, 0.0, 0.50, 0.597)

    def test_raises_invalid_fee(self):
        with pytest.raises(ValueError):
            expected_value(10.0, 2.0, 0.50, 0.50, 0.597, fee=1.5)

    def test_no_fee_higher_ev(self):
        ev_fee    = expected_value(16.0, 3.2, 0.50, 0.50, 0.597, fee=0.02)
        ev_no_fee = expected_value(16.0, 3.2, 0.50, 0.50, 0.597, fee=0.00)
        assert ev_no_fee > ev_fee


# ── breakeven_prob ────────────────────────────────────────────────────────────

class TestBreakevenProb:
    def test_symmetric_market(self):
        # p_mp=0.50, p_mh=0.50, hedge_ratio=0.20, fee=0.02
        # profit_primary = (1/0.50)*0.98 - 1 - 0.20 = 1.96 - 1.20 = 0.76
        # profit_hedge   = (0.20/0.50)*0.98 - 0.20 - 1 = 0.392 - 1.20 = -0.808
        # be = 0.808 / (0.76 + 0.808) = 0.808/1.568
        p_mp, p_mh, hr = 0.50, 0.50, 0.20
        profit_primary = (1.0 / p_mp) * 0.98 - 1.0 - hr
        profit_hedge   = (hr / p_mh) * 0.98 - hr - 1.0
        expected = -profit_hedge / (profit_primary - profit_hedge)
        result = breakeven_prob(p_mp, p_mh, hr)
        assert result == pytest.approx(expected, rel=1e-9)

    def test_breakeven_below_p_true(self):
        # With fair 50/50 market and 20% hedge ratio, breakeven should be < 0.597
        result = breakeven_prob(0.50, 0.50, 0.20)
        assert result < 0.597

    def test_breakeven_above_50pct(self):
        # With 2% fee, breakeven must be > 0.50 (fee erodes edge)
        result = breakeven_prob(0.50, 0.50, 0.20)
        assert result > 0.50

    def test_raises_invalid_p_market(self):
        with pytest.raises(ValueError):
            breakeven_prob(0.0, 0.50, 0.20)

    def test_raises_negative_hedge_ratio(self):
        with pytest.raises(ValueError):
            breakeven_prob(0.50, 0.50, -0.10)

    def test_raises_invalid_fee(self):
        with pytest.raises(ValueError):
            breakeven_prob(0.50, 0.50, 0.20, fee=1.0)

    def test_zero_hedge_ratio(self):
        # No hedge: breakeven = just need to cover the fee
        result = breakeven_prob(0.50, 0.50, 0.0)
        assert 0.50 < result < 0.60


# ── integration: realistic trade scenario ────────────────────────────────────

class TestIntegration:
    def test_full_trade_positive_ev(self):
        """Replicate the spec's expected scenario end-to-end."""
        p_true = 0.597
        p_market = 0.50
        bankroll = 200.0

        kf = kelly_fraction(p_true, p_market)
        assert kf == pytest.approx(0.194, rel=1e-9)

        primary = size_primary(bankroll, kf, half_kelly=True, max_fraction=0.08)
        # 200 * 0.194 * 0.5 = 19.40, but capped at 200*0.08=16.00
        assert primary == pytest.approx(16.0, abs=0.01)

        hedge = size_hedge(primary, p_market)
        # p_market=0.50 → ratio=0.20 → 16*0.20=3.20
        assert hedge == pytest.approx(3.2, abs=0.01)

        ev = expected_value(primary, hedge, p_market, 1.0 - p_market, p_true)
        assert ev > 0.0

        hr = hedge / primary
        be = breakeven_prob(p_market, 1.0 - p_market, hr)
        assert 0.50 < be < p_true

    def test_no_edge_skips_trade(self):
        """When market price == p_true, Kelly returns 0 and no trade is sized."""
        kf = kelly_fraction(0.597, 0.597 - 1e-10)
        # Tiny positive edge → very small kelly, but primary will be < min_bet
        primary = size_primary(200.0, kf, min_bet=5.0)
        # Edge is ~0, bet size should be 0
        assert primary == 0.0 or primary < 5.0

    def test_kelly_at_exact_spec_value(self):
        """Spec: kelly_fraction(0.597, 0.50) == 0.194 exactly (within float precision)."""
        kf = kelly_fraction(0.597, 0.50)
        # (0.597 - 0.50) / (1 - 0.50) = 0.097 / 0.50 = 0.194
        assert kf == pytest.approx(0.194, rel=1e-12)
