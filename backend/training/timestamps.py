import re
from datetime import datetime, timezone
from typing import Annotated

from pydantic import BeforeValidator


_RFC3339 = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?"
    r"(?:[Zz]|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def parse_rfc3339(value: object) -> datetime:
    if not isinstance(value, str) or not _RFC3339.fullmatch(value):
        raise ValueError("Укажите дату и время со смещением")
    try:
        return datetime.fromisoformat(value.upper()).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise ValueError("Укажите корректные дату и время") from error


Rfc3339Datetime = Annotated[datetime, BeforeValidator(parse_rfc3339)]
