"""Where the users are, and what day it is there: relative dates ("어제") are their days."""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

# Relative dates ("어제") are the users' days.
LOCAL_ZONE = ZoneInfo("Asia/Seoul")


def now() -> datetime:
    """Now: the clock a question, its newest data and its day read (a test sets it)."""
    return datetime.now(UTC)


def today_here() -> date:
    """Today where the users are, by the clock every question reads (`now`)."""
    return now().astimezone(LOCAL_ZONE).date()
