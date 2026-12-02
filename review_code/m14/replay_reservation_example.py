"""Synthetic example isolating order intentions from legacy matching-time RESERVE.

Run in the editable project environment. This fixture exercises the existing
engineering replay only. All figures are illustrative.
"""
from quant_research.engineering_replay import synthetic_fixture
from quant_research.execution import run_backtest


def replay(day_volume):
    dataset, decisions = synthetic_fixture()
    dataset["tax_settlements"] = []
    order_date = decisions[0]["execution_date"]
    on_order_date = dataset["bars"]["date"] == order_date
    assert on_order_date.sum() == 1
    dataset["bars"].loc[on_order_date, "volume"] = day_volume
    result = run_backtest(dataset, decisions[:1], 100000, engineering_replay=True)
    intentions = result["orders"].iloc[0]["quantity"]
    reserve_events = result["order_events"].query("event == 'RESERVE'")
    reserve = reserve_events.iloc[0]["cash_reserved"]
    return int(intentions), float(reserve), int(result["fills"].iloc[0]["quantity"])


if __name__ == "__main__":
    for volume in (10_000_000, 10_000):
        print(volume, replay(volume))
