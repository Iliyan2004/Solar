import numpy as np
import pytest

from backend.app.services.planner import _balance, load_matrix


def test_load_matrix_energy_matches_inputs():
    L = load_matrix([{"watts": 1000, "quantity": 2, "hours_per_day": 3.5, "start_hour": 22, "duty_cycle": 0.5, "season": "all"}], 4)
    assert L.shape == (12, 24)
    assert L[0].sum() == pytest.approx(1.0 * 2 * 0.5 * 3.5 * 4)       # kWh per day
    assert L[0][23] > 0 and L[0][0] > 0 and L[0][1] > 0                  # wraps past midnight


def test_season_filter():
    L = load_matrix([{"watts": 100, "hours_per_day": 1, "season": "summer"}])
    assert L[0].sum() == 0 and L[5].sum() > 0 and L[10].sum() == 0 or L[10].sum() == 0


def test_balance_conserves_energy_without_and_with_battery():
    rng = np.random.default_rng(1)
    pv = np.clip(np.sin(np.linspace(0, 40 * np.pi, 960)), 0, None) * 2
    load = rng.uniform(0.2, 1.0, 960)
    for batt in (0.0, 8.0):
        d, e, i = _balance(pv, load, 1.0, batt)
        assert np.allclose(d + i, load, atol=1e-9)                      # load = served + imported
        assert (e >= -1e-12).all() and (i >= -1e-12).all()
        if batt == 0:
            assert np.allclose(d + e, pv)
        else:
            assert (d + e).sum() <= pv.sum() + 1e-6                     # battery cannot create energy
