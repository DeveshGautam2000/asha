from datetime import datetime

import pytest

from agent.times import dated, named_times, spoken

TIMES = [datetime(2027, 1, 5, 10), datetime(2027, 1, 5, 14, 30), datetime(2027, 1, 7, 9)]


def test_times_read_like_the_design():
    assert spoken(TIMES[0]) == "Tue 5 Jan at 10:00 AM"
    assert spoken(TIMES[1]) == "Tue 5 Jan at 2:30 PM"
    assert dated(TIMES[1]) == "Tue 5 Jan, 2:30 PM"
    assert spoken(datetime(2027, 1, 5, 12)) == "Tue 5 Jan at 12:00 PM"


def test_the_words_on_a_button_mean_that_time():
    assert [named_times(dated(when), TIMES) for when in TIMES] == [[0], [1], [2]]


@pytest.mark.parametrize("text, position", [
    ("Tue 10:00", 0), ("Tue 2:30", 1), ("Thu 9:00", 2), ("10", 0), ("10am please", 0), ("10 a.m.", 0), ("2.30", 1),
    ("14:30", 1), ("2:30 pm", 1), ("thursday", 2), ("Thursday the 7th", 2), ("the 7th", 2), ("7 January", 2),
    ("January 7 at 9", 2), ("tuesday afternoon", 1), ("Tuesday morning works", 0), ("the first one", 0),
    ("the last one", 2), ("second", 1), ("no, 2:30 please", 1), ("actually, wait, Thursday", 2),
    ("Thursdays are best", 2), ("5 jan at 10:00", 0), ("the afternoon one", 1),
])
def test_finds_the_time_the_patient_means(text, position):
    assert named_times(text, TIMES) == [position]


@pytest.mark.parametrize("text, positions", [
    ("Tuesday", [0, 1]), ("the 5th", [0, 1]), ("in the morning", [0, 2]), ("10 or 2:30", [0, 1]),
    ("Friday", []), ("11:00", []), ("Thursday at 10", []), ("9 pm", []), ("10:30", []),
])
def test_unclear_or_closed_times(text, positions):
    assert named_times(text, TIMES) == positions


@pytest.mark.parametrize("text", [
    "", "None of these", "not Thursday", "I can't do Thursday", "anything but Tuesday", "after 10", "purple", "yes",
    "maybe next month", "I need the money",
])
def test_leaves_the_rest_alone(text):
    assert named_times(text, TIMES) is None


def test_a_place_that_is_not_there():
    assert named_times("the third one", TIMES[:2]) == []
