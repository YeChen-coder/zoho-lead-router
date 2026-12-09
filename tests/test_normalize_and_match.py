from lead_router.matching import decide
from lead_router.models import Decision
from lead_router.normalize import clean_name, clean_website, domain_of, normalize_phone

from fakes import company


def test_domain_normalisation():
    assert domain_of("https://www.TimHortons.ca/en/menu?x=1") == "timhortons.ca"
    assert domain_of("shop.example.co.uk") == "example.co.uk"
    assert domain_of("conestogac.on.ca") == "conestogac.on.ca"
    assert domain_of("https://www.facebook.com/somebakery") is None  # shared platform
    assert domain_of("not a url") is None
    assert clean_website("WWW.timhortons.ca/en") == "https://timhortons.ca"


def test_name_cleaning():
    assert clean_name("Tim Hortons Inc.") == "tim hortons"
    assert clean_name("TIM HORTONS") == "tim hortons"
    assert clean_name("The Sign Shop Ltd.") == "sign shop"
    assert clean_name("Smith & Sons Limited") == clean_name("Smith and Sons")
    assert clean_name("Benton (Sample)") == "benton"


def test_phone():
    assert normalize_phone("12345") is None
    assert normalize_phone(None) is None
    assert normalize_phone("416-979-2300") == "+14169792300"
    assert normalize_phone("+1 416 979 2300") == "+14169792300"


def rec(id, name, website=None, phone=None):
    return {"id": id, "Account_Name": name, "Website": website, "Phone": phone}


def test_same_domain_is_match():
    r = company("timhortons.ca", "Tim Hortons", website="https://timhortons.ca")
    m = decide(r, [rec("1", "TDL Group", "http://www.timhortons.ca/")])
    assert m.decision == Decision.MATCH and m.record_id == "1"


def test_legal_suffix_only_is_match():
    r = company("Tim Hortons Inc.", "Tim Hortons Inc.", website="https://timhortons.ca")
    m = decide(r, [rec("1", "Tim Hortons")])  # existing record has no website
    assert m.decision == Decision.MATCH
    assert "legal suffix" in m.reason


def test_same_name_different_domain_goes_to_review():
    r = company("Cambridge Sign Co", "Cambridge Sign Co", website="https://cambridgesign.ca")
    m = decide(r, [rec("1", "Cambridge Sign Company Ltd", "https://cambridgesigns.com")])
    assert m.decision == Decision.REVIEW


def test_similar_name_goes_to_review():
    r = company("Cambridge Memorial Hospital Foundation", "Cambridge Memorial Hospital Foundation",
                website="https://cmhf.ca")
    m = decide(r, [rec("1", "Cambridge Memorial Hospital", "https://cmh.org")])
    assert m.decision == Decision.REVIEW


def test_two_matches_goes_to_review():
    r = company("Acme", "Acme Inc.", website="https://acme.ca")
    m = decide(r, [rec("1", "Acme", "https://acme.ca"), rec("2", "Acme Ltd", "https://acme.ca/contact")])
    assert m.decision == Decision.REVIEW
    assert "2 existing records" in m.reason


def test_unrelated_is_no_match():
    r = company("Shopify", "Shopify Inc.", website="https://shopify.ca")
    m = decide(r, [rec("1", "Tim Hortons", "https://timhortons.ca")])
    assert m.decision == Decision.NO_MATCH
