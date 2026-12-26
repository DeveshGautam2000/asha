from datetime import date

import pytest

from agent.personal_details import read_details

TODAY = date(2027, 1, 4)
BORN = date(1988, 3, 14)


@pytest.mark.parametrize("text", [
    "14 March 1988", "14 Mar 1988", "14th March 1988", "14th of March, 1988", "14 march 88", "14-Mar-1988",
    "March 14 1988", "March 14th, 1988", "Mar. 14, 1988",
    "14/03/1988", "14/3/88", "14-03-1988", "14.03.1988", "14 03 1988", "1988-03-14", "1988/3/14",
    "03/14/1988",
])
def test_reads_dates_however_they_are_written(text):
    assert read_details(text, TODAY) == (None, BORN)
    assert read_details(f"Maya Fernandes, {text}", TODAY) == ("Maya Fernandes", BORN)
    assert read_details(f"{text} Maya Fernandes", TODAY) == ("Maya Fernandes", BORN)


def test_an_unclear_date_is_read_day_first():
    assert read_details("03/04/1988", TODAY)[1] == date(1988, 4, 3)


@pytest.mark.parametrize("text, expected", [("1 Sept 2005", date(2005, 9, 1)), ("2/1/27", date(2027, 1, 2))])
def test_other_dates(text, expected):
    assert read_details(text, TODAY)[1] == expected


@pytest.mark.parametrize("text", ["31 February 1988", "14 Smarch 1988", "14/13/1988", "1 January 1850", "5 January 2027", "1988", "March 1988"])
def test_impossible_or_partial_dates_are_ignored(text):
    assert read_details(text, TODAY)[1] is None


@pytest.mark.parametrize("text, name", [
    ("My name is Maya Fernandes and I was born on 14 March 1988", "Maya Fernandes"),
    ("Hi, I'm maya fernandes, DOB 14/03/1988", "maya fernandes"),
    ("It\u2019s Maya Fernandes. Date of birth: March 14, 1988", "Maya Fernandes"),
    ("Siobh\u00e1n O\u2019Brien-Smith 14/03/1988", "Siobh\u00e1n O'Brien-Smith"),
    ("Juan de la Cruz, 14 March 1988", "Juan de la Cruz"),
    ("April May, 14 March 1988", "April May"),
    ("Sorry, it's actually Maya Fernandes, 14 March 1988", "Maya Fernandes"),
    ("No, Maya Fernandes, 14 March 1988", "Maya Fernandes"),
])
def test_finds_the_name_in_a_sentence(text, name):
    assert read_details(text, TODAY) == (name, BORN)


@pytest.mark.parametrize("text", ["Maya", "I don't remember", "I don\u2019t know my date of birth", "why do you need that?", "no idea", "", "12345"])
def test_does_not_mistake_other_replies_for_a_name(text):
    assert read_details(text, TODAY) == (None, None)
