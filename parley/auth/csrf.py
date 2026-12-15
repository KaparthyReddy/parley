import hmac
import secrets


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def valid(expected: str | None, supplied: str | None) -> bool:
    if not expected or not supplied:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), supplied.encode("utf-8"))
