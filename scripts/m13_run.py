"""Offline M13 run on the final licensed M12 cache. No market connector."""
import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from quant_research.low_volatility import calendar_states, evaluate_month, form_groups, qualify, summarize_periods
from quant_research.market_price_volume import MONTHS, PRICE_BASIS


CONFIG_SHA = "95781efd0f98ba334557516721c1dcef0131ab4c3c07e3077a3e98fd3aa49e84"
CODE_FILES = ("scripts/m13_run.py", "src/quant_research/low_volatility.py",
              "src/quant_research/market_price_volume.py", "src/quant_research/price_volume.py")
PUBLIC_M12 = ROOT / "reports/m12_gap_repair"
ANCHOR_COLUMNS = ["month", "code", "period", "anchor_date", "release_date", "release_at",
                  "price_basis", "membership_status", "identity_status", "historical_rows",
                  "history_evidence_status", "raw_anchor_tradestatus", "raw_anchor_is_st",
                  "chain_history", "volatility60", "median_amount20"]
LABEL_COLUMNS = ["label_open_date", "label_close_date", "label_status", "label_return",
                 "label_missing_rows", "label_suspended_sessions", "label_st_sessions"]
INTEGER_COLUMNS = ["raw_anchor_tradestatus", "raw_anchor_is_st", "label_missing_rows",
                   "label_suspended_sessions", "label_st_sessions", "endpoint_suspended",
                   "internal_suspended", "future_st"]


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as source:
        for block in iter(lambda: source.read(4 * 1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def verified(path, expected):
    actual = sha(path)
    if actual != expected:
        raise ValueError(f"Frozen input SHA-256 mismatch at {path}, expected {expected}, got {actual}")
    return actual


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def progress(stage, **details):
    print(json.dumps({"stage": stage, **details}), file=sys.stderr, flush=True)


def verify_inputs(config, source, receipt):
    hashes = config["input_hashes"]
    public_manifest = PUBLIC_M12 / "LOCAL_ARTIFACT_HASHES.json"
    if read_json(public_manifest) != hashes:
        raise ValueError("Frozen M12 manifest/config disagreement")
    inputs = {name: verified(source / name, hashes[name])
              for name in ("OBSERVATIONS.csv", "quotes.sqlite", "PROVENANCE.json", "PARTITION_COVERAGE.csv")}
    for name, size in (("OBSERVATIONS.csv", 271899669), ("quotes.sqlite", 805502976)):
        if (source / name).stat().st_size != size:
            raise ValueError(f"Wrong size for {name}")
    public_provenance = PUBLIC_M12 / "PROVENANCE.json"
    verified(public_provenance, hashes["PROVENANCE.json"])
    provenance = read_json(public_provenance)
    if (provenance["data_revision"]["id"] != "M12_GAP_REPAIR_V1"
            or provenance["source_receipt_sha256"] != config["source_receipt_sha256"]
            or provenance["calendar_sha256"] != config["calendar_sha256"]):
        raise ValueError("Wrong M12 revision, calendar, or source receipt")
    calendar = ROOT / config["calendar"]
    inputs["calendar"] = verified(calendar, config["calendar_sha256"])
    inputs["source_receipt"] = verified(receipt, config["source_receipt_sha256"])
    inputs["public_m12_manifest"] = sha(public_manifest)
    dates = read_json(calendar)["trading_dates"]
    if len(dates) != 2431 or dates != sorted(set(dates)) or not "2015-01-01" <= dates[0] <= dates[-1] <= "2024-12-31":
        raise ValueError("Invalid frozen calendar")
    coverage = pd.read_csv(source / "PARTITION_COVERAGE.csv", usecols=["kind", "status"])
    n_missing = int((coverage.kind.eq("daily") & coverage.status.ne("SUCCESS")).sum())
    if n_missing != 115:
        raise ValueError("Frozen M12 missing-day count differs")
    return dates, inputs, n_missing


def validate_grid(grid, dates):
    codes = grid.code.drop_duplicates().to_numpy()
    if (len(codes) != 4745 or len(grid) != len(codes) * len(MONTHS)
            or not np.array_equal(codes, np.sort(codes))
            or not np.array_equal(grid.code, np.repeat(codes, len(MONTHS)))
            or not np.array_equal(grid.month, np.tile(MONTHS, len(codes)))):
        raise ValueError("Expected complete ordered 4745 x 108 identity-month grid")
    known = grid.loc[grid.identity_status.eq("KNOWN_IDENTITY"), "code"]
    if not (grid.price_basis.eq(PRICE_BASIS).all()
            and known.str.fullmatch(r"sh\.60[0-9]{4}|sz\.(?:000|001|002|003|300|301)[0-9]{3}").all()):
        raise ValueError("Frozen price basis or registered code universe mismatch")
    month_ends = {date[:7]: i for i, date in enumerate(dates)}
    anchors = np.asarray([month_ends[m] for m in MONTHS])
    def at_offset(n):
        return [dates[a + n] if a + n < len(dates) else "" for a in anchors]
    expected = {"anchor_date": at_offset(0), "release_date": at_offset(1), "label_open_date": at_offset(2),
                "label_close_date": at_offset(21),
                "release_at": [d + "T21:00:00+08:00" if d else "" for d in at_offset(1)],
                "period": ["development" if m < "2022" else "validation" for m in MONTHS]}
    for column, values in expected.items():
        if not np.array_equal(grid[column].fillna(""), np.tile(values, len(codes))):
            raise ValueError(f"Calendar mismatch in {column}")
    period_end = ["2021-12-31" if m < "2022" else "2024-12-31" for m in MONTHS]
    in_period = np.array([bool(end and end <= bound) for end, bound in zip(at_offset(21), period_end)])
    return codes, anchors, in_period


def all_statuses(database, codes, dates, anchors, in_period):
    """One bounded read per security. Materialize only statuses on the legal calendar."""
    positions = {day: i for i, day in enumerate(dates)}
    n_months = len(anchors)
    past = {k: np.empty((len(codes), n_months), dtype=np.int16) for k in ("trade60_suspended", "trade60_unknown")}
    later = {k: np.empty((len(codes), n_months)) for k in ("endpoint_suspended", "internal_suspended", "future_st")}
    for suffix in ("-wal", "-journal"):
        if Path(str(database) + suffix).exists():
            raise ValueError("Frozen SQLite must be a standalone checkpointed file")
    uri = database.resolve().as_uri() + "?mode=ro&immutable=1"
    sql = "SELECT date, tradestatus, isST FROM quotes WHERE code=? AND date BETWEEN ? AND ? ORDER BY date"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for i, code in enumerate(codes):
            trade = np.full(len(dates), -1, dtype=np.int8)
            st = np.full(len(dates), -1, dtype=np.int8)
            for day, trading, is_st in db.execute(sql, (str(code), dates[0], dates[-1])):
                j = positions[day]
                if trading in (0, 1):
                    trade[j] = trading
                if is_st in (0, 1):
                    st[j] = is_st
            history, future = calendar_states(trade, st, anchors, in_period)
            for field in past:
                past[field][i] = history[field]
            for field in later:
                later[field][i] = future[field]
            if (i + 1) % 1000 == 0 or i + 1 == len(codes):
                progress("read_frozen_statuses", codes_complete=i + 1, codes_total=len(codes))
    return (pd.DataFrame({field: values.ravel() for field, values in arrays.items()}) for arrays in (past, later))


def analyze(grid, past, later):
    anchor = grid[ANCHOR_COLUMNS].join(past)
    anchor = anchor.join(qualify(anchor))
    anchor = anchor.join(form_groups(anchor))
    observations = anchor.join(grid[LABEL_COLUMNS]).join(later)
    observations["next_membership_status"] = observations.groupby("code", sort=False).membership_status.shift(-1).fillna(
        "UNKNOWN_MEMBERSHIP")
    monthly_rows, group_rows = [], []
    for _, month in observations.groupby("month", sort=True):
        monthly, groups = evaluate_month(month)
        monthly_rows.append(monthly)
        group_rows.extend(groups)
    monthly = pd.DataFrame(monthly_rows)
    yearly = monthly.assign(year=monthly.month.str[:4]).groupby(["year", "period"], as_index=False).agg(
        n_months=("month", "size"), n_valid_months=("rank_ic", "count"), n_pairs=("n_pairs", "sum"),
        n_eligible=("n_eligible", "sum"))
    summary = dict(study_id="M13_LOWVOL_V1", n_candidates=observations.code.nunique(), n_months=len(monthly),
                   n_security_months=len(observations), n_pairs=int(monthly.n_pairs.sum()),
                   periods=summarize_periods(monthly), real_accounts=0, new_market_requests=0,
                   new_cash_spend=0, holdout_open=False)
    return observations, monthly, pd.DataFrame(group_rows), yearly, summary


def run(config_path, output, input_run=None, source_receipt=None):
    start = datetime.now(timezone.utc)
    if output.exists():
        raise FileExistsError(f"Output already exists: {output}")
    config_sha = verified(config_path, CONFIG_SHA)
    config = read_json(config_path)
    source = (input_run or ROOT / config["input_run"]).resolve()
    receipt = source_receipt or Path(config["source_receipt"])
    dates, inputs, n_missing = verify_inputs(config, source, receipt)
    progress("verified_m12_inputs", unavailable_source_dates=n_missing)
    code_hashes = {f: sha(ROOT / f) for f in CODE_FILES}
    git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    output.mkdir(exist_ok=False, parents=True)
    try:
        grid = pd.read_csv(source / "OBSERVATIONS.csv", usecols=ANCHOR_COLUMNS + LABEL_COLUMNS,
                           float_precision="round_trip")
        codes, anchors, in_period = validate_grid(grid, dates)
        progress("validated_observation_grid", rows=len(grid))
        past, later = all_statuses(source / "quotes.sqlite", codes, dates, anchors, in_period)
        progress("aggregating_frozen_groups")
        observations, monthly, groups, yearly, summary = analyze(grid, past, later)
        observations[INTEGER_COLUMNS] = observations[INTEGER_COLUMNS].astype("Int64")
        tables = {"OBSERVATIONS.csv": observations, "MONTHLY_IC.csv": monthly, "GROUP_COVERAGE.csv": groups,
                  "YEARLY_COVERAGE.csv": yearly}
        for name, table in tables.items():
            table.to_csv(output / name, index=False, lineterminator="\n")
            progress("wrote_table", file=name, rows=len(table))
        summary["n_unavailable_source_dates"] = n_missing
        write_json(output / "SUMMARY.json", summary)
        hashes = {f: sha(output / f) for f in [*tables, "SUMMARY.json"]}
        provenance = dict(study_id=config["study_id"], git_commit=git_commit, code_hashes=code_hashes,
                          config_sha256=config_sha, inputs=inputs, source_revision="M12_GAP_REPAIR_V1",
                          source_run=source.name, ordinary_compute_workers=1,
                          public_results=["MONTHLY_IC.csv", "GROUP_COVERAGE.csv", "YEARLY_COVERAGE.csv", "SUMMARY.json"],
                          private_results=["OBSERVATIONS.csv"], results_sha256=hashes.copy(),
                          python_version=sys.version.split()[0], pandas_version=pd.__version__, numpy_version=np.__version__,
                          started_at=start.isoformat(), completed_at=datetime.now(timezone.utc).isoformat())
        write_json(output / "PROVENANCE.json", provenance)
        hashes["PROVENANCE.json"] = sha(output / "PROVENANCE.json")
        write_json(output / "LOCAL_ARTIFACT_HASHES.json", hashes)
        print(json.dumps(summary, allow_nan=False, indent=2))
    except Exception as error:
        write_json(output / "FAILED.json", dict(error=type(error).__name__, detail=str(error),
                                                occurred_at=datetime.now(timezone.utc).isoformat()))
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=ROOT / "configs/m13_lowvol.json")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--input-run", type=Path, help="Relocate the unchanged local M12 cache")
    parser.add_argument("--source-receipt", type=Path, help="Relocate the unchanged frozen source receipt")
    args = parser.parse_args()
    run(args.config, args.output, args.input_run, args.source_receipt)


if __name__ == "__main__":
    main()
