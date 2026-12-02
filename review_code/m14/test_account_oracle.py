"""Declared hypothetical lots; exercises only the existing tax component."""
from decimal import Decimal as D

from quant_research.equity_accounting import CashDividendTaxLedger


def test_conditional_dividend_tax_and_cash_reserve_are_separate():
    ledger = CashDividendTaxLedger("DOMESTIC_INDIVIDUAL_ORDINARY_A_SHARE")
    source = "https://static.cninfo.com.cn/finalpage/2022-03-25/1212668462.PDF"
    old = ledger.buy("EXAMPLE", 100, "2022-02-08")
    new = ledger.buy("EXAMPLE", 200, "2022-03-15")
    ledger.record_dividend("SAMPLE_RIGHT", "EXAMPLE", "2022-03-30", "0.12",
                           tax_category="ORDINARY_CASH_DIVIDEND", terms_verified=True, source_url=source)
    assert sum(c["entitled_quantity"]*c["gross_per_share"] for c in ledger.entitlements) == D("36")
    assert ledger.reserve("2022-03-30") == D("6.00") and ledger.tax_paid == 0
    ledger.buy("EXAMPLE", 100, "2022-03-31")
    sold = ledger.sell("EXAMPLE", 200, "2022-04-01")
    assert sold["lot_allocations"] == [(old,100), (new,100)]
    assert ledger.tax_payable == D("3.60") and ledger.tax_paid == 0
    assert sum(c["remaining"] for c in ledger.entitlements) == 100
    assert sum(lot["remaining"] for lot in ledger.lots) == 200
    assert ledger.reserve("2022-04-01") == D("6.00")
    ledger.settle_tax("EXAMPLE_DEBIT", "2022-04-06", "3.60", terms_verified=True,
                      source_url=source, mode="RULE_BASED_SIMULATION")
    assert ledger.tax_payable == 0 and ledger.tax_paid == D("3.60")
    assert ledger.reserve("2022-04-06") == D("2.40")
