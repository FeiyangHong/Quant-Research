import pandas as pd

from quant_research.m14_account import opening_intents, admission_blockers, risk_targets
from quant_research.execution import run_backtest


def inputs(n=8):
    seats = [dict(code="sh.%06d" % (600000+i), priority_rank=i+1, arm="LOW", order_id=str(i)) for i in range(n)]
    quotes = {s["code"]: dict(close=10., adv20=100_000_000.) for s in seats}
    industry = {s["code"]: dict(industry="C39", available_at="2021-11-11T21:00:00+08:00", valid_until="2022-08-11") for s in seats}
    return seats, quotes, industry


def test_industry_reduces_inside_fixed_seats_and_expiry_unknown():
    seats, _, industry = inputs()
    r = risk_targets(seats, industry, "2022-01-28")
    assert [x["risk_target_weight"] for x in r] == [1/30]*6 + [0.,0.]
    assert all(x["risk_target_weight"] is None for x in risk_targets(seats,industry,"2022-08-31"))
    industry[seats[0]["code"]]["available_at"]="2022-01-28T23:00:00+08:00"
    assert risk_targets(seats,industry,"2022-01-28")[0]["risk_target_weight"] is None


def test_prerelease_reservation_never_reads_future_bars_or_labels():
    seats, quotes, industry = inputs(3)
    args = dict(anchor="2022-01-28", release="2022-02-07", execution="2022-02-08")
    a = opening_intents(seats,quotes,industry,**args)
    quotes2 = {k: dict(v, future_volume=1, future_open=1000, future_return=-1) for k,v in quotes.items()}
    assert a == opening_intents(seats,quotes2,industry,**args)
    assert [r["desired_quantity"] for r in a] == [300]*3
    assert a[0]["pretrade_reserved_cny"] == 3008.06
    assert a[-1]["unreserved_cash_after_intent"] == 100000-3*3008.06
    assert all(r["actual_fee_paid"] == 0 for r in a)
    gates=admission_blockers(a,limits_observed=False,exception_coverage=False,holder_event_coverage=False)
    assert len(gates)==9 and {r["date"] for r in gates}=={"2022-02-08"}


def test_empty_cash_prefix_uses_main_engine_without_engineering_flag():
    dataset=dict(calendar=["2022-01-28","2022-02-07"],
      instruments=pd.DataFrame(columns=["instrument_id","available_at"]),
      bars=pd.DataFrame(columns=["date","instrument_id","available_at"]),
      actions=pd.DataFrame(),tax_rules=pd.DataFrame(),
      manifest=dict(synthetic=False,data_origin="REAL",purpose="M14_KNOWN_INITIAL_CASH_PREFIX"))
    result=run_backtest(dataset,[],100000,start_date="2022-01-28")
    assert result["fills"].empty and result["nav"].nav.tolist()==[100000,100000]
    assert result["nav"].cash.tolist()==[100000,100000]
