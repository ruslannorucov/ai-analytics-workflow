"""Mask personal data in uploaded tables before anything is stored or sent to an LLM.

Two ways to find it (the usual approach of data loss prevention tools such as
Microsoft Presidio and Google Cloud DLP, kept small here):

1. Column names: a column called email, phone, telefon, customer_name, ad,
   soyad, address, iban, passport, fin ... is masked as a whole.
2. Values: in every other text column, e-mail addresses, international phone
   numbers (+994 50 123 45 67) and card numbers (13-19 digits that pass the Luhn
   check) are replaced inside the text.

A value becomes a token such as email_3f2a9c1d: a keyed hash of the value. The
same value gets the same token everywhere in the file, so the agents can still
count customers, group by them and join sheets on them, but the real value is
never stored. The key is random per upload and thrown away, so nobody (us
included) can turn a token back into the value.
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass

import pandas as pd

from .reader import Table

# Column name patterns (matched against the SQL name, e.g. musteri_adi) -> kind of data.
NAME_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("email", re.compile(r"(^|_)(e_?mail|mail|epoct)(_|$)")),
    ("phone", re.compile(r"(^|_)(phone|tel|telefon|mobile|mobil|cell|gsm|whatsapp)(_|$)")),
    ("card", re.compile(r"(^|_)(card|kart|pan)(_?(no|number|nomre|nomresi))?(_|$)")),
    ("iban", re.compile(r"(^|_)iban(_|$)")),
    ("id_document", re.compile(r"(^|_)(passport|pasport|ssn|fin|fin_kod|national_id|id_card|vesiqe)(_|$)")),
    ("address", re.compile(r"(^|_)(address|adres|unvan|street|kuce)(_|$)")),
    ("name", re.compile(r"(^|_)(first_?name|last_?name|full_?name|surname|customer_?name|client_?name|"
                        r"contact_?name|employee_?name|name|ad|adi|soyad|soyadi|ata_adi|musteri_adi|"
                        r"musteri|customer|client|ism|isim)(_|$)")),
]
# Codes of people are already pseudonyms; masking them would only hide joins from the reader.
CODE_SUFFIX = re.compile(r"_(id|code|kod|kodu|no|nomre|nomresi|key|type|tipi|segment|count|say|group|qrup|level|status)$")
# Name columns that are about things, not people.
NOT_PERSONAL = re.compile(r"(product|item|menu|dish|category|branch|store|shop|city|country|region|company|"
                          r"brand|file|sheet|table|filial|mehsul|kateqoriya|seher|olke|sirket)")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE = re.compile(r"\+\d{1,3}[\s.-]?\(?\d{2,3}\)?[\s.-]?\d{3}[\s.-]?\d{2}[\s.-]?\d{2}\b")
CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")


@dataclass(frozen=True)
class MaskedColumn:
    table: str
    column: str
    kind: str  # email, phone, card, iban, id_document, address, name
    how: str  # "column" (the whole column) or "values" (found inside the text)
    values: int  # how many values were masked

    def as_dict(self) -> dict:
        return {"table": self.table, "column": self.column, "kind": self.kind, "how": self.how,
                "values": self.values}


class Masker:
    def __init__(self, key: bytes | None = None):
        self._key = key or secrets.token_bytes(32)

    def token(self, kind: str, value) -> str:
        normal = str(value).strip().lower()
        if kind in ("phone", "card", "iban"):
            normal = re.sub(r"[^0-9a-z]", "", normal)
        digest = hmac.new(self._key, f"{kind}:{normal}".encode(), hashlib.sha256).hexdigest()[:8]
        return f"{kind}_{digest}"

    def mask_tables(self, tables: list[Table]) -> list[MaskedColumn]:
        """Mask in place; returns what was masked."""
        masked: list[MaskedColumn] = []
        for table in tables:
            for column in list(table.frame.columns):
                result = self._mask_column(table, column)
                if result:
                    masked.append(result)
        return masked

    def _mask_column(self, table: Table, column: str) -> MaskedColumn | None:
        series = table.frame[column]
        kind = column_kind(column)
        if kind is not None:
            present = series.notna()
            table.frame[column] = series.astype(object).where(~present, series[present].map(
                lambda value: self.token(kind, value)))
            return MaskedColumn(table.name, column, kind, "column", int(present.sum()))
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
            return None
        found: dict[str, int] = {}

        def replace(text):
            if not isinstance(text, str):
                return text
            for kind_, pattern in (("email", EMAIL), ("phone", PHONE), ("card", CARD)):
                def sub(match, kind_=kind_):
                    if kind_ == "card" and not luhn(match.group()):
                        return match.group()
                    found[kind_] = found.get(kind_, 0) + 1
                    return self.token(kind_, match.group())
                text = pattern.sub(sub, text)
            return text

        table.frame[column] = series.map(replace)
        if not found:
            return None
        kind = max(found, key=found.get)
        return MaskedColumn(table.name, column, kind, "values", sum(found.values()))


def column_kind(column: str) -> str | None:
    """The kind of personal data a column holds, judged by its SQL name."""
    for kind, pattern in NAME_PATTERNS:
        if pattern.search(column):
            if kind in ("name", "address") and (NOT_PERSONAL.search(column) or CODE_SUFFIX.search(column)):
                return None
            return kind
    return None


def luhn(text: str) -> bool:
    digits = [int(ch) for ch in text if ch.isdigit()]
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0
