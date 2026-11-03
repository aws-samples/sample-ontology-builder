"""Conservative names for row maintenance clocks, never implicit business-event dates."""

import re

_AUDIT = re.compile(
    r"(?:^|_)(?:last_?)?(?:update[sd]?|modif(?:y|ied)|mod|upd|change[sd]?|chg"
    r"|load(?:ed)?|etl|ingest(?:ed|ion)?)"
    r"_?(?:at|on|dt|dttm|date|datetime|time|ts|tm|timestamp|ymd|ymdhms)?$"
)


def audit_time(name: str) -> bool:
    """Creation can be a business event; only maintenance/load names are excluded."""
    snake = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()
    return bool(_AUDIT.search(snake))
