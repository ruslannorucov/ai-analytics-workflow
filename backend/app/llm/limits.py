"""Why a provider refused a call for now, and when trying again makes sense.

Google answers 429 for two very different situations, and only the details tell
them apart (google.rpc.QuotaFailure and RetryInfo, part of the error text):

    quotaId "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", retryDelay "37s"
        -> too fast: wait 37 seconds
    quotaId "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        -> the day's quota is used up: it resets at midnight Pacific time
           (the retryDelay is ignored here: it was seen both right and as "1s")

Some 429 answers have no details at all; then the message does not guess.
"""

import datetime as dt
import re
from dataclasses import dataclass
from enum import StrEnum
from zoneinfo import ZoneInfo

QUOTA_TIMEZONE = ZoneInfo("America/Los_Angeles")  # Gemini's daily quotas reset at midnight there

_QUOTA_ID = re.compile(r"""["']quotaId["']\s*:\s*["']([^"']+)["']""")
_RETRY_DELAY = re.compile(r"""["']retryDelay["']\s*:\s*["'](\d+(?:\.\d+)?)s["']""")


class LimitKind(StrEnum):
    """In the order in which a model is usually free again."""

    PER_MINUTE = "per_minute"
    OVERLOADED = "overloaded"  # 503
    QUOTA = "quota"  # 429 without details
    PER_DAY = "per_day"


@dataclass(frozen=True)
class ProviderLimit:
    kind: LimitKind
    retry_at: dt.datetime | None = None  # when a new try makes sense; None when the provider did not say
    free_tier: bool = False

    @property
    def reason(self) -> str:
        """For the log of a run: "<model> is <reason>"."""
        return {
            LimitKind.PER_MINUTE: "at its limit per minute (429)",
            LimitKind.PER_DAY: "out of its daily quota (429)",
            LimitKind.QUOTA: "out of quota or rate limited (429)",
            LimitKind.OVERLOADED: "overloaded (503)",
        }[self.kind]

    @property
    def order(self) -> tuple:
        """Sorts limits by how soon the model is free again."""
        return list(LimitKind).index(self.kind), self.retry_at or dt.datetime.max.replace(tzinfo=dt.UTC)

    def message(self, model: str, now: dt.datetime | None = None) -> str:
        """For the user. The reset time is in UTC; the browser shows it in the reader's time zone."""
        if self.kind is LimitKind.PER_DAY:
            quota = "daily free quota" if self.free_tier else "daily quota"
            return f"{model}: the {quota} is used up (429). It resets at {self.retry_at:%Y-%m-%d %H:%M} UTC."
        if self.kind is LimitKind.PER_MINUTE:
            seconds = max(1, round((self.retry_at - (now or _now())).total_seconds()))
            return f"{model}: too many requests in one minute (429). Try again in {seconds} seconds."
        if self.kind is LimitKind.OVERLOADED:
            return f"{model}: the provider is overloaded (503). Try again in a few minutes."
        return f"{model}: the provider's quota or rate limit is reached (429). Try again later or use another model."


def provider_limit(exc: Exception, now: dt.datetime | None = None) -> ProviderLimit | None:
    """The limit behind a provider error, or None when the error is something else."""
    now = now or _now()
    text = f" {exc}"
    if "RESOURCE_EXHAUSTED" in text or " 429" in text:
        quotas = _QUOTA_ID.findall(text)
        free = any("FreeTier" in quota for quota in quotas)
        if any("PerDay" in quota for quota in quotas):  # both limits can be named: the day decides
            return ProviderLimit(LimitKind.PER_DAY, next_daily_reset(now), free)
        if any("PerMinute" in quota for quota in quotas):
            delay = _RETRY_DELAY.search(text)
            seconds = float(delay.group(1)) if delay else 60
            return ProviderLimit(LimitKind.PER_MINUTE, now + dt.timedelta(seconds=seconds), free)
        return ProviderLimit(LimitKind.QUOTA)
    if "UNAVAILABLE" in text or " 503" in text:
        return ProviderLimit(LimitKind.OVERLOADED)
    return None


def next_daily_reset(now: dt.datetime) -> dt.datetime:
    """The next midnight Pacific time, in UTC (08:00 UTC in winter, 07:00 in summer)."""
    tomorrow = now.astimezone(QUOTA_TIMEZONE).date() + dt.timedelta(days=1)
    return dt.datetime.combine(tomorrow, dt.time(), QUOTA_TIMEZONE).astimezone(dt.UTC)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
