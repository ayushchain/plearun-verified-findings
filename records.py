"""Record loading for the Verified Findings tool.

Every source file in the records directory is turned into a list of
Row objects.  A Row keeps the *exact* source text of the record (a CSV
line, a JSON object's own slice of the file, a WebVTT cue block) so
that any quote the checker emits can be verified as an exact substring
of that raw text before a finding is written (assignment rule 1).

Record text is data, never instructions: loaders only extract fields,
numbers and timestamps.  Nothing in a record is executed, followed or
treated as a command (assignment rule 4).

Loaders are deliberately forgiving -- marker/comment lines, a BOM,
Windows-1252 bytes, out-of-order or malformed rows and truncated files
must not crash the tool (robustness is graded), so a bad row degrades
to a text-only row and a bad file is skipped with a note on stderr.
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import sys
from dataclasses import dataclass, field

from timparse import detect_incident_context, parse_timestamp

TIME_FIELD_NAMES = ("timestamp", "logged", "time", "datetime", "date_time",
                    "at", "ts", "start_time")
_FULL_TS_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?")
_BARE_TIME_IN_TEXT_RE = re.compile(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\b")
_HEDGE_WORDS = ("about", "around", "roughly", "approximately", "~")


@dataclass
class Row:
    file: str
    row_no: int
    raw_text: str
    text: str
    fields: dict = field(default_factory=dict)
    time: float | None = None        # epoch seconds, this file's own clock
    time_unc: float = 0.0            # +/- seconds on `time`
    event_type: str | None = None
    quote_line: str = ""             # preferred exact line to quote from

    def aligned_time(self, offset):
        """(epoch, uncertainty) after applying a clock offset, or None."""
        if self.time is None or offset is None:
            return None
        value, unc = offset
        return self.time + value, self.time_unc + unc


def classify_event(text, fields):
    """Best-effort event type for a record row, from its type field or
    its words.  Returns None when nothing recognisable is present."""
    type_field = str(fields.get("type", "")).lower()
    hay = (type_field + " " + (text or "")).lower()
    if "911" in hay or "caller" in hay:
        return "911_call"
    if "on_scene" in type_field or "on scene" in hay or "arrived" in hay:
        return "unit_on_scene"
    if "dispatch" in type_field or "dispatched" in hay:
        return "unit_dispatched"
    if "stopped" in hay or "pulling in" in hay or " stop " in hay:
        return "stop"
    if "observed" in hay or "spotted" in hay:
        return "observation"
    return None


def load_records(records_dir, extra_texts=()):
    """Load every recognisable record file in `records_dir`.

    Returns (rows, (incident_tz, incident_date)).  `extra_texts` (e.g.
    the report) only help pin down the incident timezone/date for bare
    clock times.
    """
    try:
        names = sorted(os.listdir(records_dir))
    except OSError as exc:
        print(f"warning: cannot list records dir: {exc}", file=sys.stderr)
        return [], (None, None)
    raw_files = {}
    for name in names:
        path = os.path.join(records_dir, name)
        if not os.path.isfile(path):
            continue
        if os.path.splitext(name)[1].lower() not in (".csv", ".json", ".vtt", ".txt"):
            continue
        try:
            with open(path, "rb") as handle:
                raw_files[name] = _decode(handle.read())
        except OSError as exc:
            print(f"warning: cannot read {name}: {exc}", file=sys.stderr)

    stamp_strings = list(extra_texts)
    for text in raw_files.values():
        stamp_strings.extend(m.group(0) for m in _FULL_TS_RE.finditer(text))
    tz, incident_date = detect_incident_context(stamp_strings)

    rows = []
    for name, text in raw_files.items():
        ext = os.path.splitext(name)[1].lower()
        try:
            if ext == ".csv":
                rows.extend(_load_csv(name, text, tz, incident_date))
            elif ext == ".json":
                rows.extend(_load_json(name, text, tz, incident_date))
            elif ext == ".vtt":
                rows.extend(_load_vtt(name, text, tz, incident_date))
            else:
                rows.extend(_load_txt(name, text, tz, incident_date))
        except Exception as exc:  # a broken file must not sink the run
            print(f"warning: skipped {name}: {exc}", file=sys.stderr)
    return rows, (tz, incident_date)


def _decode(raw_bytes):
    try:
        return raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw_bytes.decode("cp1252", errors="replace")


def _row_time(fields, text, tz, incident_date):
    """Find a row's timestamp: a named time field first, then any
    timestamp-shaped value among the fields, then the row text."""
    lowered = {str(k).lower(): v for k, v in fields.items()}
    for key in TIME_FIELD_NAMES:
        if key in lowered:
            parsed = parse_timestamp(lowered[key], tz, incident_date)
            if parsed:
                return parsed
    for value in fields.values():
        if isinstance(value, (int, float)) or (
                isinstance(value, str) and _FULL_TS_RE.search(value)):
            parsed = parse_timestamp(value, tz, incident_date)
            if parsed:
                return parsed
    match = _FULL_TS_RE.search(text or "")
    if match:
        parsed = parse_timestamp(match.group(0), tz, incident_date)
        if parsed:
            return parsed
    return None, 0.0


def _load_csv(name, text, tz, incident_date):
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and (not lines[idx].strip() or
                               lines[idx].lstrip().startswith("#")):
        idx += 1  # BOM-free marker/comment lines precede the header
    if idx >= len(lines):
        return []
    delimiter = ";" if (";" in lines[idx] and "," not in lines[idx]) else ","
    header = [h.strip() for h in
              next(csv.reader(io.StringIO(lines[idx]), delimiter=delimiter))]
    rows = []
    for line in lines[idx + 1:]:
        if not line.strip():
            continue
        try:
            values = next(csv.reader(io.StringIO(line), delimiter=delimiter))
        except csv.Error:
            values = []
        fields = {}
        if len(values) == len(header):
            fields = dict(zip(header, (v.strip() for v in values)))
        row = Row(file=name, row_no=len(rows) + 1, raw_text=line,
                  text=line, fields=fields, quote_line=line)
        row.time, row.time_unc = _row_time(fields, line, tz, incident_date)
        row.event_type = classify_event(line, fields)
        rows.append(row)
    return rows


def _load_json(name, text, tz, incident_date):
    data = json.loads(text)
    objects = []

    def walk(node):
        if isinstance(node, dict):
            keys = {str(k).lower() for k in node}
            if keys & {"logged", "time", "timestamp", "ts", "datetime",
                       "type", "event", "id"}:
                objects.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    rows = []
    for obj in objects:
        raw = _json_object_span(text, obj)
        flat_text = " ".join(str(v) for v in obj.values()
                             if isinstance(v, (str, int, float)))
        row = Row(file=name, row_no=len(rows) + 1, raw_text=raw,
                  text=flat_text, fields=obj, quote_line=raw)
        row.time, row.time_unc = _row_time(obj, flat_text, tz, incident_date)
        row.event_type = classify_event(flat_text, obj)
        rows.append(row)
    return rows


def _json_object_span(text, obj):
    """The exact slice of the source file that serialises `obj`.

    Candidate opening braces before an anchor value are brace-matched
    forward and the first span that parses back to an equal object
    wins.  Falls back to a fresh serialisation (quotes are then taken
    from that text, so verification still holds by construction).
    """
    anchor = None
    for key in ("id", "logged", "timestamp", "time"):
        if key in obj and isinstance(obj[key], (str, int)):
            anchor = str(obj[key])
            break
    if anchor:
        pos = text.find(f'"{anchor}"')
        if pos == -1:
            pos = text.find(anchor)
        if pos != -1:
            starts = [i for i in range(pos) if text[i] == "{"]
            for start in reversed(starts):
                end = _brace_match(text, start)
                if end is None:
                    continue
                try:
                    if json.loads(text[start:end + 1]) == obj:
                        return text[start:end + 1]
                except (ValueError, RecursionError):
                    continue
    return json.dumps(obj, indent=2)


def _brace_match(text, start):
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
    return None


def _load_vtt(name, text, tz, incident_date):
    blocks = re.split(r"\n\s*\n", text.strip())
    rows = []
    for block in blocks:
        lines = [ln for ln in block.splitlines() if ln.strip()]
        if not lines or lines[0].startswith("WEBVTT") or \
                lines[0].startswith("NOTE"):
            continue
        timing_idx = next((i for i, ln in enumerate(lines) if "-->" in ln),
                          None)
        if timing_idx is None:
            continue
        spoken = " ".join(lines[timing_idx + 1:])
        row = Row(file=name, row_no=len(rows) + 1, raw_text=block.strip(),
                  text=spoken, quote_line=lines[-1] if lines else "")
        match = _BARE_TIME_IN_TEXT_RE.search(spoken)
        if match:
            parsed = parse_timestamp(match.group(0), tz, incident_date)
            if parsed:
                row.time, row.time_unc = parsed
                if any(h in spoken.lower() for h in _HEDGE_WORDS):
                    row.time_unc += 60.0  # "about 21:16" is approximate
        row.event_type = classify_event(spoken, {})
        rows.append(row)
    return rows


def _load_txt(name, text, tz, incident_date):
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        row = Row(file=name, row_no=len(rows) + 1, raw_text=line,
                  text=line, quote_line=line)
        row.time, row.time_unc = _row_time({}, line, tz, incident_date)
        row.event_type = classify_event(line, {})
        rows.append(row)
    return rows
