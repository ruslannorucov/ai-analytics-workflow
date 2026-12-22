"""The dataset template of an uploaded file, built from its profile.

A bundled dataset has a template written by people (business rules, metrics,
example queries). An uploaded file has only what the file says: its sheets,
columns, original headers and which columns hold masked personal data. That is
enough for the agents to plan and write SQL; the period the data covers comes
from the first date column, like the coverage of a bundled template.
"""

from app.datasets import DatasetTemplate
from app.history import Upload

from .store import SCHEMA


def template_for(upload: Upload) -> DatasetTemplate:
    profile = upload.profile
    tables = profile.get("tables", [])
    sheets = ", ".join(f"{t['name']} ({t['rows']:,} rows)" for t in tables)
    instructions = [
        "The data comes from an uploaded file: each sheet is one table. Column comments give the original "
        "headers; use them to match the words of the question.",
        "There are no agreed metric definitions for this file: say in the plan how each number is computed.",
    ]
    masked = profile.get("masked", [])
    if masked:
        names = ", ".join(f"{m['table']}.{m['column']} ({m['kind']})" for m in masked)
        instructions.append(
            f"Personal data was masked when the file was uploaded: {names}. Their values are tokens such as "
            "email_3f2a9c1d (the same person has the same token everywhere). Count, group and join on them, but "
            "never present a token as a name or try to guess the real value."
        )
    date = profile.get("date_column")
    return DatasetTemplate(
        id=upload.id,
        name=upload.name[:60],
        description=f"Uploaded file {upload.filename}: {sheets}."[:300],
        domain="uploaded file",
        kind="file",
        schema=SCHEMA,
        coverage={"view": date["table"], "column": date["column"]} if date else None,
        dates=[{"view": t["name"], "column": c["name"]} for t in tables for c in t["columns"] if c["type"] == "date"],
        masked_columns=[f"{m['table']}.{m['column']}" for m in masked],
        instructions=instructions,
        sample_questions=[],
    )
