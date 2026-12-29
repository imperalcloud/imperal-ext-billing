# tests/test_account_data.py
import account_data as ad
from conftest import make_ctx

def test_price_cents_for_tokens_dollar_per_1000():
    assert ad.price_cents_for_tokens(1000) == 100
    assert ad.price_cents_for_tokens(5000) == 500

def test_is_unavailable_balance_sentinel():
    from imperal_sdk.types.models import BalanceInfo
    assert ad.balance_unavailable(BalanceInfo(balance=0, plan="unknown", cap=0)) is True
    assert ad.balance_unavailable(BalanceInfo(balance=50000, plan="pro", cap=250000)) is False

def test_read_billing_profile_from_attributes():
    ctx = make_ctx(attributes={"billing": {"company": "Imperal Inc", "vat": "EE123"}})
    prof = ad.read_billing_profile(ctx)
    assert prof["company"] == "Imperal Inc"
    assert prof["vat"] == "EE123"

def test_read_billing_profile_empty():
    assert ad.read_billing_profile(make_ctx(attributes={})) == {"company": "", "vat": "", "country": "", "name": ""}


def test_parse_credit_amount_supports_usd_and_credits():
    assert ad.parse_credit_amount("$100", 1000) == (100_000, None)
    assert ad.parse_credit_amount("$250", 1000) == (250_000, None)
    assert ad.parse_credit_amount("$12.50", 1000) == (12_500, None)
    assert ad.parse_credit_amount("150 usd", 1000) == (150_000, None)
    assert ad.parse_credit_amount("150k", 1000) == (150_000, None)
    assert ad.parse_credit_amount("1.5M", 1000) == (1_500_000, None)
    assert ad.parse_credit_amount("250,000 credits", 1000) == (250_000, None)
    assert ad.parse_credit_amount("", 1000) == (None, None)
    val, err = ad.parse_credit_amount("abc", 1000)
    assert val is None and err is not None
    val2, err2 = ad.parse_credit_amount("$0", 1000)
    assert val2 is None and err2 is not None

