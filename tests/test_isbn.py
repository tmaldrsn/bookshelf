import pytest

from app import db


@pytest.mark.parametrize("isbn", ["9780441013593", "0441013597", "080442957X", "9780439139601"])
def test_valid_isbns(isbn):
    assert db.valid_isbn(isbn)


@pytest.mark.parametrize("isbn", ["", "123", "9780441013594", "0441013598", "97804410135930", "abcdefghij"])
def test_invalid_isbns(isbn):
    assert not db.valid_isbn(isbn)


def test_clean_isbn_strips_hyphens_and_uppercases_x():
    assert db.clean_isbn("978-0-441-01359-3") == "9780441013593"
    assert db.clean_isbn("080442957x") == "080442957X"
    assert db.clean_isbn(None) == ""


def test_conversion_round_trip():
    assert db.isbn13_to_10("9780441013593") == "0441013597"
    assert db.isbn10_to_13("0441013597") == "9780441013593"


def test_isbn10_with_x_check_digit():
    assert db.isbn13_to_10(db.isbn10_to_13("080442957X")) == "080442957X"


def test_979_has_no_isbn10():
    assert db.isbn13_to_10("9791032305690") == ""


def test_normalize_derives_the_other_form():
    assert db.normalize_isbns("9780441013593", None) == ("9780441013593", "0441013597")
    assert db.normalize_isbns(None, "0441013597") == ("9780441013593", "0441013597")


def test_normalize_accepts_either_kind_in_either_field():
    assert db.normalize_isbns("0441013597", None) == ("9780441013593", "0441013597")
    assert db.normalize_isbns(None, "9780441013593") == ("9780441013593", "0441013597")
