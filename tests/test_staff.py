"""Staff sign-in (A-8)."""

import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from agent.config import Settings
from api import pages, staff
from api import store as own
from api.main import UI_DIR, app
from tests.conftest import STAFF

PAGES = list(pages.STAFF_PAGES)


@pytest.fixture
def browser(staff_store):
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def nadia(browser):
    assert sign_in(browser).status_code == 204
    return browser


@pytest.fixture
def clock(monkeypatch):
    """Call it to let some seconds pass."""
    now = [staff.monotonic()]
    monkeypatch.setattr(staff, "monotonic", lambda: now[0])

    def wait(seconds):
        now[0] += seconds

    return wait


def sign_in(browser, **changes):
    return browser.post("/api/staff/sign-in", json={**STAFF, **changes})


def outcome(response):
    return response.status_code, response.json()["detail"]


# Only staff get in

@pytest.mark.parametrize("path", [*PAGES, "/staff/", "/staff/not-a-page"])
def test_visitors_are_sent_to_sign_in_from_every_page(browser, path):
    response = browser.get(path)
    assert (response.status_code, response.headers["location"]) == (303, f"/staff/sign-in?next={path}")
    assert "Clinic" not in response.text


@pytest.mark.parametrize("method, path", [
    ("POST", "/api/staff/sign-out"), ("GET", "/api/staff"), ("GET", "/api/staff/handoffs"), ("PUT", "/api/staff/not-built"),
])
def test_every_staff_api_refuses_visitors(browser, method, path):
    assert outcome(browser.request(method, path)) == (401, staff.SIGN_IN_FIRST)
    browser.cookies.set(staff.COOKIE, "made-up")
    assert browser.request(method, path).status_code == 401


def test_patient_pages_stay_open(browser):
    for path in ("/", "/talk", "/visits", "/staff/sign-in", "/staff.js"):
        assert browser.get(path).status_code == 200


def test_signing_in_opens_every_page(nadia):
    for path in PAGES:
        page = nadia.get(path)
        assert page.status_code == 200 and "Nadia Rahman, front desk" in page.text
        assert page.headers["cache-control"] == "no-store"
    assert nadia.get("/api/staff/nowhere").status_code == 404


def test_the_email_can_be_typed_in_any_case(browser):
    assert sign_in(browser, email=f" {STAFF['email'].upper()} ").status_code == 204


def test_after_signing_in_they_reach_the_page_they_wanted(browser):
    assert 'data-next="/staff/diary"' in browser.get("/staff/sign-in?next=/staff/diary").text
    for unsafe in ("https://bad.example", "//bad.example", "/staff/sign-in", "javascript:alert(1)", '"><script>'):
        page = browser.get("/staff/sign-in", params={"next": unsafe}).text
        assert 'data-next="/staff"' in page and "bad.example" not in page and "alert(" not in page
    sign_in(browser)
    response = browser.get("/staff/sign-in")
    assert (response.status_code, response.headers["location"]) == (303, "/staff")


# The password (AC1, AC2)

def test_the_password_is_only_kept_as_a_hash(staff_store):
    with Session(staff_store) as session:
        [person] = session.exec(select(own.Staff)).all()
    assert STAFF["password"] not in person.model_dump_json()
    assert (person.name, person.role) == ("Nadia Rahman", "front desk")
    assert own.hash_password("same") != own.hash_password("same")  # each has its own salt


def test_the_password_follows_the_settings(browser, staff_store):
    before = own.find_staff(STAFF["email"]).password_hash
    own.add_demo_staff(staff_store, STAFF["password"])
    assert own.find_staff(STAFF["email"]).password_hash == before  # still one account
    own.add_demo_staff(staff_store, "another password")
    assert sign_in(browser).status_code == 401
    assert sign_in(browser, password="another password").status_code == 204


@pytest.mark.parametrize("password", [None, "", own.PLACEHOLDER])
def test_nobody_can_sign_in_until_a_password_is_chosen(browser, staff_store, password):
    own.add_demo_staff(staff_store, password)
    for given in (STAFF["password"], "", own.PLACEHOLDER):
        assert outcome(sign_in(browser, password=given)) == (503, staff.NOT_SET_UP)
    assert staff.sessions == {}


def test_the_example_settings_hold_only_the_placeholder():
    example = Settings(_env_file=UI_DIR.parent / ".env.example")
    assert example.staff_password.get_secret_value() == own.PLACEHOLDER
    assert own.PLACEHOLDER not in repr(example)


