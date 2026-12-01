"""Timestamp parsing for the Verified Findings tool.

Every timestamp found in a record is normalised to (epoch_seconds,
uncertainty_seconds).  Uncertainty matters as much as the value itself:
a time written as "21:11" only pins the event to a one-minute window,
so it carries +/-30 s of uncertainty, while an epoch-millisecond value
carries almost none.  Findings are only as strong as the weakest clock
in the comparison, and the checker widens its tolerances by these
uncertainties instead of pretending every time is exact.

Supported shapes (the pack's formats, plus close relatives):
  * epoch seconds / milliseconds, as numbers or numeric strings
  * ISO 8601 with an offset ("2026-03-02T21:17:19-05:00", "...Z")
  * naive local datetimes ("2026-03-02 21:10:19")
  * bare clock times ("21:11", "21:11:05") -- combined with the
    incident date and interpreted in the incident timezone.

Naive values are read in the incident timezone: the UTC offset that
appears most often among the offset-carrying timestamps in the same
records directory (UTC when there are none).
"""

from __future__ import annotations

import re
from datetime import datetime, time, timedelta, timezone

EPOCH_MS_MIN = 10**11  # 13-digit values are milliseconds
EPOCH_S_MIN = 10**8    # 10-digit values are seconds

_BARE_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
_NUMERIC_RE = re.compile(r"^\d{10,}$")


def parse_timestamp(value, incident_tz, incident_date):
    """Return (epoch_seconds, uncertainty_seconds) or None.

    `value` may be an int/float (epoch) or a string in any supported
    shape.  `incident_tz` is a datetime.timezone used for naive values;
    `incident_date` is a datetime.date used for bare clock times.
    """
    if value is None:
        return None
    if isinstance(value, bool):  # bool is an int subclass; never a time
        return None
    if isinstance(value, (int, float)):
        return _from_epoch_number(float(value))
    text = str(value).strip()
    if not text:
        return None
    if _NUMERIC_RE.match(text):
        return _from_epoch_number(float(text))

    bare = _BARE_TIME_RE.match(text)
    if bare and incident_date is not None:
        hour, minute = int(bare.group(1)), int(bare.group(2))
        second = int(bare.group(3)) if bare.group(3) else 0
        if hour > 23 or minute > 59 or second > 59:
            return None
        dt = datetime.combine(incident_date, time(hour, minute, second),
                              tzinfo=incident_tz)
        uncertainty = 1.0 if bare.group(3) else 30.0
        return dt.timestamp(), uncertainty

    iso_text = text.replace("Z", "+00:00") if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=incident_tz)
    # A datetime written without seconds ("2026-03-02 21:10") is only
    # known to the minute; with seconds it is known to the second.
    uncertainty = 30.0 if _lacks_seconds(text) else 1.0
    return dt.timestamp(), uncertainty


def _from_epoch_number(number):
    if number >= EPOCH_MS_MIN:
        return number / 1000.0, 1.0
    if number >= EPOCH_S_MIN:
        return number, 1.0
    return None


def _lacks_seconds(text):
    # "21:10" or "2026-03-02T21:10+05:00": only one colon inside the
    # time portion.  Count colons after the date part.
    time_part = re.split(r"[T ]", text, maxsplit=1)
    tail = time_part[1] if len(time_part) > 1 else text
    tail = re.split(r"[+-]", tail)[0]
    return tail.count(":") < 2


def detect_incident_context(texts):
    """Pick (incident_tz, incident_date) from raw timestamp strings.

    The timezone is the most common UTC offset among offset-carrying
    timestamps; the date is the most common calendar date among full
    timestamps.  Falls back to UTC and None.
    """
    offsets = {}
    dates = {}
    for text in texts:
        if not isinstance(text, str):
            continue
        candidate = text.strip().replace("Z", "+00:00") if text.strip().endswith("Z") else text.strip()
        try:
            dt = datetime.fromisoformat(candidate)
        except ValueError:
            continue
        if dt.tzinfo is not None:
            off = dt.utcoffset() or timedelta(0)
            offsets[off] = offsets.get(off, 0) + 1
        dates[dt.date()] = dates.get(dt.date(), 0) + 1
    tz = timezone(max(offsets, key=offsets.get)) if offsets else timezone.utc
    date = max(dates, key=dates.get) if dates else None
    if date is None:
        # Sparse packs may carry the incident date on its own (a report
        # header line) with only bare clock times elsewhere.
        bare_dates = {}
        for text in texts:
            if not isinstance(text, str):
                continue
            for match in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text):
                try:
                    found = datetime(int(match.group(1)), int(match.group(2)),
                                     int(match.group(3))).date()
                except ValueError:
                    continue
                bare_dates[found] = bare_dates.get(found, 0) + 1
        if bare_dates:
            date = max(bare_dates, key=bare_dates.get)
    return tz, date
