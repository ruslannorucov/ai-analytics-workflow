"""Phase 0 smoke test: verify that configuration, database and LLM are reachable.

Usage (from the backend/ folder):
    python scripts/check_connections.py

Reads settings from environment variables, falling back to backend/.env.
Never prints secret values.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
REQUIRED_VARS = ["DATABASE_ADMIN_URL", "GEMINI_API_KEY", "LLM_MODEL"]


def check_config() -> bool:
    missing = [name for name in REQUIRED_VARS if not os.getenv(name)]
    if missing:
        print(f"[FAIL] config: missing variables: {', '.join(missing)}")
        return False
    print("[ OK ] config: all required variables are set")
    return True


def check_database() -> bool:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(os.environ["DATABASE_ADMIN_URL"]).set(drivername="postgresql+psycopg")
    engine = create_engine(url, connect_args={"connect_timeout": 10})
    try:
        with engine.connect() as conn:
            version = conn.execute(text("select version()")).scalar_one()
        print(f"[ OK ] database: connected to {url.host} ({version.split(',')[0]})")
        return True
    except Exception as exc:  # report any driver/network error without secrets
        print(f"[FAIL] database: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return False
    finally:
        engine.dispose()


def check_llm() -> bool:
    from langchain_google_genai import ChatGoogleGenerativeAI

    model = os.environ["LLM_MODEL"]
    try:
        llm = ChatGoogleGenerativeAI(
            model=model,
            api_key=os.environ["GEMINI_API_KEY"],
            max_output_tokens=256,
            timeout=30,
        )
        reply = llm.invoke("Reply with exactly one word: ready")
        text = reply.text.strip()
        if not text:
            print(f"[FAIL] llm: {model} returned an empty reply")
            return False
        tokens = (reply.usage_metadata or {}).get("total_tokens", "?")
        print(f"[ OK ] llm: {model} replied {text!r} ({tokens} tokens)")
        return True
    except Exception as exc:
        print(f"[FAIL] llm: {type(exc).__name__}: {str(exc).splitlines()[0]}")
        return False


def main() -> int:
    load_dotenv(BACKEND_DIR / ".env", override=False)
    if not check_config():
        return 1
    results = [check_database(), check_llm()]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
