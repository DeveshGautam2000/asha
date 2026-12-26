import httpx
import pytest

from agent import tools
from agent.graph import start_call, take_turn
from agent.prompts import HANDOFF_NOTES, UNCONFIRMED_NOTE
from api import view

MAYA = "Maya Fernandes, 14 March 1988"
BOOK = ["Book a visit", MAYA, "Primary care", "Tue 10:00"]
MOVE = ["Change or cancel", MAYA, "Move it", "Tue 10:00"]
CANCEL = ["Change or cancel", MAYA, "Cancel it"]
TIME = "Tue 5 Jan at 10:00 AM with Dr. Lena Ortiz"
SLOW = httpx.ReadTimeout("too slow")


@pytest.fixture
def flaky(epic, monkeypatch):
    """Mock Epic with problems: `flaky.problems` are used up one per matching request, a status or an exception."""

    class Flaky:
        def __init__(self):
            self.problems, self.method, self.saves, self.sent = [], None, False, []

        def request(self, method, path, **details):
            self.sent.append((method, path, details.get("headers")))
            if self.problems and self.method in (None, method):
                problem = self.problems.pop(0)
                if self.saves:
                    epic.request(method, path, **details)  # it works, but the reply is lost
                if isinstance(problem, Exception):
                    raise problem
                return httpx.Response(problem)
            return epic.request(method, path, **details)

    flaky = Flaky()
    monkeypatch.setattr(tools, "get_client", lambda: flaky)
    return flaky


@pytest.fixture
def pauses(monkeypatch):
    found = []
    monkeypatch.setattr(tools, "sleep", found.append)
    return found


def talk(*turns):
    state = start_call("abc")
    for text in turns:
        state = take_turn(state, text)
    return state


def upcoming():
    return [visit.slot.start.isoformat() for visit in tools.list_appointments(1)]


# Retrying

def test_the_client_waits_three_seconds():
    assert tools.get_client.__name__ == "refuse"  # the tests never open a real one
    assert tools.TIMEOUT_SECONDS == 3


@pytest.mark.parametrize("problem", [500, 503, SLOW, httpx.ConnectError("down")])
def test_two_failures_are_retried_with_growing_pauses(flaky, pauses, problem):
    flaky.problems = [problem, problem]
    assert len(tools.list_appointments(1)) == 1
    assert (len(flaky.sent), pauses) == (3, [0.3, 0.6])


def test_gives_up_after_three_tries(flaky, pauses):
    flaky.problems = [503] * 9
    with pytest.raises(tools.EHRError, match="503"):
        tools.list_appointments(1)
    assert (len(flaky.sent), len(pauses)) == (3, 2)


@pytest.mark.parametrize("status", [400, 404, 409, 410, 422])
def test_a_clear_no_is_not_retried(flaky, pauses, status):
    flaky.problems = [status]
    with pytest.raises(tools.EHRError) as error:
        tools.list_appointments(1)
    assert (error.value.refused, len(flaky.sent), pauses) == (True, 1, [])


def test_every_try_of_a_booking_sends_the_same_key(flaky):
    state = talk(*BOOK)
    flaky.sent, flaky.method, flaky.problems = [], "POST", [SLOW, 503]
    after = take_turn(state, "Yes")
    keys = [headers["Idempotency-Key"] for method, _, headers in flaky.sent if method == "POST"]
    assert keys == [state.booking_key] * 3
    assert after.asked_anything_else
    assert [(call.name, call.result) for call in after.tool_calls][:3] == [
        ("retry", "Try 1 failed: no reply"), ("retry", "Try 2 failed: 503"), ("book_appointment", "Confirmed"),
    ]


# Giving up

@pytest.mark.parametrize("before, text, goal", [
    (["Book a visit"], MAYA, "book a visit"),
    (["Change or cancel"], MAYA, "change or cancel a visit"),
    (["Book a visit", MAYA], "Primary care", "book a primary care visit"),
    (["Book a visit", MAYA, "Orthopedics"], "Knee", "book an orthopedics visit about: Knee"),
])
def test_an_outage_goes_to_staff_with_an_apology(flaky, before, text, goal):
    state = talk(*before)
    flaky.problems = [503] * 9
    after = take_turn(state, text)
    assert (after.handoff_reason, after.ended, after.unconfirmed) == ("ehr_error", True, None)
    assert after.messages[-1].note == HANDOFF_NOTES["ehr_error"]
    assert after.handoff_summary.endswith(
        f"Wanted to {goal}, but the record system stopped answering. Nothing has been changed or booked."
    )
    assert (after.given_name, after.given_birthdate) == (None, None)


@pytest.mark.parametrize("saves", [True, False])
@pytest.mark.parametrize("turns, method, change", [
    (BOOK, "POST", f"booking {TIME}"),
    (MOVE, "PATCH", f"moving a visit to {TIME}"),
    (CANCEL, "DELETE", "cancelling the visit on Mon 4 Jan at 3:00 PM"),
])
def test_never_claims_to_know_whether_a_change_was_saved(flaky, turns, method, change, saves):
    state = talk(*turns)
    flaky.method, flaky.saves, flaky.problems = method, saves, [SLOW] * 3
    after = take_turn(state, "Yes")
    assert (after.handoff_reason, after.messages[-1].note) == ("ehr_error", UNCONFIRMED_NOTE)
    assert after.handoff_summary.endswith(f"Please check the diary, as {change} may or may not have gone through.")
    assert "Nothing has been changed" not in after.handoff_summary
    saved = {"POST": ["2027-01-04T15:00:00", "2027-01-05T10:00:00"], "PATCH": ["2027-01-05T10:00:00"], "DELETE": []}
    assert upcoming() == (saved[method] if saves else ["2027-01-04T15:00:00"])


def test_a_refused_change_was_certainly_not_made(flaky):
    state = talk(*CANCEL)
    flaky.method, flaky.problems = "DELETE", [404]
    after = take_turn(state, "Yes")
    assert (after.handoff_reason, after.unconfirmed) == ("ehr_error", None)
    assert after.handoff_summary.endswith("Nothing has been changed or booked.")


def test_earlier_work_is_kept_in_the_summary(flaky):
    state = talk(*BOOK, "Yes", *CANCEL[:1], "Tuesday", "Cancel it")
    flaky.method, flaky.problems = "DELETE", [503] * 3
    summary = take_turn(state, "Yes").handoff_summary
    assert f"Already done: booked {TIME}; please check the diary, as cancelling the visit on Tue 5 Jan" in summary


def test_a_confirmed_booking_stands_if_the_system_then_stops(flaky):
    state = talk(*BOOK)
    flaky.method, flaky.problems = "GET", [503] * 9
    after = take_turn(state, "Yes")
    assert after.messages[-2].text == "See you Tue 5 Jan at 10:00 AM."
    assert (after.handoff_reason, after.asked_anything_else) == (None, True)


def test_the_page_does_not_wait_for_a_diary_during_an_outage(flaky):
    state = talk(*BOOK)
    flaky.problems = [503] * 9
    after = take_turn(state, "Yes")
    flaky.sent = []
    assert view.show(after).diary is None
    assert flaky.sent == []
