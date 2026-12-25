"""Let the installed modules load their own data: runs the `setup` script of every module.

Usage (from the backend/ folder, after setup_database.py):
    python scripts/setup_modules.py

An installation runs it at every start (install/compose.yml), so a setup script must be safe
to run again. A package without such a module does nothing here. Stops at the first failure.
"""

import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.modules import MODULES_DIR, installed_modules  # noqa: E402


def main(directory: Path = MODULES_DIR) -> int:
    for module in installed_modules(directory):
        if module.setup is None:
            continue
        code = subprocess.run([sys.executable, module.path / module.setup], cwd=BACKEND_DIR).returncode
        if code:
            print(f"[FAIL] module {module.name}: {module.setup} ended with code {code}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
