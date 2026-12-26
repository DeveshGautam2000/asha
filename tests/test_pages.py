"""The shared header, staff menu and "page not found" page."""

import re

import pytest
from fastapi.testclient import TestClient

from api import pages, staff
from api.main import UI_DIR, app

client = TestClient(app)
BROWSER = {"accept": "text/html,application/xhtml+xml,*/*;q=0.8"}


@pytest.fixture(autouse=True)
def signed_in(monkeypatch):
    """These pages are shown to staff. test_staff.py covers everyone else."""
    monkeypatch.setitem(staff.sessions, "token", staff.StaffSession(1, "Nadia Rahman", "front desk", float("inf")))
    client.cookies.set(staff.COOKIE, "token")


def get(path):
    return client.get(path, headers=BROWSER)


def staff_pages():
    return [(path, get(path).text) for path in pages.STAFF_PAGES]


def test_every_staff_page_marks_itself_in_the_menu_and_has_sign_out():
    for path, page in staff_pages():
        links = re.findall(r'<a href="(/staff[^"]*)"( aria-current="page")?>([^<]+)</a>', page)
        assert [(url, name) for url, _, name in links] == list(pages.STAFF_PAGES.items())
        assert [url for url, current, _ in links if current] == [path]
        assert "Nadia Rahman, front desk" in page and "Sign out" in page


def test_pages_share_the_styles_logo_and_icons():
    for page in [*(page for _, page in staff_pages()), *(get(path).text for path in ("/", "/visits", "/nowhere"))]:
        for file in ("/tokens.css", "/app.css", "/icons/icon.svg", "/icons/favicon-32.png", "/icons/apple-touch-icon.png"):
            assert f'href="{file}"' in page
        assert '<html lang="en">' in page and len(re.findall(r"<h1[ >]", page)) == 1 and "$" not in page
        assert re.search(r'src="/logo/asha-logo(-white)?\.svg"', page)


def test_every_file_and_link_on_a_page_works():
    for page in [*(page for _, page in staff_pages()), *(get(path).text for path in ("/", "/visits", "/nowhere", "/talk"))]:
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


def test_home_has_the_agreed_words_and_links():
    page = get("/").text
    for text in ("Book your clinic visit by talking to Asha", "Monday to Friday, 8 AM to 5 PM", "555-0142",
                 "Call your local emergency number, not Asha.", "Asha is an automated assistant."):
        assert text in page
    cards = re.findall(r'<a class="card" href="([^"]+)"><span><b>([^<]+)</b>', page)
    assert cards == [
        ("/talk?need=book", "Book a visit"), ("/talk?need=change", "Change or cancel a visit"),
        ("/talk?need=question", "Ask a question"), ("/talk?need=person", "Talk to a person"),
    ]


def test_pages_still_to_come_say_so():
    for path, page in staff_pages():
        if path in pages.BUILT:
            continue
        assert f"<h1>{pages.STAFF_PAGES[path]}</h1>" in page and "This page isn't built yet." in page


def test_only_the_tokens_define_colours():
    assert re.findall(r"#[0-9a-f]{3,8}\b|rgba?\(", (UI_DIR / "app.css").read_text(encoding="utf-8"), re.I) == []


def test_talk_offers_larger_text_before_the_page_is_drawn():
    page = get("/talk").text
    assert 'id="text-size" type="button">Larger text</button>' in page
    assert page.index('id="text-size"') < page.index('src="/text-size.js"') < page.index('class="talk"')
    script, styles = ((UI_DIR / file).read_text(encoding="utf-8") for file in ("text-size.js", "app.css"))
    assert "localStorage" in script
    assert "--zoom: 1.2" in styles  # 20% larger