# The session (AC2)

def test_the_cookie(browser):
    cookie = sign_in(browser).headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie and "Max-Age=28800" in cookie
    assert "nadia" not in cookie.lower()
    secure = TestClient(app, base_url="https://testserver")
    assert "Secure" in sign_in(secure).headers["set-cookie"]


def test_it_ends_after_8_hours_even_in_use(browser, clock):
    sign_in(browser)
    clock(8 * 3600 - 1)
    assert browser.get("/staff").status_code == 200
    clock(1)
    assert browser.get("/staff").status_code == 303
    assert browser.post("/api/staff/sign-out").status_code == 401


def test_signing_out_ends_the_session_for_good(nadia):
    token = nadia.cookies[staff.COOKIE]
    assert nadia.post("/api/staff/sign-out").status_code == 204
    nadia.cookies.set(staff.COOKIE, token)
    assert nadia.get("/staff").status_code == 303


def test_signing_in_again_replaces_the_session(nadia):
    token = nadia.cookies[staff.COOKIE]
    sign_in(nadia)
    assert token not in staff.sessions and len(staff.sessions) == 1


# Wrong tries (AC3)

def test_a_wrong_email_and_a_wrong_password_look_the_same(browser):
    replies = [sign_in(browser, email="nobody@clinic.example"), sign_in(browser, password="wrong")]
    assert [outcome(reply) for reply in replies] == [(401, staff.WRONG)] * 2


def test_an_unknown_email_takes_as_much_work(browser, monkeypatch):
    checked = []
    monkeypatch.setattr(staff, "matches", lambda password, password_hash: checked.append(password_hash) or False)
    sign_in(browser, email="nobody@clinic.example")
    assert checked == [staff.NO_PASSWORD]


def test_five_wrong_tries_mean_a_minute_of_waiting(browser, clock):
    for number in range(4):
        assert sign_in(browser, email=f"{number}@clinic.example").status_code == 401
    fifth = sign_in(TestClient(app), password="wrong")  # another browser counts too
    assert outcome(fifth) == (429, staff.WAIT) and fifth.headers["retry-after"] == "60"
    clock(59)
    assert outcome(sign_in(browser)) == (429, staff.WAIT)  # even the right password
    clock(1)
    assert sign_in(browser, password="wrong").status_code == 401  # counting starts again
    assert sign_in(browser).status_code == 204


def test_signing_in_clears_the_count(browser):
    for _ in range(2):
        for _ in range(4):
            assert sign_in(browser, password="wrong").status_code == 401
        assert sign_in(browser).status_code == 204


def test_many_tries_at_once_get_no_extra_guesses(browser, monkeypatch):
    checked = []
    monkeypatch.setattr(staff, "matches", lambda *given: checked.append(given) or False)
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda _: sign_in(TestClient(app), password="wrong"), range(16)))
    assert len(checked) == 5


# Privacy and the page (AC4, AC5)

def test_logs_hold_no_email_or_password(browser, capsys):
    sign_in(browser, password="wrong-secret")
    sign_in(browser)
    logged = capsys.readouterr().out
    assert '"result": "wrong"' in logged and '"result": "ok"' in logged
    assert not any(private in logged for private in ("wrong-secret", STAFF["password"], "nadia", "Nadia"))


def test_the_page_can_never_put_the_password_in_the_address(browser):
    page = browser.get("/staff/sign-in").text
    assert re.search(r'<form [^>]*method="post"', page)
    assert 'id="show" type="button"' in page and 'type="password"' in page
    for url in set(re.findall(r'(?:href|src)="(/[^"]*)"', page)):
        assert browser.get(url).status_code == 200, url
    assert len(re.findall("<h1", page)) == 1 and "$" not in page


def test_the_readme_is_honest_about_the_security():
    readme = (UI_DIR.parent / "README.md").read_text(encoding="utf-8")
    assert "This is demo security, not enough for a real clinic." in readme


@pytest.mark.parametrize("path", ["/staff", "/staff/diary", "/staff/calls", "/staff/answers", "/staff/tests"])
def test_no_page_uses_an_id_twice(epic, staff_store, path):
    browser = TestClient(app)
    assert browser.post("/api/staff/sign-in", json=STAFF).status_code == 204
    ids = re.findall(r'\sid="([^"]+)"', browser.get(path).text)
    assert "main" in ids and len(ids) == len(set(ids))
