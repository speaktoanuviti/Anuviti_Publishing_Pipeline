"""Screenshot choice for Sell pins: the Pin Queue row (ID + crop) is the source of truth."""
import datetime as dt
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "pipeline"))
import run  # noqa: E402

DAY = dt.date(2026, 12, 12)
SECRET = [{"id": "A", "crop": [1, 2, 30, 40]}, {"id": "B", "crop": "phone"}]


@pytest.fixture(autouse=True)
def clear_notes():
    run.notes.clear()


def test_id_and_crop_from_the_row():
    row = {"Screenshot ID": "X", "Screenshot Crop": "203,892,1553,1715"}
    assert run.pick_screenshot(row, [], DAY, 1) == {"id": "X", "crop": [203, 892, 1553, 1715]}
    assert run.notes == []


def test_crop_accepts_brackets_spaces_and_phone():
    assert run.parse_crop("[40, 10, 838, 560]") == [40, 10, 838, 560]
    assert run.parse_crop("PHONE") == "phone"
    assert run.parse_crop("") == "phone"


@pytest.mark.parametrize("bad", ["1,2,3", "a,b,c,d", "50,10,40,60", "-1,0,5,5", "1,2,3,4,5"])
def test_bad_crop_fails_loudly(bad):
    with pytest.raises(RuntimeError, match="Screenshot Crop"):
        run.parse_crop(bad)


def test_id_without_crop_uses_phone_crop_and_says_so():
    pick = run.pick_screenshot({"Screenshot ID": "X"}, [], DAY, 3)
    assert pick == {"id": "X", "crop": "phone"}
    assert any("Pin 3" in n and "phone crop" in n for n in run.notes)


def test_row_crop_wins_over_legacy_secret():
    row = {"Screenshot ID": "A", "Screenshot Crop": "phone"}
    assert run.pick_screenshot(row, SECRET, DAY, 1) == {"id": "A", "crop": "phone"}


def test_legacy_secret_crop_used_while_secret_exists():
    assert run.pick_screenshot({"Screenshot ID": "A"}, SECRET, DAY, 1) == SECRET[0]
    assert run.notes == []


def test_legacy_rotation_when_no_id():
    assert run.pick_screenshot({}, SECRET, DAY, 1) == SECRET[DAY.toordinal() % 2]


def test_no_id_and_no_secret_is_a_clear_error():
    with pytest.raises(RuntimeError, match="no Screenshot ID"):
        run.pick_screenshot({}, [], DAY, 1)
