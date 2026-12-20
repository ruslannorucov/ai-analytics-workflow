"""Error messages that users may see, without internal details.

Run errors are stored in the run history, streamed to the browser and printed in
reports, so they must not contain stack traces, exception class names, host
names, file paths or raw provider answers. The rule:

- Errors we wrote ourselves for users (SQL guard refusals, budget limits, quota
  messages, database errors about the query itself) are shown as they are.
- Anything else gets a short message with a reference code. The full error goes
  to the server log with the same code, so it can be found there:

      "The SQL & Data Analysis Agent stopped because of an internal error (ref 3f9a1c2b)."
      server log: ERROR ... [ref 3f9a1c2b] sql_analysis crashed  + traceback
"""

import logging
import secrets


def new_reference() -> str:
    """A short random code that links a user-visible message to its log entry."""
    return secrets.token_hex(4)


def internal_error(logger: logging.Logger, message: str, exc: BaseException, *, log_message: str | None = None) -> str:
    """Log `exc` with a new reference and return `message` plus that reference, for the user.

    `message` must be a complete sentence without details, e.g.
    "The run stopped because of an internal error".
    """
    ref = new_reference()
    logger.error("[ref %s] %s", ref, log_message or message, exc_info=exc)
    return f"{message} (ref {ref})."
