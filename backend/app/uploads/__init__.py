"""Uploaded Excel/CSV files: read, mask personal data, store as a DuckDB dataset (M1 Excel Agent).

    reader.py    the file -> clean tables (Pandas)
    pii.py       personal data -> tokens
    store.py     tables -> a compressed DuckDB file + a profile
    template.py  the profile -> the dataset template the agents read
"""

from .pii import Masker, MaskedColumn
from .reader import FileReadError, Table, read_tables
from .store import PreparedUpload, prepare_upload

__all__ = ["FileReadError", "MaskedColumn", "Masker", "PreparedUpload", "Table", "prepare_upload", "read_tables"]
