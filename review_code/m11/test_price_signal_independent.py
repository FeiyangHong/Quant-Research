"""Non-author M11 oracles: invented prices/calendar only; no source or returns IO.

Expected ranks, time offsets and feature values below are independent arithmetic,
not outputs copied from the implementation or from real research observations.
"""
from copy import deepcopy
import hashlib
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from quant_research.price_volume import (
    analyze_panel,
    calendar_block_bootstrap,
    spearman_rank_ic,
)


ROOT = Path(__file__).resolve().parents[2]


def test_spearman_average_ties_hand_calculated():
    # Mean rank = 4.5; centered products sum to 40.75; both SS = 41.5.
    result = spearman_rank_ic([1, 1, 3, 4, 5, 6, 7, 8],
                              [1, 2, 2, 4, 5, 6, 7, 8])
    assert result["n_pairs"] == 8
    assert result["rank_ic"] == pytest.approx(40.75 / 41.5, abs=1e-14)
    inverse = spearman_rank_ic(list(range(8)), list(reversed(range(8))))
    assert inverse["rank_ic"] == pytest.approx(-1.0, abs=1e-14)


def test_pairwise_missing_and_infinity_do_not_manufacture_eight_pairs():
    result = spearman_rank_ic([1, 2, 3, 4, 5, 6, 7, 8, np.nan],
                              [1, 2, 3, 4, 5, 6, 7, np.inf, 9])
    assert result["n_pairs"] == 7
    assert result["rank_ic"] is None
    constant = spearman_rank_ic([3] * 8, list(range(8)))
    assert constant["n_pairs"] == 8
    assert constant["rank_ic"] is None


def _independent_bootstrap(values, block, draws, seed):
    # Explicit scalar construction over calendar slots, retaining empty months.
    rng = np.random.default_rng(seed)
    sampled_means = []
    n = len(values)
    for _ in range(draws):
        chosen = []
        for _ in range(math.ceil(n / block)):
            first = int(rng.integers(0, n))
            for offset in range(block):
                chosen.append(values[(first + offset) % n])
        finite = [float(x) for x in chosen[:n] if math.isfinite(x)]
        if finite:
            sampled_means.append(sum(finite) / len(finite))
    return sampled_means


def test_bootstrap_calendar_gaps_are_not_compressed():
    values = [-.9, -.2, .1, .4, .6, .8] + [np.nan] * 6 + [.3, -.6, -.8, .9, .2, -.1]
    expected = _independent_bootstrap(values, 6, 73, 20261201)
    result = calendar_block_bootstrap(values, block_months=6, draws=73,
                                     seed=20261201, minimum_valid_months=12)
    assert result["n_months"] == 18
    assert result["n_valid_months"] == 12
    assert result["n_valid_draws"] == len(expected)
    assert result["n_undefined_draws"] == 73 - len(expected)
    expected_low, expected_high = np.percentile(expected, [2.5, 97.5])
    assert result["ci_low"] == pytest.approx(expected_low, abs=1e-14)
    assert result["ci_high"] == pytest.approx(expected_high, abs=1e-14)
    assert result["mean"] == pytest.approx(sum(x for x in values if math.isfinite(x)) / 12)


def test_twelve_calendar_months_are_not_twelve_observed_months():
    result = calendar_block_bootstrap([.1] * 11 + [np.nan], draws=73)
    assert result["n_months"] == 12
    assert result["n_valid_months"] == 11
    assert result["ci_low"] is None and result["ci_high"] is None


@pytest.fixture(scope="module")
def invented_panel():
    config = json.loads((ROOT / "configs/m11_price_volume.json").read_text(encoding="utf-8"))
    config = deepcopy(config)
    config["instruments"] = [f"sh.{600001 + i}" for i in range(8)]
    # Artificial closure is deliberate: offsets must use the supplied calendar.
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2015-01-01", "2024-12-31")
            if d.strftime("%Y-%m-%d") != "2016-02-01"]
    rows = []
    for j, code in enumerate(config["instruments"], 1):
        rate = j / 10000
        for i, day in enumerate(days):
            price = 10 * math.exp(rate * i)
            rows.append({"date": day, "code": code, "open": price,
                         "high": price, "low": price, "close": price,
                         "preclose": price / math.exp(rate), "volume": 1_000_000,
                         "amount": 40_000_000, "adjustflag": "3",
                         "tradestatus": "1", "pctChg": 100 * math.expm1(rate), "isST": "0"})
    raw = pd.DataFrame(rows)
    adjusted = raw.copy(deep=True)
    adjusted["adjustflag"] = "1"
    return raw, adjusted, days, config


