"""Bounded M14 documentary/field probes. Bodies and security-level rows stay local."""
import argparse
import contextlib
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from quant_research.budget import BudgetLedger
from m10_rqdata_access import read_license, safe_failure

FEES = {
    "settlement_timeline": "https://m.chinaclear.cn/zdjs/dsj/about_dsj.shtml",
    "broker_20220428": "https://download.gjzq.com.cn/gonggao/nr/CSDC_About_Transfer_Fee_Decrease_Tips.html",
}
DIRECTORY = "https://www.csrc.gov.cn/csrc/c100103/common_list.shtml"
CLASSIFICATION_TIMELINE = {
    "https://static.cninfo.com.cn/finalpage/2023-03-31/1216301830.PDF",
    "https://reportdocs.static.szse.cn/UpFiles/rasinfodisc1/202205/RAS_202205_000180B83AC33C3FEE1ECBFE1D73AE3F.pdf",
}
SOURCE_CAP = 64
BYTE_CAP = 256 * 1024 * 1024


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def digest(data):
    return hashlib.sha256(data).hexdigest()


def ledger(raw):
    if not (ROOT / "configs/m14_lowvol_feasibility.json").exists() and not list((ROOT / "configs").glob("m14*.json")):
        raise RuntimeError("M14 registration required")
    previous = raw / "data/raw_m12/gap_repair_resume_v1/SOURCE_RECEIPT.json"
    data = previous.read_bytes()
    if digest(data) != "70237974d86617c12cd679b139662af5a2f743dda24c8adceffa813adb386f13":
        raise ValueError("Prior source receipt hash mismatch")
    prior = json.loads(data)["known_global_used"]
    if prior["source_attempts"] + SOURCE_CAP > 4096 or prior["saved_response_bytes"] + BYTE_CAP > 8 * 1024 ** 3:
        raise ValueError("Insufficient global source budget")
    return BudgetLedger(raw / "data/raw_m14", dict(http_attempts=SOURCE_CAP, new_body_bytes=BYTE_CAP))


def unique_label(book, label):
    if any(r["label"] == label for r in book.read()["attempts"]):
        raise ValueError("Duplicate label refused")


def fetch(book, label, url, purpose, post=None):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.username or parsed.password:
        raise ValueError("Invalid source URL")
    valid = url in FEES.values() or url in CLASSIFICATION_TIMELINE or (
        parsed.hostname == "www.csrc.gov.cn" and
        (parsed.path.startswith("/csrc/c100103/") or parsed.path.startswith("/csrc/c101954/c5358441/"))
    )
    valid |= (parsed.hostname == "www.capco.org.cn" and parsed.path.startswith(("/xhgg/hyfl/hyfljg/", "/pub/zgssgsxh/xhgg/hyfl/hyfljg/")))
    valid |= (parsed.hostname == "datacenter-web.eastmoney.com" and parsed.path == "/api/data/v1/get"
              and purpose in {"TARGETED_IMPLEMENTATION_DISCOVERY", "TARGETED_SHARE_CHANGE_DISCOVERY"})
    valid |= ((url == "https://www.szse.cn/api/disc/announcement/annList" or
               url == "https://www.cninfo.com.cn/new/hisAnnouncement/query" or
               (parsed.hostname == "static.cninfo.com.cn" and parsed.path.startswith("/finalpage/2022-03-25/")) or
               (parsed.hostname == "disc.static.szse.cn" and parsed.path.startswith("/download/disc/disk03/finalpage/2022-03-25/")))
              and purpose == "FIXED_FIRST_POSITIVE_DISTRIBUTION_ORIGINAL")
    if not valid:
        raise ValueError("Source outside registered routes")
    unique_label(book, label)
    idx = book.begin("http_attempts", label, route="HTTP", purpose=purpose, url=url, request_body=post)
    start = time.perf_counter()
    remaining = book.remaining()
    body = bytearray()
    detail = {}
    status = "FAILED"
    try:
        headers = {"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"}
        if post is not None:
            headers.update({"Content-Type": "application/json","Referer":"https://www.szse.cn/"})
            if parsed.hostname == "www.cninfo.com.cn":
                headers.update({"Content-Type":"application/x-www-form-urlencoded","Referer":"https://www.cninfo.com.cn/"})
        req = Request(url, headers=headers, data=post.encode() if post is not None else None)
        try:
            response = build_opener(NoRedirect()).open(req, timeout=20)
        except HTTPError as exc:
            response = exc
        with response:
            detail.update(http_status=response.code, content_type=response.headers.get("Content-Type"),
                          location=response.headers.get("Location"))
            while len(body) < remaining:
                chunk = response.read(min(65536, remaining - len(body)))
                if not chunk:
                    break
                body.extend(chunk)
            status = "FETCHED" if response.code == 200 else "FAILED"
            if len(body) == remaining:
                status = "TRUNCATED_BUDGET"
    except Exception as exc:
        detail["error"] = type(exc).__name__ + ": " + str(exc)
    record = book.finish(idx, body, start, status=status, **detail)
    print(label, status, record["byte_count"], detail.get("http_status"), detail.get("error", ""))
    return record


