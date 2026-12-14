"""Unit tests for the thesis pipeline maths (no network, no data files)."""

import numpy as np
import pytest

from thesis.glint import AZ, TILT, fit, log_prior, spec_normal, tilt_az, unit
from thesis.spatial import gi_star, morans_i, neighbours


def test_specular_normal_bisects_sun_and_view():
    n = spec_normal(np.array([40.0]), np.array([180.0]), np.array([0.0]), np.array([0.0]))
    t, a = tilt_az(n)
    assert t[0] == pytest.approx(20.0, abs=1e-6)          # half the sun zenith for a nadir view
    assert a[0] == pytest.approx(180.0, abs=1e-6)


def test_unit_vectors_are_normalised():
    v = unit(np.array([0, 30, 89.0]), np.array([0, 135, 270.0]))
    assert np.allclose(np.linalg.norm(v, axis=-1), 1)


def test_glint_fit_recovers_known_orientation():
    rng = np.random.default_rng(0)
    K = 150
    ns = spec_normal(rng.uniform(25, 60, K), rng.uniform(125, 170, K), rng.uniform(0, 10, K), rng.uniform(0, 360, K))
    true = unit(20.0, 150.0)
    th = np.degrees(np.arccos(np.clip(ns @ true, -1, 1)))
    r = 0.2 + 0.4 * np.exp(-th ** 2 / (2 * 4.0 ** 2)) + rng.normal(0, 0.01, K)
    res = fit(r, ns, log_prior())
    assert res["status"] == "ok" and res["glint_detected"]
    n_hat = unit(res["tilt_map"], res["az_map"])
    assert np.degrees(np.arccos(np.clip(n_hat @ true, -1, 1))) < 5


def test_glint_fit_reports_no_glint_for_flat_noise():
    rng = np.random.default_rng(1)
    K = 120
    ns = spec_normal(rng.uniform(25, 60, K), rng.uniform(125, 170, K), rng.uniform(0, 10, K), rng.uniform(0, 360, K))
    res = fit(0.2 + rng.normal(0, 0.01, K), ns, log_prior())
    assert not res["glint_detected"]


def test_prior_shapes_match_grid():
    assert log_prior(roof_edge_az=37.0).shape == (len(TILT), len(AZ))


def test_morans_i_detects_clustering_and_randomness():
    nx = ny = 12
    nb = neighbours(nx, ny)
    yy, xx = np.mgrid[0:ny, 0:nx]
    clustered = (xx < 6).astype(float).ravel()
    assert morans_i(clustered, nb, perms=199)["p_perm"] < 0.01
    rnd = np.random.default_rng(3).random(nx * ny)
    assert morans_i(rnd, nb, perms=199)["p_perm"] > 0.01


def test_gi_star_flags_a_hot_block():
    nx = ny = 10
    x = np.zeros(nx * ny)
    x[[44, 45, 54, 55]] = 10
    z = gi_star(x, neighbours(nx, ny, self_=True))
    assert z[44] > 2.576 and abs(z[0]) < 1.645


def test_baseline_offset_harmonisation():
    from types import SimpleNamespace
    from thesis.s2ts import offset_for
    it = lambda pb, applied: SimpleNamespace(properties={"s2:processing_baseline": pb, "earthsearch:boa_offset_applied": applied})
    assert offset_for(it("02.11", False)) == 0
    assert offset_for(it("04.00", False)) == 1000
    assert offset_for(it("05.09", True)) == 0