@pytest.fixture(scope="module")
def invented_results(invented_panel):
    return analyze_panel(*invented_panel)


def _observation(result, code="sh.600001", anchor="2016-01-29"):
    observations = result[0]
    selected = observations.loc[(observations["code"] == code)
                                & (observations["anchor_date"] == anchor)]
    assert len(selected) == 1
    return selected.iloc[0]


def test_feature_and_label_clocks_use_trade_days_and_independent_arithmetic(invented_results):
    row = _observation(invented_results)
    assert row["release_date"] == "2016-02-02"
    assert row["label_open_date"] == "2016-02-03"
    assert row["label_close_date"] == "2016-03-01"
    assert row["f10"] == pytest.approx(105 / 10000, abs=1e-13)
    assert row["label_return"] == pytest.approx(math.expm1(19 / 10000), abs=1e-13)
    assert bool(row["trend200"]) is True
    assert row["volatility60"] == pytest.approx(0, abs=1e-12)
    assert row["median_amount20"] == 40_000_000
    monthly = invented_results[1]
    assert len(monthly) == 108
    january = monthly.loc[monthly["anchor_date"] == "2016-01-29"].iloc[0]
    assert january["n_pairs"] == 8
    assert january["rank_ic"] == pytest.approx(1.0)


def test_future_release_day_price_cannot_change_anchor_features(invented_panel, invented_results):
    raw, adjusted, days, config = invented_panel
    raw, adjusted = raw.copy(deep=True), adjusted.copy(deep=True)
    for frame in (raw, adjusted):
        mask = frame["date"] == "2016-02-02"
        frame.loc[mask, ["open", "high", "low", "close"]] *= 100
        frame.loc[mask, "amount"] *= 100
    revised = analyze_panel(raw, adjusted, days, config)
    before, after = _observation(invented_results), _observation(revised)
    for field in ("f10", "trend200", "volatility60", "median_amount20", "eligibility_status"):
        assert after[field] == before[field]


def test_unknown_amount_does_not_become_a_known_liquidity_failure(invented_panel):
    raw, adjusted, days, config = invented_panel
    raw, adjusted = raw.copy(deep=True), adjusted.copy(deep=True)
    for frame in (raw, adjusted):
        mask = (frame["date"] == "2016-01-22") & (frame["code"] == "sh.600001")
        frame.loc[mask, "amount"] = np.nan
    result = analyze_panel(raw, adjusted, days, config)
    row = _observation(result)
    assert "UNKNOWN" in row["eligibility_status"]
    assert "AMOUNT" in str(row["eligibility_reasons"]).upper()
    january = result[1].loc[result[1]["anchor_date"] == "2016-01-29"].iloc[0]
    assert january["n_pairs"] == 7
    assert pd.isna(january["rank_ic"])


def test_risk_is_exactly_sixty_simple_returns_with_sample_variance(invented_panel):
    raw, adjusted, days, config = invented_panel
    raw, adjusted = raw.copy(deep=True), adjusted.copy(deep=True)
    end = days.index("2016-01-29")
    price = 100.0
    for offset, day in enumerate(days[end - 60:end + 1]):
        previous = price
        if offset:
            price *= 1.01 if offset % 2 else .99
        for frame in (raw, adjusted):
            mask = (frame["date"] == day) & (frame["code"] == "sh.600001")
            frame.loc[mask, ["open", "high", "low", "close"]] = price
            frame.loc[mask, "preclose"] = previous
    row = _observation(analyze_panel(raw, adjusted, days, config))
    # Thirty +1% and thirty -1% returns; mean=0, sum squared=0.006.
    expected_annualized = math.sqrt(252 * .006 / 59)
    assert row["volatility60"] == pytest.approx(expected_annualized, abs=1e-12)


