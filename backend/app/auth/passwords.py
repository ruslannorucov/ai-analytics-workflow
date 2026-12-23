"""Password hashes and random tokens, with Python's standard library only.

A password hash must be slow and need memory, so that somebody who steals the table can
try only a few guesses per second: scrypt does that. The parameters are one of the
settings OWASP recommends (16 MB per hash, which fits the smallest server). They are
stored in the hash itself, so they can be raised later without breaking old passwords.

Tokens (sessions, links) are 256 random bits: nobody can guess them, so a fast SHA-256 is
enough to keep the stored value useless for a thief.
"""

import base64
import hashlib
import hmac
import secrets
import threading

_N, _R, _P = 2**14, 8, 5
_KEY_BYTES = 32
# Every hash takes 16 MB while it is calculated: many logins at the same moment wait for each
# other instead of filling the memory of a small server.
_AT_ONCE = threading.BoundedSemaphore(2)


def hash_password(password: str) -> str:
    """scrypt$N$r$p$salt$key"""
    salt = secrets.token_bytes(16)
    return "$".join(["scrypt", str(_N), str(_R), str(_P), _encode(salt), _encode(_derive(password, salt, _N, _R, _P))])


def verify_password(password: str, stored: str) -> bool:
    _, n, r, p, salt, key = stored.split("$")
    return hmac.compare_digest(_derive(password, _decode(salt), int(n), int(r), int(p)), _decode(key))


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _AT_ONCE:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=_KEY_BYTES, maxmem=256 * n * r)


def _encode(value: bytes) -> str:
    return base64.b64encode(value).decode()


def _decode(value: str) -> bytes:
    return base64.b64decode(value)
