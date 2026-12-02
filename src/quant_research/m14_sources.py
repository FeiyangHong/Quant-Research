"""Offline M14 classification, rule and event coverage from archived responses."""
import csv
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
from urllib.parse import urlsplit

from .budget import atomic_json


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_csv(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def original_table(pdf):
    """Use the M4 parser's 2-digit major-group convention, retaining the PDF page."""
    raw = subprocess.check_output(["pdftotext", "-layout", "-enc", "UTF-8", str(pdf), "-"])
    table = {}
    group = None
    for page, content in enumerate(raw.decode("utf-8").split("\f"), 1):
        for line in content.splitlines():
            code = re.search(r"(?<!\d)(\d{6})(?!\d)", line)
            if code is None:
                continue
            preceding = re.findall(r"(?<!\d)(\d{2})(?!\d)", line[:code.start()])
            if preceding:
                group = preceding[-1]
            if group is None or (code[1] in table and table[code[1]][0] != group):
                raise ValueError("Unassigned or conflicting official industry mapping")
            table[code[1]] = (group, page)
    return table


def industry(raw, repo, private, report, seats, receipt):
    q3 = receipt["csrc_2021q3_table"]
    q2 = read_json(repo / "reports/m4_data/coverage_summary.json")["industry_source"]
    q2_path = raw / "data/raw_equity_admission/http" / Path(q2["raw_path"]).name
    if sha(q2_path) != q2["sha256"]:
        raise ValueError("M4 historical industry PDF hash mismatch")
    q2_table = original_table(q2_path)
    q3_table = original_table(Path(q3["raw_path"]))
    if len(q3_table) != 4492 or len(q2_table) != 3878:
        raise ValueError("Official classification table extraction count differs")
    mappings, summaries = [], []
    grouped = defaultdict(list)
    for seat in seats:
        day = seat["anchor_date"]
        code = seat["code"]
        pub = available = until = version = digest = page = group = None
        if "2020-07-15" <= day < "2020-11-06":
            table = q2_table
            version, pub, available, until, digest = "2020Q2", "2020-07-14", "2020-07-15", "2020-11-05", q2["sha256"]
        elif "2021-11-11" <= day < "2022-08-12":
            table = q3_table
            version, pub, available, until, digest = "2021Q3", "2021-11-10", "2021-11-11", "2022-08-11", q3["sha256"]
        else:
            table = None
        if table is not None:
            group, page = table.get(code[3:], (None, None))
            reason = "KNOWN_LATEST_PUBLISHED_CSRC2012_SNAPSHOT" if group else "ABSENT_FROM_AVAILABLE_OFFICIAL_SNAPSHOT"
        elif day >= "2022-08-12":
            reason = "CSRC2012_REPEALED_20220812_NO_VERIFIED_SUCCESSOR_CROSSWALK"
        else:
            reason = "NO_APPLICABLE_ORIGINAL_PROCESSED"
        row = dict(month=seat["month"], arm=seat["arm"], code=code, priority_rank=int(seat["priority_rank"]),
                   anchor_date=day, industry=group, snapshot_quarter=version, publication_date=pub,
                   available_at=(available + "T21:00:00+08:00") if available else None,
                   valid_until=until, source_hash=digest, pdf_page=page, status=reason)
        mappings.append(row)
        grouped[seat["month"], seat["arm"]].append(row)
    write_csv(private / "INDUSTRY.csv", mappings)
    monthly_path = repo / "runs/m14_feasibility_v1/targets/MONTHLY_TARGETS.csv"
    with monthly_path.open(encoding="utf-8-sig",newline="") as stream:
        monthly = list(csv.DictReader(stream))
    for unit in monthly:
        month, arm = unit["month"],unit["arm"]
        group_rows = grouped[month,arm]
        known = Counter(r["industry"] for r in group_rows if r["industry"] is not None)
        n_known = sum(known.values())
        summaries.append(dict(month=month, arm=arm, raw_seats=len(group_rows), mapped_seats=n_known,
                              unknown_seats=len(group_rows)-n_known, mapped_industry_count=len(known),
                              largest_mapped_group=max(known.values(), default=None),
                              seats_above_six_equal_slots=sum(max(0, n-6) for n in known.values()) if group_rows and n_known == len(group_rows) else None,
                              target_status=unit["anchor_status"],status="NO_CONFIRMED_SEATS" if not group_rows else
                              "ALL_SEATS_MAPPED" if n_known == len(group_rows) else "PARTIAL" if n_known else "UNKNOWN"))
    write_csv(report / "INDUSTRY_COVERAGE.csv", summaries)
    return mappings, summaries


def verified_file(raw, path, hash_value, url, category):
    file = raw / path
    if sha(file) != hash_value:
        raise ValueError("Archived historical rule hash mismatch: " + path)
    return dict(category=category, archive_relative=str(Path(path).as_posix()), sha256=hash_value,
                source_url=url, bytes=file.stat().st_size)


def rule_gate(raw, repo, receipt):
    originals = []
    evidence = read_json(repo / "reports/real_data_phase3/policy_evidence.json")["sources"]
    for rule in evidence:
        path = rule.get("local_path", "")
        if path.endswith((".pdf", ".docx")) and any(s in path for s in ("sse_rules_2020_", "szse_rules_2016_",
                "sse_rules_2023_full_", "szse_rules_2023_full_")):
            originals.append(verified_file(raw, path, rule["sha256"], rule["url"], "EXCHANGE_GENERAL_RULE"))
    fee_rule = read_json(repo / "reports/m6_stock_execution/kangmei_st_rules.json")
    for rule in fee_rule["sources"]:
        if rule["id"] in ("sse_2015_joint_fees", "mof_2008_stamp", "sse_2019_trading_mechanism_qa"):
            originals.append(verified_file(raw, rule["path"], rule["sha256"], rule["url"], rule["id"]))
    for source in read_json(raw / "work/equity_execution/official_sources.json"):
        if source["id"] in ("dividend_2015_101", "dividend_fifo_2015_qa", "chinext_20200821", "chinext_st_transition_2020",
                           "stamp_2023_39", "capital_reserve_tax_2018", "main_reform_effective_2023"):
            originals.append(verified_file(raw, source["path"], source["sha256"], source["url"], source["id"]))
    return dict(archive_originals=originals,
                first_two_execution_dates=["2022-02-08", "2022-03-02"],
                dated_fee_schedule=[
                    dict(start="2022-01-01",end="2022-04-28",buy_stamp=0,sell_stamp=0.001,both_transfer=0.00002,
                         status="PRIMARY_EVIDENCE_ACCEPTED_FOR_HUSHEN_A",transfer_evidence="sse_2015_joint_fees"),
                    dict(start="2022-04-29",end="2023-08-27",buy_stamp=0,sell_stamp=0.001,both_transfer=0.00001,
                         status="BROKER_NOTICE_AND_SETTLEMENT_CHRONOLOGY_CORROBORATE_TERMS_OLD_NORMATIVE_GATE_UNVERIFIED"),
                    dict(start="2023-08-28",end="2023-12-29",buy_stamp=0,sell_stamp=0.0005,both_transfer=0.00001,
                         status="STAMP_PRIMARY_TRANSFER_CORROBORATED_OLD_NORMATIVE_GATE_UNVERIFIED")],
                transfer_2022=dict(publisher_notice_date="2022-04-28", effective_date="2022-04-29",
                                   broker_publication_date="2022-04-28", intraday_publication_time=None,
                                   conservative_date_only_available_at="2022-04-29T21:00:00+08:00",
                                   settlement_timeline_sha256=receipt["settlement_timeline"]["sha256"],
                                   broker_notice_sha256=receipt["broker_20220428"]["sha256"],
                                   missing="CSDC normative notice itself or authenticated official full republication; broker notice is signed by broker"),
                stock_commission=dict(rate=0.0003,minimum_cny=5,included=["exchange_handling","regulatory"],
                                      status="RESEARCH_ASSUMPTION", slippage_bps_each_side=10),
                daily_limit_rules=dict(main_ordinary_pct=10,main_ST_pct=5,chinext_ordinary_and_ST_pct=20,tick_cny=0.01,
                                      buy_lot=100, next_session_sellability=True,
                                      first_two_dates="GENERAL_FORMULA_SUPPORTED; PER_SECURITY_EXCEPTION_STATUS_UNVERIFIED",
                                      daily_price_limit_up_down_observed=False,
                                      additional_required="pre-open exchange reference and exception status/explicit upper and lower prices for each order; trade status/isST and recent bars alone do not identify resumption/relisting or exchange-designated exceptions"),
                ordinary_cash_dividend_tax=dict(domestic_individual_market_acquired_shares=True, fifo=True,
                                                holding_month_or_less=0.2, over_month_to_year_inclusive=0.1,over_year=0,
                                                event_fields_required=["taxable amount","registry date","ex date","payable date","share source","FIFO lot intervals"]))


def derive(repo, raw, book):
    private = book.root
    report = repo / "reports/m14_sources"
    report.mkdir(parents=True, exist_ok=True)
    data = book.read()
    if any(not r["terminal"] or sha(Path(r["raw_path"])) != r["sha256"] for r in data["attempts"]):
        raise ValueError("Incomplete or corrupt source archive")
    receipt = {r["label"]: r for r in data["attempts"]}
    targets = repo / "runs/m14_feasibility_v1/targets/RAW_TARGETS.csv"
    with targets.open(encoding="utf-8-sig", newline="") as stream:
        seats = list(csv.DictReader(stream))
    maps, _ = industry(raw, repo, private, report, seats, receipt)
    atomic_json(report / "RULE_GATE.json", rule_gate(raw, repo, receipt))
    windows = [r for r in seats if "2022-01" <= r["month"] <= "2023-12"]
    first_two = [r for r in windows if r["month"] <= "2022-02"]
    codes = {r["code"][3:] for r in windows}
    first_codes = {r["code"][3:] for r in first_two}
    early = read_json(Path(receipt["selected_dividend_exdates_first2"]["raw_path"]))
    dist = read_json(Path(receipt["selected_dividend_exdates_window"]["raw_path"]))["result"]
    cap = read_json(Path(receipt["share_changes_selected_first_two"]["raw_path"]))["result"]
    if (early["code"] != 9201 or early["result"] is not None or dist["pages"] != 1 or cap["pages"] != 1
            or len(dist["data"]) != dist["count"] or len(cap["data"]) != cap["count"]):
        raise ValueError("Unverified provider response/pagination")
    rows = dist["data"]
    if any(r["SECURITY_CODE"] not in codes or not "2022-02-08" <= r["EX_DIVIDEND_DATE"][:10] <= "2023-12-29" for r in rows):
        raise ValueError("Off-scope distribution data")
    if any(r["SECURITY_CODE"] not in first_codes or not "2022-02-08" <= r["END_DATE"][:10] <= "2022-03-02" for r in cap["data"]):
        raise ValueError("Off-scope share changes")
    selected = ["SECURITY_CODE","REPORT_DATE","PLAN_NOTICE_DATE","NOTICE_DATE","EQUITY_RECORD_DATE","EX_DIVIDEND_DATE",
                "ASSIGN_PROGRESS","PRETAX_BONUS_RMB","BONUS_RATIO","IT_RATIO","IMPL_PLAN_PROFILE"]
    write_csv(private / "DISTRIBUTION_ROWS.csv", [{k:r.get(k) for k in selected} for r in rows])
    write_csv(private / "SHARE_CHANGE_FIRST_TWO.csv", cap["data"])
    by_code = defaultdict(list)
    for row in rows:
        by_code[row["SECURITY_CODE"]].append(row)
    case = receipt["first_dividend_cninfo_original"]
    if case["sha256"] != "4424ce779d9737299d4cad553761ff46f22157872670c099c1d6cc700c2d162d":
        raise ValueError("First original changed; documentary review required")
    matched = [r for r in rows if r["SECURITY_CODE"]=="002546" and r["EX_DIVIDEND_DATE"][:10]=="2022-03-31"]
    if (len(matched)!=1 or matched[0]["EQUITY_RECORD_DATE"][:10]!="2022-03-30" or matched[0]["PRETAX_BONUS_RMB"]!=1.2):
        raise ValueError("Original/provider implementation mismatch")
    source_case = dict(instrument_id="sz.002546",issuer_notice_id="2022-015",source=case["url"],sha256=case["sha256"],pages=[1,2],
                       signed_date="2022-03-24", disclosure_date="2022-03-25", date_only_available_at="2022-03-28T21:00:00+08:00",
                       registry_close="2022-03-30",ex_date="2022-03-31",cash_date="2022-03-31",payment_time_of_day=None,
                       gross_cny_per_share="0.12",stock_bonus_shares=0,capital_reserve_shares=0,
                       ordinary_domestic_individual_initial_withholding=0,tax_collection="DEFERRED_ON_DISPOSAL_FIFO",
                       month_or_less_tax_cny_per_share="0.024",over_month_to_year_tax_cny_per_share="0.012",
                       over_year_tax_cny_per_share="0", both_february_arms_selected=True,
                       registered_account_quantity=None,registered_account_gross_receivable=None,
                       note="Issuer specifies settlement through CSDC Shenzhen for ordinary managed accounts; identified self-paying shareholders excluded. Actual account share count and tax lots unknown.")
    atomic_json(report / "FIRST_DISTRIBUTION_CHECK.json",source_case)
    events = []
    for r in first_two:
        matches = by_code[r["code"][3:]]
        next_event = min(matches, key=lambda x:x["EX_DIVIDEND_DATE"], default=None)
        events.append(dict(month=r["month"], arm=r["arm"], code=r["code"], earliest_trade_date=r["earliest_trade_date"],
                           first_two_span_start="2022-02-08",first_two_span_end="2022-03-02",
                           in_vendor_distribution_rows=any(x["EX_DIVIDEND_DATE"][:10] <= "2022-03-02" for x in matches),
                           next_window_vendor_ex_date=next_event["EX_DIVIDEND_DATE"][:10] if next_event else None,
                           next_window_vendor_event_payment_date="2022-03-31" if next_event is not None
                           and r["code"]=="sz.002546" and next_event["EX_DIVIDEND_DATE"][:10]=="2022-03-31" else None,
                           all_class_negative_coverage="UNKNOWN", authoritative_daily_band=None))
    write_csv(private / "EVENT_FIELDS_FIRST_TWO.csv", events)
    details = dict(first_two_distinct_securities=len(first_codes),window_distinct_securities=len(codes),
                   query_window=["2022-02-08","2022-03-02"],first_two_distribution_result_code=early["code"],
                   first_two_reported_distribution_exdates=0,window_query=["2022-02-08","2023-12-29"],
                   window_reported_distributions=len(rows),window_pages=dist["pages"],first_window_exdate=min(r["EX_DIVIDEND_DATE"][:10] for r in rows),
                   window_rows_endpoint_semantics="implemented cash / bonus / reserve distributions selected by ex-date; security union, not proven holdings",
                   first_two_share_changes=cap["count"],share_change_types=dict(Counter(r["CHANGE_REASON"] for r in cap["data"])),
                   first_two_distributions_coverage="EMPTY_FOR_FILTERED_PROVIDER_DATASET; no authoritative no-event certification",
                   first_two_share_change_coverage="8 issuer capital changes; no direct evidence of cash or share entitlement to an ordinary shareholder",
                   verified_payments=1,individual_issuer_implementation_check="FIRST_DISTRIBUTION_CHECK.json",
                   fallback_fields_without_payable_date=True,issuer_notice_lookup_note="SZSE fixed-date locator returned HTTP 500; CNInfo fixed-code/date/title query returned five same-date metadata titles; only the exact requested issuer/code/title PDF was opened.",
                   unverified_categories=["settlement/payment date", "rights issues", "merger/exchange/cancellation entitlements", "relisting/special limits", "terminal recoveries", "absence of all holder events"],
                   rqdata_initialization=receipt["rqdata_init"].get("failure_code"),sdk_market_calls=0,auth_retries=0,
                   net_returns_available=False)
    atomic_json(report / "EVENT_COVERAGE.json", details)
    logs = []
    for r in data["attempts"]:
        out = {k:r[k] for k in ("id","label","route","status","started_at","ingested_at","sha256","byte_count","http_status",
                                "failure_code","decoded_unarchived_bytes_unknown") if k in r}
        url = r.get("url")
        if url:
            out["source"] = url.split("?")[0] if urlsplit(url).hostname == "datacenter-web.eastmoney.com" else url
        logs.append(out)
    used = data["used"]
    atomic_json(report / "SOURCE_RECEIPT.json", dict(new_equivalents=used["http_attempts"],new_saved_bytes=used["new_body_bytes"],
                prior_global_equivalents=3582,prior_global_charged_bytes=1701493545,
                global_known_equivalents=3582+used["http_attempts"],global_known_charged_bytes=1701493545+used["new_body_bytes"],
                new_caps=dict(equivalents=64,bytes=268435456),global_caps=dict(equivalents=4096,bytes=8589934592),
                semantics="HTTP request / SDK method or initialization / documentary locator query equivalents; HTTP body or saved decoded search result bytes. Wire and SDK internal request counts unknown.",
                local_search_capture_failure_id=5,unarchived_search_response_size_unknown=True,transport_bytes=None,
                local_saved_bytes_exact=True,private_budget_sha256=sha(book.path),attempts=logs))
    outputs = ["INDUSTRY.csv","DISTRIBUTION_ROWS.csv","SHARE_CHANGE_FIRST_TWO.csv","EVENT_FIELDS_FIRST_TWO.csv"]
    atomic_json(report / "ARTIFACTS.json",dict(raw_target_sha256=sha(targets),
                public={p.name:sha(p) for p in sorted(report.glob("*")) if p.name in {"INDUSTRY_COVERAGE.csv","SOURCE_RECEIPT.json","EVENT_COVERAGE.json","RULE_GATE.json","FIRST_DISTRIBUTION_CHECK.json"}},
                private={p:sha(private / p) for p in outputs},selected_mapping_rows=len(maps),private_relative_root="data/raw_m14"))