def test_missing_entire_security_is_retained_as_unknown_not_zero_or_replacement(invented_panel):
    raw, adjusted, days, config = invented_panel
    config = deepcopy(config)
    missing_code = config["instruments"][-1]
    config["source_query_failures"] = {missing_code: ["raw", "adjusted"]}
    raw = raw.loc[raw["code"] != missing_code].copy()
    adjusted = adjusted.loc[adjusted["code"] != missing_code].copy()
    observations, monthly, _ = analyze_panel(raw, adjusted, days, config)
    absent = observations.loc[observations["code"] == missing_code]
    assert len(observations) == 8 * 108
    assert len(absent) == 108
    assert absent["eligibility_status"].eq("UNKNOWN").all()
    assert absent["label_return"].isna().all()
    assert absent["label_status"].eq("UNKNOWN_SOURCE_QUERY").all()
    assert absent["unknown_reasons"].map(lambda reasons: "SOURCE_RAW_QUERY_FAILED" in reasons).all()
    assert absent["known_exclusion_reasons"].map(lambda reasons: "INSUFFICIENT_OBSERVED_HISTORY" not in reasons).all()
    assert not absent["pair_status"].eq("PAIRED").any()
    assert monthly["n_sample"].eq(8).all()
    assert monthly["n_pairs"].le(7).all()
    assert monthly["rank_ic"].isna().all()


def test_split_and_holdout_boundaries_are_recorded_not_silently_dropped(invented_results):
    development_last = _observation(invented_results, anchor="2021-12-31")
    holdout_last = _observation(invented_results, anchor="2024-12-31")
    assert development_last["label_status"] == "PURGED_CROSS_PERIOD"
    assert pd.isna(development_last["label_return"])
    assert holdout_last["label_status"] == "CENSORED_HOLDOUT"
    assert pd.isna(holdout_last["label_return"])


