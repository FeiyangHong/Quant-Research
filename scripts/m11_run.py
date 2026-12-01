"""Audit frozen local M11 responses and run price-signal diagnostics, never accounts."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from quant_research.price_volume import analyze_panel, REQUIRED


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def audit_cohort(path, config):
    if sha(path) != config["cohort_sha256"]:
        raise ValueError("Historical sampling frame hash mismatch")
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    codes = [dict(zip(payload["fields"], row))["code"] for row in payload["rows"]]
    if len(codes) != len(set(codes)):
        raise ValueError("Duplicate cohort identities")
    eligible = [code for code in codes if re.fullmatch(r"(?:sh\.60\d{4}|sz\.(?:00\d{4}|30\d{4}))", code)]
    ordered = sorted(eligible, key=lambda code: hashlib.sha256((config["sample_seed"] + code).encode()).hexdigest())
    if ordered[:20] != config["instruments"]:
        raise ValueError("Frozen cohort differs from hash-seed selection")
    return dict(source_sha256=sha(path), source_date=config["cohort_date"], source_total=len(codes),
                permission_prefix_count=len(eligible), selected=ordered[:20], seed=config["sample_seed"],
                availability=payload["availability_mode"], status="FIXED_RETROSPECTIVE_COHORT_VERIFIED")


def audit_source(source, config, dates):
    receipt = json.loads((source / "SOURCE_RECEIPT.json").read_text(encoding="utf-8"))
    expected_config = hashlib.sha256((source / "CONFIG.json").read_bytes()).hexdigest()
    if receipt["config_sha256"] != expected_config or json.loads((source / "CONFIG.json").read_text(encoding="utf-8")) != config:
        raise ValueError("Source/config binding mismatch")
    inherited = {}
    if receipt.get("prior_receipt"):
        link = receipt["prior_receipt"]
        archived = source / link["archived_copy"]
        if sha(archived) != link["sha256"]:
            raise ValueError("Prior receipt chain hash mismatch")
        prior = json.loads(archived.read_text(encoding="utf-8"))
        if prior["config_sha256"] != expected_config or any(receipt["used"][key] < prior["used"][key] for key in ("source_attempts", "saved_response_bytes")):
            raise ValueError("Prior cumulative budget was reset")
        prior_root = Path(link["path"]).parent
        inherited = {(prior_root / item["raw_path"]).resolve(): item["sha256"] for item in prior["queries"] if item.get("raw_path")}
    expected = {(code, kind) for code in config["instruments"] for kind in ("raw", "adjusted", "factors")}
    expected |= {(code, "prefix") for code in config["instruments"][:2]}
    found, frames, manifests, blockers, gaps = set(), {}, [], [], []
    for entry in receipt["queries"]:
        query = entry["query"]
        key = query["code"], query["kind"]
        if key in found or key not in expected:
            raise ValueError("Unexpected/duplicate query identity")
        found.add(key)
        required_end = "2021-12-31" if key[1] == "prefix" else config["end"]
        if query["start"] != config["start"] or query["end"] != required_end:
            raise ValueError("Query differs from preregistered source interval")
        if key[1] != "factors" and (query.get("adjustflag") != ("3" if key[1] == "raw" else "1") or query.get("frequency") != "d"):
            raise ValueError("Query differs from preregistered price semantics")
        item = dict(query=query, status=entry["status"], sha256=entry.get("sha256"), row_count=entry.get("row_count"))
        manifests.append(item)
        if entry["status"] != "SUCCESS":
            issue = dict(code=key[0], field=key[1], reason=entry["status"])
            (blockers if entry["status"] == "RESPONSE_REJECTED" else gaps).append(issue)
            continue
        path = (source / entry["raw_path"]).resolve()
        if (source.resolve() not in path.parents and inherited.get(path) != entry["sha256"]) or sha(path) != entry["sha256"]:
            raise ValueError("Raw path/hash failed")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload["query"] != query or payload["status"] != "SUCCESS" or payload["config_sha256"] != expected_config:
            raise ValueError("Payload identity failed")
        frame = pd.DataFrame(payload["rows"], columns=payload["fields"])
        field = "dividOperateDate" if key[1] == "factors" else "date"
        if frame.duplicated(["code", field]).any() or not set(frame.code).issubset({key[0]}):
            raise ValueError("Duplicate dates or wrong stock")
        if ((frame[field] < query["start"]) | (frame[field] > query["end"])).any() or query["end"] > "2024-12-31":
            raise ValueError("Source outside frozen range")
        if key[1] != "factors":
            if not set(frame.date).issubset(dates) or not frame.adjustflag.eq(query["adjustflag"]).all():
                raise ValueError("Calendar or adjustment-basis mismatch")
            for name in frame.columns.difference(["code", "date"]):
                frame[name] = pd.to_numeric(frame[name], errors="coerce")
            for name in ("volume", "amount"):
                if (frame[name].dropna() < 0).any():
                    raise ValueError("Negative volume/amount")
            valid = frame[["open", "high", "low", "close"]].notna().all(axis=1) & frame.tradestatus.eq(1)
            p = frame.loc[valid]
            if ((p.high < p[["open", "close", "low"]].max(axis=1) - 1e-8) | (p.low > p[["open", "close", "high"]].min(axis=1) + 1e-8)).any():
                raise ValueError("Inconsistent OHLC")
        frames[key] = frame
    for code, kind in expected - found:
        gaps.append(dict(code=code, field=kind, reason="MISSING_QUERY"))
    prefixes = []
    for code in config["instruments"][:2]:
        check = dict(code=code, status="MISSING_SOURCE", rows=0, maximum_absolute_difference=None)
        if (code, "prefix") in frames and (code, "adjusted") in frames:
            short = frames[code, "prefix"].set_index("date")
            long = frames[code, "adjusted"].query("date <= '2021-12-31'").set_index("date")
            same = set(short.index) == set(long.index) and len(short) > 0
            if same:
                short, long = short.sort_index(), long.sort_index()
                x, y = short[["open", "close"]].to_numpy(), long[["open", "close"]].to_numpy()
                mask = np.isfinite(x) & np.isfinite(y)
                difference = float(np.max(np.abs(x[mask] - y[mask]))) if mask.any() else None
                equal = not np.isinf(x).any() and not np.isinf(y).any() and np.array_equal(np.isnan(x), np.isnan(y)) and difference is not None and difference <= 1e-10
                check.update(rows=len(short), maximum_absolute_difference=difference, status="PASS" if equal else "PRICE_VERSION_MISMATCH")
            else:
                check["status"] = "DATE_SET_MISMATCH"
        prefixes.append(check)
        if check["status"] != "PASS":
            blockers.append(dict(code=code, field="prefix", reason=check["status"]))
    coverage = []
    for code in config["instruments"]:
        raw, adj, factors = (frames.get((code, kind)) for kind in ("raw", "adjusted", "factors"))
        record = dict(code=code, raw_rows=0 if raw is None else len(raw), adjusted_rows=0 if adj is None else len(adj),
                      factor_rows=None if factors is None else len(factors), first_quote=None, last_quote=None,
                      suspended_rows=None, st_rows=None, absent_calendar_rows=None)
        if raw is not None and len(raw):
            record.update(first_quote=raw.date.min(), last_quote=raw.date.max(), suspended_rows=int(raw.tradestatus.eq(0).sum()),
                          st_rows=int(raw.isST.eq(1).sum()), absent_calendar_rows=len(dates) - len(raw))
        if raw is not None and adj is not None:
            a, b = raw.set_index("date"), adj.set_index("date")
            if set(a.index) != set(b.index):
                blockers.append(dict(code=code, field="raw_adjusted_dates", reason="MISMATCH"))
            else:
                cols = ["tradestatus", "isST", "amount", "volume"]
                if not a[cols].sort_index().equals(b[cols].sort_index()):
                    blockers.append(dict(code=code, field="raw_adjusted_state_volume", reason="MISMATCH"))
        coverage.append(record)
    audit = dict(status="BLOCKED_SOURCE_AUDIT" if blockers else ("PARTIAL_SOURCE" if gaps else "PASS_PRICE_DIAGNOSTICS_ONLY"), blockers=blockers, data_gaps=gaps,
                 prefix_checks=prefixes, coverage=coverage, source_manifest=manifests, source_receipt_sha256=sha(source / "SOURCE_RECEIPT.json"),
                 source_used=receipt["used"], source_status=receipt["status"], sdk_source_sha256=receipt.get("sdk_source_sha256"),
                 availability="CURRENT_VENDOR_RETRIEVAL_NOT_ORIGINAL_PIT", original_market_release_clock_verified=False,
                 accounting_total_return_verified=False, raw_redistribution=False,
                 limitations=["Forward outcomes unavailable after exit remain censored, never zero.",
                              "Adjusted factor records diagnose price convention; rights, taxes and liquidation are not audited accounts.",
                              "Historical vendor revisions and retroactive ST corrections are not independently exhausted."])
    return audit, frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--cohort", required=True, help="Original historical snapshot with frozen SHA256")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    config_path, source, output = Path(args.config), Path(args.source).resolve(), Path(args.output)
    config = json.loads(config_path.read_text(encoding="utf-8"))
    cohort = audit_cohort(Path(args.cohort), config)
    calendar_path = ROOT / "tests/fixtures/m5_verified_calendar_2015_2024.json"
    calendar = json.loads(calendar_path.read_text(encoding="utf-8"))
    dates = [day for day in calendar["trading_dates"] if config["start"] <= day <= config["end"]]
    audit, frames = audit_source(source, config, dates)
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "DATA_AUDIT.json", audit)
    write_json(output / "COHORT_SELECTION.json", cohort)
    pd.DataFrame(audit["coverage"]).to_csv(output / "COVERAGE.csv", index=False)
    code_files = ["scripts/m11_collect.py", "scripts/m11_run.py", "src/quant_research/price_volume.py"]
    provenance = dict(study_id=config["study_id"], purpose=config["purpose"], data_origin="REAL", synthetic=False,
                      created_at=datetime.now(timezone.utc).isoformat(), base_commit=config["base_commit"],
                      code_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                      code_hashes={name: sha(ROOT / name) for name in code_files}, config_sha256=sha(config_path),
                      plan_sha256=sha(ROOT / "docs/M11_PLAN.md"), calendar_sha256=sha(calendar_path),
                      data_version_sha256=hashlib.sha256(json.dumps(audit["source_manifest"], sort_keys=True).encode()).hexdigest(),
                      source_receipt_sha256=audit["source_receipt_sha256"], real_accounts=0, holdout_open=False,
                      local_source=str(source), reproduction_command="python scripts/m11_run.py --config configs/m11_price_volume.json --source <local-archive> --cohort <frozen-history-snapshot> --output <new-output>")
    write_json(output / "PROVENANCE.json", provenance)
    if audit["blockers"]:
        print(json.dumps({"status": audit["status"], "blockers": audit["blockers"]}))
        return 2
    raw = pd.concat([pd.DataFrame(columns=REQUIRED)] + [frames[code, "raw"] for code in config["instruments"] if (code, "raw") in frames], ignore_index=True)
    adjusted = pd.concat([pd.DataFrame(columns=REQUIRED)] + [frames[code, "adjusted"] for code in config["instruments"] if (code, "adjusted") in frames], ignore_index=True)
    analysis_config = dict(config, source_query_failures={code: [gap["field"] for gap in audit["data_gaps"] if gap["code"] == code] for code in config["instruments"]})
    observations, monthly, summary = analyze_panel(raw, adjusted, dates, analysis_config)
    summary.update(source_status=audit["status"], study_status="PARTIAL_SOURCE_CONDITIONAL_OBSERVED_SAMPLE" if audit["data_gaps"] else "PRICE_PROXY_RESEARCH_COMPLETE", whole_cohort_confirmation=False)
    for column in ("eligibility_reasons", "known_exclusion_reasons", "unknown_reasons"):
        observations[column] = observations[column].map(lambda value: json.dumps(value, ensure_ascii=False))
    observations.to_csv(output / "OBSERVATIONS.csv", index=False, float_format="%.17g")
    monthly.to_csv(output / "MONTHLY_IC.csv", index=False, float_format="%.17g")
    write_json(output / "SUMMARY.json", summary)
    write_json(output / "ARTIFACT_HASHES.json", {path.name: sha(path) for path in sorted(output.iterdir()) if path.is_file()})
    print(json.dumps({"status": summary["study_status"], "observations": len(observations), "months": len(monthly),
                      "periods": {name: {"conclusion": value["conclusion"], "bootstrap": value["bootstrap"]} for name, value in summary["periods"].items()}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