def selected_codes(csv_path):
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    codes = sorted({r["code"] for r in rows})
    if not codes or not all(re.fullmatch(r"(?:sh|sz)\.\d{6}", c) for c in codes):
        raise ValueError("Invalid fixed selected security list")
    return codes


def probe_rqdata(raw, book, ids, start_date, end_date):
    """One initialization only. No destination or exception containing credentials is persisted."""
    unique_label(book, "rqdata_init")
    key = read_license(raw / "rqsdk.env")
    sdk = ROOT / "work/m10_activation/sdk"
    sys.path.insert(0, str(sdk))
    for name in ("RQDATAC_PROXY", "RQDATAC_CONF", "RQDATAC2_CONF"):
        os.environ.pop(name, None)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        import rqdatac
        idx = book.begin("http_attempts", "rqdata_init", route="SDK_EQUIVALENT", purpose="BOUNDED_LIMIT_ACTION_CAPABILITY")
        start = time.perf_counter()
        try:
            rqdatac.init("license", key, connect_timeout=8, timeout=15, auto_load_plugins=False, enable_bjse=False)
        except Exception as exc:
            rec = book.finish(idx, b"", start, status="FAILED", failure_code=safe_failure(exc), sdk_internal_requests=None, wire_bytes=None)
            return rec["failure_code"]
        book.finish(idx, b"", start, status="RETURNED", sdk_internal_requests=None, wire_bytes=None)
        securities = [c[3:] + (".XSHG" if c.startswith("sh.") else ".XSHE") for c in ids]
        for label, fn in [
            ("rqdata_daily_limits", lambda: rqdatac.get_price(securities, start_date, end_date, fields=["limit_up", "limit_down"], adjust_type="none", expect_df=True)),
            ("rqdata_dividend", lambda: rqdatac.get_dividend(securities, start_date, end_date)),
            ("rqdata_split", lambda: rqdatac.get_split(securities, start_date, end_date)),
        ]:
            unique_label(book, label)
            idx = book.begin("http_attempts", label, route="SDK_EQUIVALENT", codes=ids, start_date=start_date, end_date=end_date)
            start = time.perf_counter()
            try:
                df = fn()
                body = b"null" if df is None else df.to_json(orient="table", date_format="iso", force_ascii=False).encode()
            except Exception as exc:
                failure = safe_failure(exc)
                book.finish(idx, b"", start, status="FAILED", failure_code=failure, sdk_internal_requests=None, wire_bytes=None)
                if failure in {"EDUCATION_NETWORK_REQUIRED", "LICENSE_EXPIRED", "PERMISSION_DENIED", "AUTHENTICATION_OR_SDK_ERROR"}:
                    return failure
                continue
            remaining = book.remaining()
            book.finish(idx, body[:remaining], start, status="RETURNED" if len(body) < remaining else "TRUNCATED_BUDGET",
                        sdk_internal_requests=None, wire_bytes=None)
    return "SDK_CALLS_COMPLETED_REVIEW_ROWS"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["fee", "directory", "industry", "rqdata", "distribution", "share_change", "first_original", "issuer_original", "derive"])
    parser.add_argument("--raw-root", type=Path, required=True)
    parser.add_argument("--label")
    parser.add_argument("--url")
    parser.add_argument("--seats", type=Path)
    parser.add_argument("--start")
    parser.add_argument("--end")
    args = parser.parse_args()
    book = ledger(args.raw_root)
    if args.mode == "derive":
        from quant_research.m14_sources import derive
        derive(ROOT, args.raw_root, book)
    elif args.mode == "first_original":
        body = json.dumps(dict(seDate=["2022-03-25","2022-03-25"],stock=["002546"],pageNum=1,pageSize=50),separators=(",",":"))
        purpose = "FIXED_FIRST_POSITIVE_DISTRIBUTION_ORIGINAL"
        receipt = fetch(book,"first_dividend_original_locator","https://www.szse.cn/api/disc/announcement/annList",purpose,body)
        if receipt["status"] != "FETCHED":
            return
        rows = json.loads(Path(receipt["raw_path"]).read_bytes()).get("data") or []
        matches = [r for r in rows if "002546" in r["secCode"] and r["publishTime"][:10] == "2022-03-25"
                   and "权益分派实施公告" in r["title"]]
        if len(matches) == 1:
            fetch(book,"first_dividend_original","https://disc.static.szse.cn/download"+matches[0]["attachPath"],purpose)
    elif args.mode == "issuer_original":
        # Same predetermined issuer implementation notice; the exchange's locator returned HTTP 500.
        purpose = "FIXED_FIRST_POSITIVE_DISTRIBUTION_ORIGINAL"
        body = urlencode(dict(pageNum=1,pageSize=30,column="szse",tabName="fulltext",stock="002546,",
                              seDate="2022-03-25~2022-03-25",searchkey="权益分派实施公告",isHLtitle="true"))
        receipt = fetch(book,"first_dividend_cninfo_locator","https://www.cninfo.com.cn/new/hisAnnouncement/query",purpose,body)
        if receipt["status"] != "FETCHED":
            return
        rows = json.loads(Path(receipt["raw_path"]).read_bytes()).get("announcements") or []
        matches = [r for r in rows if r.get("secCode") == "002546" and "权益分派实施公告" in re.sub("<[^>]*>", "", r["announcementTitle"])]
        if len(matches) == 1:
            fetch(book,"first_dividend_cninfo_original","https://static.cninfo.com.cn/"+matches[0]["adjunctUrl"],purpose)
    elif args.mode == "fee":
        for label, url in FEES.items():
            fetch(book, label, url, "2022_TRANSFER_FEE")
    elif args.mode == "directory":
        fetch(book, "csrc_industry_directory", DIRECTORY, "CSRC2012_INDUSTRY_ORIGINAL_DISCOVERY")
    elif args.mode == "industry":
        if urlsplit(args.url).hostname not in {"www.csrc.gov.cn", "www.capco.org.cn"} and args.url not in CLASSIFICATION_TIMELINE:
            raise ValueError("Expected CSRC or classification committee industry source")
        fetch(book, args.label, args.url, "CSRC2012_HISTORICAL_INDUSTRY")
    else:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.start or "") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.end or "") or not "2022-01-01" <= args.start <= args.end <= "2023-12-31":
            raise ValueError("Bounded account-window dates required")
        ids = selected_codes(args.seats)
        if args.mode == "rqdata":
            print(probe_rqdata(args.raw_root, book, ids, args.start, args.end))
        elif args.mode == "distribution":
            code_list = ",".join('"' + c[3:] + '"' for c in ids)
            params = dict(reportName="RPT_SHAREBONUS_DET", columns="ALL", sortColumns="EX_DIVIDEND_DATE,SECURITY_CODE",
                          sortTypes="1,1", pageSize=500, pageNumber=1,
                          filter=f"(SECURITY_CODE in ({code_list}))(EX_DIVIDEND_DATE>='{args.start}')(EX_DIVIDEND_DATE<='{args.end}')")
            fetch(book, args.label, "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urlencode(params),
                  "TARGETED_IMPLEMENTATION_DISCOVERY")
        else:
            code_list = ",".join('"' + c[3:] + '"' for c in ids)
            params = dict(reportName="RPT_F10_EH_EQUITY", columns="SECURITY_CODE,END_DATE,NOTICE_DATE,LISTING_DATE,CHANGE_REASON,CHANGE_REASON_EXPLAIN,TOTAL_SHARES_CHANGE,INFO_CODE",
                          sortColumns="END_DATE,SECURITY_CODE", sortTypes="1,1", pageSize=500, pageNumber=1,
                          filter=f"(SECURITY_CODE in ({code_list}))(END_DATE>='{args.start}')(END_DATE<='{args.end}')")
            fetch(book, args.label, "https://datacenter-web.eastmoney.com/api/data/v1/get?" + urlencode(params),
                  "TARGETED_SHARE_CHANGE_DISCOVERY")


if __name__ == "__main__":
    main()
