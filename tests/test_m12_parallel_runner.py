"""True Windows-compatible spawn tests; all quote values are synthetic."""
import io
import json
from pathlib import Path
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import m12_continue_run as runner
from quant_research.market_price_volume_partial import observations_for_code


@pytest.fixture
def inputs(tmp_path):
    cfg = json.loads((ROOT / "configs/m12_continuation.json").read_text(encoding="utf-8"))
    days = json.loads((ROOT / cfg["calendar"]).read_text(encoding="utf-8"))["trading_dates"]
    codes = ["sh.600001", "sh.600000"]  # deliberately reversed
    cfg = dict(cfg, instruments=sorted(codes), identity_status_by_code={c: "KNOWN_IDENTITY" for c in codes})
    membership = {str(m): set(codes) for m in pd.period_range("2016-01", "2024-12", freq="M")}
    frames = {}
    for j, code in enumerate(codes):
        selected = days[:750] if j else days[250:750]
        price = 10 * np.exp((j + 1) * .0001 * np.arange(len(selected)))
        frames[code] = pd.DataFrame(dict(date=selected, code=code, open=price * .999,
            high=price * 1.01, low=price * .99, close=price, preclose=np.r_[price[0], price[:-1]],
            volume=1000000., amount=100000000., adjustflag=3., tradestatus=1., isST=0.))
        frames[code] = frames[code].loc[lambda x: x.date.ne("2017-01-26")]
    database = tmp_path / "synthetic.sqlite"
    with sqlite3.connect(database) as conn:
        pd.concat(frames.values(), ignore_index=True).to_sql("quotes", conn, index=False)
        conn.execute("CREATE INDEX by_code_date ON quotes(code,date)")
    return database, frames, codes, days, membership, cfg, ["2015-02-13", "2017-01-26"]


def csv_bytes(parts):
    stream = io.StringIO()
    for i, observations in enumerate(parts):
        frame = observations.drop(columns=["f10_required_dates"]).copy()
        for field in ("eligibility_reasons", "known_exclusion_reasons", "unknown_reasons", "descriptive_unknown_reasons"):
            frame[field] = frame[field].map(lambda value: json.dumps(value, ensure_ascii=False))
        frame.to_csv(stream, index=False, header=i == 0, float_format="%.17g")
    return stream.getvalue().encode("utf-8")


def test_real_spawn_matches_independent_serial_calculation_and_order(inputs):
    database, frames, codes, days, members, cfg, missing = inputs
    before = runner.sha(database)
    assert runner._WORKER_STATE is None  # only spawned children initialize their SQLite connection
    expected = []
    for code in sorted(codes):
        obs = observations_for_code(frames[code], code, days, members, cfg)
        expected.append(runner.mark_history_source_uncertainty(obs, missing))
    # No executor/worker/analytics mocks: ProcessPoolExecutor uses get_context('spawn').
    actual = list(runner.iter_code_observations(database, codes, days, members, cfg, missing, workers=2))
    assert [coverage["code"] for _, coverage in actual] == sorted(codes)
    assert runner._WORKER_STATE is None
    for (observed, coverage), reference in zip(actual, expected):
        pd.testing.assert_frame_equal(observed, reference, check_exact=True)
        code = coverage["code"]
        assert coverage == dict(code=code, identity_status="KNOWN_IDENTITY", raw_rows=len(frames[code]),
            first_observed=frames[code].date.min(), last_observed=frames[code].date.max(),
            missing_calendar_rows=len(days) - len(frames[code]), membership_months=108,
            eligible_months=int(reference.eligibility_status.eq("ELIGIBLE").sum()),
            paired_months=int(reference.pair_status.eq("PAIRED").sum()))
    assert csv_bytes([x for x, _ in actual]) == csv_bytes(expected)
    assert runner.sha(database) == before


def test_spawn_worker_error_is_propagated_not_skipped(inputs):
    database, _, codes, days, members, cfg, missing = inputs
    with sqlite3.connect(database) as conn:
        conn.execute("UPDATE quotes SET adjustflag=1 WHERE code=?", (sorted(codes)[0],))
    with pytest.raises(ValueError, match="adjustflag=3"):
        list(runner.iter_code_observations(database, codes, days, members, cfg, missing, workers=2))


def test_invalid_parallelism_and_duplicate_identity_rejected(inputs):
    database, _, codes, days, members, cfg, missing = inputs
    with pytest.raises(ValueError, match="one through four"):
        list(runner.iter_code_observations(database, codes, days, members, cfg, missing, workers=0))
    with pytest.raises(ValueError, match="Duplicate"):
        list(runner.iter_code_observations(database, codes + codes, days, members, cfg, missing))
