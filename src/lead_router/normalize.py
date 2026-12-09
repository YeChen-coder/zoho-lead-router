"""Normalisers used before any comparison: website domain, company name, phone."""
from __future__ import annotations

import re
from typing import Optional
from urllib.parse import urlparse

import phonenumbers
import tldextract
from cleanco import basename

# Offline: use the public-suffix snapshot bundled with tldextract, no network call.
_extract = tldextract.TLDExtract(suffix_list_urls=())

# Domains that many unrelated companies share. A match on these means nothing.
SHARED_DOMAINS = {
    "facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com",
    "youtube.com", "tiktok.com", "google.com", "goo.gl", "linktr.ee",
    "yelp.com", "yelp.ca", "yellowpages.ca", "wix.com", "wixsite.com",
    "squarespace.com", "wordpress.com", "blogspot.com", "shopify.com",
    "myshopify.com", "godaddysites.com", "weebly.com", "canada411.ca",
}


def domain_of(url_or_domain: Optional[str]) -> Optional[str]:
    """'https://www.TimHortons.ca/en/menu' -> 'timhortons.ca'.

    Returns the registrable domain (handles .co.uk, .on.ca style suffixes),
    or None when there is no usable domain or it is a shared platform.
    """
    if not url_or_domain:
        return None
    s = url_or_domain.strip().lower()
    if not s:
        return None
    if "://" not in s:
        s = "http://" + s
    host = urlparse(s).hostname or ""
    ext = _extract(host)
    if not ext.domain or not ext.suffix:
        return None
    reg = f"{ext.domain}.{ext.suffix}"
    if reg in SHARED_DOMAINS:
        return None
    return reg


def clean_website(url: Optional[str]) -> Optional[str]:
    """Canonical form we store in the CRM: https://<host> without path or www."""
    if not url:
        return None
    s = url.strip()
    if "://" not in s:
        s = "https://" + s
    host = (urlparse(s).hostname or "").lower()
    if not host or domain_of(host) is None:
        return None
    if host.startswith("www."):
        host = host[4:]
    return f"https://{host}"


_PUNCT = re.compile(r"[^\w\s&]")
_SPACES = re.compile(r"\s+")


def clean_name(name: Optional[str]) -> str:
    """'Tim Hortons Inc.' -> 'tim hortons'. Strips legal suffixes (cleanco),
    punctuation, a leading 'the', and normalises '&'/'and' and spacing."""
    if not name:
        return ""
    s = name.strip()
    # remove trailing bracketed notes, e.g. 'Benton (Sample)'
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    # cleanco strips one legal suffix per call ("Foo Holdings Inc." -> "Foo Holdings")
    for _ in range(2):
        b = basename(s)
        if b == s:
            break
        s = b
    s = s.lower().replace("&", " and ")
    s = _PUNCT.sub(" ", s)
    s = _SPACES.sub(" ", s).strip()
    if s.startswith("the "):
        s = s[4:]
    return s


def normalize_phone(raw: Optional[str], default_region: str = "CA") -> Optional[str]:
    """Return E.164 (+14165551234) or None if it is not a valid number."""
    if not raw:
        return None
    try:
        num = phonenumbers.parse(raw, default_region)
    except phonenumbers.NumberParseException:
        return None
    if not phonenumbers.is_valid_number(num):
        return None
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.E164)


def display_phone(e164: Optional[str]) -> Optional[str]:
    """+14165551234 -> '+1 416-555-1234' for storing in the CRM."""
    if not e164:
        return None
    try:
        num = phonenumbers.parse(e164, None)
    except phonenumbers.NumberParseException:
        return e164
    return phonenumbers.format_number(num, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def looks_like_domain(text: str) -> bool:
    t = text.strip().lower()
    return " " not in t and ("." in t) and domain_of(t) is not None
