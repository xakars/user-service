import pytest
from app.utils.jwt import get_password_hash, verify_password


def test_password_hashing_and_verification():
    password = "SuperSecretPassword123!"
    hashed = get_password_hash(password)
    assert hashed != password

    assert verify_password(password, hashed) is True


def test_password_verification_fail():
    password = "SuperSecretPassword123!"
    wrong_password = "WrongPassword999!"

    hashed = get_password_hash(password)

    assert verify_password(wrong_password, hashed) is False


def test_same_pass_have_diff_hash():
    password = "SamePassword"
    hashed1 = get_password_hash(password)
    hashed2 = get_password_hash(password)
    assert hashed1 != hashed2
