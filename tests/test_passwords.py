import pytest

from parley.auth import passwords

PASSWORD = "correct-horse-battery"


def test_round_trip():
    stored = passwords.hash_password(PASSWORD)
    assert stored.startswith("scrypt$")
    assert passwords.verify_password(PASSWORD, stored)
    assert not passwords.verify_password("wrong-password-1", stored)


def test_hashes_are_salted():
    assert passwords.hash_password(PASSWORD) != passwords.hash_password(PASSWORD)


def test_malformed_hashes_never_verify():
    for bad in ("", "plain", "scrypt$x$y", "md5$1$2$3$4$5", "scrypt$1$2$3$!!$!!"):
        assert passwords.verify_password("anything-long-1", bad) is False


def test_equivalent_unicode_forms_match():
    composed = "caf\u00e9-password-1"
    decomposed = "cafe\u0301-password-1"
    stored = passwords.hash_password(composed)
    assert passwords.verify_password(decomposed, stored)


def test_needs_rehash_for_weaker_parameters():
    weak = passwords.hash_password(PASSWORD, n=passwords.SCRYPT_N // 2)
    assert passwords.needs_rehash(weak)
    assert not passwords.needs_rehash(passwords.hash_password(PASSWORD))
    assert passwords.needs_rehash("not-a-hash")


def test_production_parameters_work(monkeypatch):
    monkeypatch.setattr(passwords, "SCRYPT_N", 2**14)
    stored = passwords.hash_password(PASSWORD)
    assert "$16384$8$1$" in stored
    assert passwords.verify_password(PASSWORD, stored)
    assert not passwords.needs_rehash(stored)


def test_policy_rejects_weak_passwords():
    for weak in ("short", "password123", "1234567890", "aaaaaaaaaaaa", "x" * 200):
        with pytest.raises(passwords.WeakPassword):
            passwords.validate_password(weak)
    with pytest.raises(passwords.WeakPassword):
        passwords.validate_password("johnsmith-2026", email="johnsmith@example.com")


def test_policy_accepts_a_good_passphrase():
    passwords.validate_password(PASSWORD, email="a@example.com")