def _runner():
    spec = importlib.util.spec_from_file_location("independent_m11_run", ROOT / "scripts/m11_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _invented_archive(tmp_path, *, infinite_prefix=False, shortened_query=False):
    """Create only invented local SDK-shaped records; hashes bind their bytes."""
    config = json.loads((ROOT / "configs/m11_price_volume.json").read_text(encoding="utf-8"))
    config["instruments"] = ["sh.600001", "sh.600002"]
    data = json.dumps(config).encode("utf-8")
    (tmp_path / "CONFIG.json").write_bytes(data)
    config_hash = hashlib.sha256(data).hexdigest()
    fields = "date,code,open,high,low,close,preclose,volume,amount,adjustflag,turn,tradestatus,pctChg,isST".split(",")
    days = ["2015-01-02", "2015-01-05"]
    entries = []
    for code in config["instruments"]:
        for kind in ("raw", "adjusted", "factors", "prefix"):
            query = {"code": code, "kind": kind, "start": config["start"],
                     "end": "2021-12-31" if kind == "prefix" else config["end"]}
            if shortened_query and code == config["instruments"][0] and kind == "raw":
                query["start"] = "2015-01-02"
            if kind == "factors":
                response_fields = ["code", "dividOperateDate", "foreAdjustFactor", "backAdjustFactor", "adjustFactor"]
                rows = []
            else:
                flag = "3" if kind == "raw" else "1"
                query.update(adjustflag=flag, fields=",".join(fields), frequency="d")
                response_fields = fields
                rows = [[day, code, "10", "10", "10", "10", "10", "1000000", "40000000",
                         flag, "0.1", "1", "0", "0"] for day in days]
                if infinite_prefix and code == config["instruments"][0] and kind == "prefix":
                    rows[0][fields.index("open")] = "inf"
                    rows[0][fields.index("high")] = "inf"
            payload = {"query": query, "status": "SUCCESS", "config_sha256": config_hash,
                       "fields": response_fields, "rows": rows}
            name = f"{code}_{kind}.json"
            encoded = json.dumps(payload).encode("utf-8")
            (tmp_path / name).write_bytes(encoded)
            entries.append({"query": query, "status": "SUCCESS", "raw_path": name,
                            "sha256": hashlib.sha256(encoded).hexdigest(), "row_count": len(rows)})
    receipt = {"config_sha256": config_hash, "queries": entries, "status": "COMPLETE",
               "used": {"source_attempts": 0, "saved_response_bytes": 0}}
    (tmp_path / "SOURCE_RECEIPT.json").write_text(json.dumps(receipt), encoding="utf-8")
    return tmp_path, config, days


def test_prefix_infinite_price_mismatch_cannot_pass_on_other_finite_cells(tmp_path):
    args = _invented_archive(tmp_path, infinite_prefix=True)
    audit, _ = _runner().audit_source(*args)
    assert audit["status"] == "BLOCKED_SOURCE_AUDIT"
    assert any(item["code"] == "sh.600001" and item["field"] == "prefix"
               for item in audit["blockers"])


def test_hash_bound_payload_still_requires_the_frozen_query_range(tmp_path):
    args = _invented_archive(tmp_path, shortened_query=True)
    with pytest.raises(ValueError, match="preregistered source interval"):
        _runner().audit_source(*args)


def test_unchanged_synthetic_archive_passes_the_same_source_gate(tmp_path):
    audit, _ = _runner().audit_source(*_invented_archive(tmp_path))
    assert audit["status"] == "PASS_PRICE_DIAGNOSTICS_ONLY"
    assert not audit["blockers"]
    assert all(check["status"] == "PASS" for check in audit["prefix_checks"])


def _set_synthetic_query_status(source, code, kind, status):
    path = source / "SOURCE_RECEIPT.json"
    receipt = json.loads(path.read_text(encoding="utf-8"))
    for entry in receipt["queries"]:
        if entry["query"]["code"] == code and entry["query"]["kind"] == kind:
            entry["status"] = status
    path.write_text(json.dumps(receipt), encoding="utf-8")


def test_transport_gap_is_partial_and_failed_payload_rows_are_not_used(tmp_path):
    args = _invented_archive(tmp_path)
    _set_synthetic_query_status(args[0], "sh.600002", "raw", "FAILED")
    audit, frames = _runner().audit_source(*args)
    assert audit["status"] == "PARTIAL_SOURCE"
    assert not audit["blockers"]
    assert ("sh.600002", "raw") not in frames
    assert any(gap["code"] == "sh.600002" and gap["field"] == "raw" for gap in audit["data_gaps"])
    assert all(check["status"] == "PASS" for check in audit["prefix_checks"])


@pytest.mark.parametrize("kind,status", [("prefix", "FAILED"), ("raw", "RESPONSE_REJECTED")])
def test_required_prefix_or_rejected_response_remains_a_hard_blocker(tmp_path, kind, status):
    args = _invented_archive(tmp_path)
    _set_synthetic_query_status(args[0], "sh.600002", kind, status)
    audit, _ = _runner().audit_source(*args)
    assert audit["status"] == "BLOCKED_SOURCE_AUDIT"
    assert any(issue["code"] == "sh.600002" and issue["field"] == kind for issue in audit["blockers"])


@pytest.mark.parametrize("mutation", ["none", "prior_hash", "budget_reset"])
def test_inherited_source_needs_bound_prior_receipt_and_cumulative_budget(tmp_path, mutation):
    previous, current = tmp_path / "previous", tmp_path / "current"
    previous.mkdir()
    current.mkdir()
    _, config, days = _invented_archive(previous)
    prior_path = previous / "SOURCE_RECEIPT.json"
    prior = json.loads(prior_path.read_text(encoding="utf-8"))
    prior["used"] = {"source_attempts": 2, "saved_response_bytes": 100}
    prior_bytes = json.dumps(prior).encode("utf-8")
    prior_path.write_bytes(prior_bytes)
    (current / "CONFIG.json").write_bytes((previous / "CONFIG.json").read_bytes())
    (current / "PRIOR_RECEIPT.json").write_bytes(prior_bytes + (b" " if mutation == "prior_hash" else b""))
    resumed = deepcopy(prior)
    resumed["used"] = {"source_attempts": 1 if mutation == "budget_reset" else 3,
                       "saved_response_bytes": 100}
    resumed["prior_receipt"] = {"path": str(prior_path), "archived_copy": "PRIOR_RECEIPT.json",
                                "sha256": hashlib.sha256(prior_bytes).hexdigest()}
    for entry in resumed["queries"]:
        entry["raw_path"] = str((previous / entry["raw_path"]).resolve())
    (current / "SOURCE_RECEIPT.json").write_text(json.dumps(resumed), encoding="utf-8")
    if mutation == "none":
        audit, _ = _runner().audit_source(current, config, days)
        assert audit["status"] == "PASS_PRICE_DIAGNOSTICS_ONLY"
    else:
        expected = "Prior receipt chain hash mismatch" if mutation == "prior_hash" else "Prior cumulative budget was reset"
        with pytest.raises(ValueError, match=expected):
            _runner().audit_source(current, config, days)

