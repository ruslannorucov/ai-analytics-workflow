"""Which new passwords are refused, as NIST SP 800-63B-4 and OWASP ASVS 5.0 ask (docs/logins.md).

Long, and not one that an attacker tries first. There are no rules about capitals, digits or
symbols, and no change every few months: both standards forbid them, because people answer
them with "Password1!" and "Password2!".

common_passwords.txt: the passwords of 15 characters or more among the million most used ones
(SecLists, Pwdb_top-1000000, https://github.com/danielmiessler/SecLists, MIT License,
Copyright (c) 2018 Daniel Miessler).
"""

import re
from functools import cache
from pathlib import Path

MIN_PASSWORD_LENGTH = 15  # NIST: without a second factor
MAX_PASSWORD_LENGTH = 200

_COMMON = Path(__file__).with_name("common_passwords.txt")
_PRODUCT = ("aianalytics", "analyticsworkflow")


def password_problem(password: str, *personal: str) -> str | None:
    """Why this password is refused, for the person who chose it. personal: their name and e-mail address."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Use at least {MIN_PASSWORD_LENGTH} characters."
    plain = password.lower()
    if plain in _common_passwords():
        return "Many people use this password, so it is one of the first to be tried. Choose another one."
    if re.fullmatch(r"(.{1,7}?)\1+.{0,6}", plain):
        return "This password repeats a few characters. Choose another one."
    letters = _letters(plain)
    for word in (*_PRODUCT, *(part for text in personal for part in (text, text.split("@")[0]))):
        word = _letters(word.lower())
        # The name inside a long sentence is fine; the name with a few characters around it is not.
        if len(word) >= 4 and word in letters and len(plain) - len(word) < 8:
            return "This password is almost your name, your e-mail address or the name of this product. Choose another one."
    return None


@cache
def _common_passwords() -> frozenset[str]:
    return frozenset(_COMMON.read_text(encoding="utf-8").split("\n"))


def _letters(text: str) -> str:
    return "".join(character for character in text if character.isalnum())
