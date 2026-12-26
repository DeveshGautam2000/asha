"""The shared header, staff menu and "page not found" page."""

import re

import pytest
from fastapi.testclient import TestClient

from api import pages
from api.main import UI_DIR, app

client = TestClient(app)
BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


def get(path):
    return client.get(path, headers=BROWSER)


def staff_pages():
    return [(path, get(path).text) for path in pages.STAFF_PAGES]


def test_every_staff_page_marks_itself_in_the_menu_and_has_sign_out():
    for path, page in staff_pages():
        links = re.findall(r'<a href="(/staff[^"]*)"( aria-current="page")?>([^<]+)</a>', page)
        assert [(url, name) for url, _, name in links] == list(pages.STAFF_PAGES.items())
        assert [url for url, current, _ in links if current] == [path]
        assert "Sign out" in page


def test_pages_share_the_styles_logo_and_icons():
    for page in [*(page for _, page in staff_pages()), get("/nowhere").text]:
        for file in ("/tokens.css", "/app.css", "/icons/icon.svg", "/icons/favicon-32.png", "/icons/apple-touch-icon.png"):
            assert f'href="{file}"' in page
        assert '<html lang="en">' in page and page.count("<h1>") == 1 and "$" not in page
        assert re.search(r'src="/logo/asha-logo(-white)?\.svg"', page)


def test_every_file_and_link_on_a_page_works():
    for page in [*(page for _, page in staff_pages()), get("/nowhere").text, get("/talk").text]:
        for url in set(re.findall(r'(?:href|src)="(/[^"]*)"', page)):
            assert get(url).status_code == 200, url


@pytest.mark.parametrize("path", ["/nowhere", "/staff/nowhere", "/talk/extra", "/pages/head.html", "/pages/", "/missing.css"])
def test_unknown_addresses_show_a_page_with_a_link_home(path):
    response = get(path)
    assert response.status_code == 404
    assert "We can't find that page" in response.text
    assert 'href="/">Go to the home page</a>' in response.text


def test_the_address_is_never_repeated_on_the_page():
    response = get("/<script>alert(1)</script>")
    assert response.status_code == 404
    assert "alert" not in response.text


@pytest.mark.parametrize("path, headers", [("/api/nowhere", BROWSER), ("/nowhere", {"accept": "application/json"})])
def test_scripts_get_json(path, headers):
    response = client.get(path, headers=headers)
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


def test_home_leads_to_asha_for_now():
    response = client.get("/", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (307, "/talk")


def test_only_the_tokens_define_colours():
    assert re.findall(r"#[0-9a-f]{3,8}\b|rgba?\(", (UI_DIR / "app.css").read_text(encoding="utf-8"), re.I) == []
