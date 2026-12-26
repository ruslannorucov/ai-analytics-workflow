"""Check every data source of this server: connection, rights, template, personal data.

Usage (from the backend/ folder; in an installation: ./analytics.sh check-data):
    python scripts/check_data_sources.py              # all
    python scripts/check_data_sources.py collections  # one, by its id

Changes nothing and calls no AI. Run it after a template or a connection was changed. Exit code 1
when something has to be repaired.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import ConfigError, load_settings  # noqa: E402
from app.datasets import DatasetCatalog, DatasetError  # noqa: E402
from app.datasets.check import Level, check_dataset  # noqa: E402
from app.personal_data import PersonalDataCheck  # noqa: E402

MARKS = {Level.OK: "[ OK ]", Level.NOTE: "[NOTE]", Level.FAIL: "[FAIL]"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("ids", nargs="*", help="only these data sources")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)  # the findings say it

    failed = 0
    try:
        catalog = DatasetCatalog.from_settings(load_settings())
        templates = [catalog.get(name) for name in args.ids] or catalog.templates
    except (ConfigError, DatasetError) as exc:
        print(f"[FAIL] {exc}")
        return 1
    if not templates:
        print("There is no data source: people analyse the files they upload.")
    personal = {} if not templates else {found.id: found for found in PersonalDataCheck(catalog).result()}
    try:
        for template in templates:
            print(f"\n-- {template.id}: {template.name}")
            for finding in check_dataset(template, catalog.data_source(template.id)):
                failed += finding.level is Level.FAIL
                print(f"{MARKS[finding.level]} {finding.text}")
            found = personal[template.id]
            if found.hidden:
                print(f"[ OK ] hidden, personal data: {', '.join(found.hidden)}")
            for column in found.suspicious:
                print(f"[NOTE] {column.column} looks like personal data ({column.kind}, by its {column.found_in}): put it in "
                      "personal_columns or not_personal_columns")
    finally:
        catalog.close()
    print(f"\n{failed} to repair." if failed else "\nNothing to repair.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
