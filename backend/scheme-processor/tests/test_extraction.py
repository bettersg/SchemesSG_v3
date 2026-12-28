"""Unit tests for app/services/extraction.py."""

import time

import pytest
from app.services.extraction import extract_contacts, select_best_logo


def test_extract_contacts_keeps_the_written_form_and_leaves_phones_unchanged():
    found = extract_contacts("Call 1800 123 4567 or 6765-4321, again 6765-4321")
    assert found.phones == ["67654321", "18001234567"]
    assert found.phones_as_written == ["6765-4321", "1800 123 4567"]


def test_extract_contacts_tidies_a_number_split_over_a_line():
    assert extract_contacts("Call 6765\n4321").phones_as_written == ["6765 4321"]


@pytest.mark.parametrize(
    "page",
    [
        '<img data-w-id="92150578-1b67-9acd-377c-d6a52d49265e">',  # Mellow & Tale, #564
        '<img src="a_daba55f9-8043-4794-8a29-3e66.png">',
        '<script src="/_next/static/chunks/webpack-6308c6ad86730642.js">',
        '<iframe id="_hjSafeContext_86540151">',
        "gtag('config', 'UA-83857316-2')",
        '<path d="M16.73633896,0L143.83493006,0">',
        '<path d="M.91234567,.81234567">',
        '<path d = "M.91234567,.81234567">',
        '<img src="//cdn.example.sg/uploads/81234567/banner">',
        '<polygon points="93.69658871,0 101.91033486,3">',
        '<img src="/images/86540151.png">',
        '<a href="/files/61234567.PDF">',
        "![](https://example.sg/uploads/6/9/5/3/69536485/logo.png)",
        '<a href="https://example.sg/file?v=86633146">',
        "/v/t51.82787-15/625886843_18006082877838016_n.jpg",
    ],
)
def test_extract_contacts_ignores_digits_inside_ids(page):
    assert extract_contacts(page).phones == []


@pytest.mark.parametrize(
    ("page", "phone"),
    [
        ('<a href="tel:61234567">Call</a>', "61234567"),
        ('<a href="tel:+6561234567">Call</a>', "+6561234567"),
        ("<p>Tel:6123-4567</p>", "61234567"),
        ("(6123 4567).", "61234567"),
        ("Call 6123 4567.Email us", "61234567"),
        ("Tel.6123 4567", "61234567"),
        ('<a href="https://api.whatsapp.com/send/?phone=91234567&text">', "91234567"),
        ('<a href="https://api.whatsapp.com/send?phone=91234567&campaign=81234567">', "91234567"),
        ('<a href="https://t.me/+6591234567">', "+6591234567"),
    ],
)
def test_extract_contacts_keeps_real_numbers_in_markup_and_links(page, phone):
    assert extract_contacts(page).phones == [phone]


def test_extract_contacts_keeps_numbers_separated_by_a_slash():
    assert extract_contacts("6123 4567/8123 4567").phones == ["61234567", "81234567"]
    assert extract_contacts("6123 4567 // 8123 4567").phones == ["61234567", "81234567"]


def test_extract_contacts_stays_fast_on_repeated_url_prefixes():
    # Scanning ahead from every "https://" took about 2 seconds here, and grew with the square of the length.
    started = time.perf_counter()
    extract_contacts("https://" * 12000 + "+65")
    assert time.perf_counter() - started < 0.5


def test_select_best_logo_handles_none_fields():
    # crawl4ai returns desc=None (and sometimes alt=None); this used to crash,
    # which the scraper mistook for a Cloudflare block.
    images = [
        {"src": "https://example.org/logo.svg", "alt": None, "desc": None, "score": 1},
        {"src": None, "alt": "photo", "desc": None, "score": 5},
    ]
    assert select_best_logo(images, validate=False) == "https://example.org/logo.svg"
