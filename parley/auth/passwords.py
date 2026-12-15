from __future__ import annotations

import base64
import hashlib
import hmac
import os
import unicodedata
from functools import lru_cache

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
KEY_LEN = 32
SALT_LEN = 16
MAX_MEMORY = 128 * 1024 * 1024
MIN_LENGTH = 10
MAX_LENGTH = 128

COMMON = frozenset(
    {
        "password",
        "password1",
        "password12",
        "password123",
        "password1234",
        "passw0rd123",
        "1234567890",
        "12345678910",
        "123456789012",
        "qwertyuiop",
        "qwerty12345",
        "qwertyuiop123",
        "letmein123",
        "letmein1234",
        "welcome123",
        "welcome1234",
        "iloveyou123",
        "admin12345",
        "administrator",
        "changeme123",
        "changeme1234",
        "abcdefghij",
        "abc1234567",
        "1q2w3e4r5t",
        "0987654321",
    }
)


class WeakPassword(ValueError):
    pass


def _normalise(password: str) -> bytes:
    return unicodedata.normalize("NFKC", password).encode("utf-8")


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def hash_password(
    password: str,
    *,
    n: int | None = None,
    r: int | None = None,
    p: int | None = None,
) -> str:
    n = n or SCRYPT_N
    r = r or SCRYPT_R
    p = p or SCRYPT_P
    salt = os.urandom(SALT_LEN)
    digest = hashlib.scrypt(
        _normalise(password),
        salt=salt,
        n=n,
        r=r,
        p=p,
        dklen=KEY_LEN,
        maxmem=MAX_MEMORY,
    )
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(digest)}"


def _parse(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return None
        return (
            int(n),
            int(r),
            int(p),
            base64.b64decode(salt, validate=True),
            base64.b64decode(digest, validate=True),
        )
    except (ValueError, AttributeError, TypeError):
        return None


def verify_password(password: str, stored: str) -> bool:
    parsed = _parse(stored)
    if parsed is None:
        return False
    n, r, p, salt, expected = parsed
    try:
        actual = hashlib.scrypt(
            _normalise(password),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=MAX_MEMORY,
        )
    except (ValueError, MemoryError):
        return False
    return hmac.compare_digest(actual, expected)


def needs_rehash(stored: str) -> bool:
    parsed = _parse(stored)
    if parsed is None:
        return True
    n, r, p, _salt, _digest = parsed
    return n < SCRYPT_N or r < SCRYPT_R or p < SCRYPT_P


@lru_cache(maxsize=1)
def dummy_hash() -> str:
    return hash_password("dummy-password-used-for-timing")


def validate_password(password: str, *, email: str = "") -> None:
    if len(password) < MIN_LENGTH:
        raise WeakPassword(f"Use at least {MIN_LENGTH} characters.")
    if len(password) > MAX_LENGTH:
        raise WeakPassword(f"Use at most {MAX_LENGTH} characters.")
    lowered = password.lower()
    if lowered in COMMON or len(set(password)) < 4:
        raise WeakPassword("That password is too easy to guess.")
    local = email.split("@")[0].lower() if email else ""
    if len(local) >= 4 and local in lowered:
        raise WeakPassword("Do not include your email name in your password.")
