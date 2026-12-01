"""Claim checking: compare each claim against the aligned records.

The bias throughout is the assignment's rule 2: a confident wrong
conflict is much worse than "not_settled".  So a claim is only a
`match` when every checkable part of it is supported, only a
`conflict` when a record that is confidently about the same event
decisively disagrees, and `not_checkable` only when no record speaks
to that kind of fact at all.  Everything in between is `not_settled`.

Times are compared on the aligned timeline from clocks.py, with
tolerances widened by every uncertainty in the chain (a minute-only
timestamp, a hedged "about", an estimated clock offset).  Rows whose
file has no reliable offset never settle a time claim.

Before any match/conflict leaves this module, its quote is verified
as an exact substring of the cited row's raw text; a finding that
fails verification is downgraded to not_settled (rule 1).
"""

from __future__ import annotations

import re
from datetime import datetime, time as dt_time

TOL_HEDGED = 90.0        # "about 21:14" allows a wide window
TOL_EXACT = 45.0
CONFLICT_MARGIN = 60.0   # beyond tolerance + uncertainties + this = decisive
DUR_TOL_HEDGED = 60.0
DUR_TOL_EXACT = 30.0
EVENT_WINDOW = 2 * 3600.0  # same event must live within +/-2 h

_SPEED_PAIR_RE = re.compile(r"\b(\d{1,3})\s+in\s+a\s+(\d{1,3})\b")
_COUNT_NUM_RE = re.compile(r"\b(\d{1,2})\s+(?:cars|vehicles)\b", re.IGNORECASE)
_COUNT_ONLY_RE = re.compile(r"\bonly\s+(?:car|vehicle)\b", re.IGNORECASE)
_COUNT_MORE_RE = re.compile(
    r"\b(?:another|second|other)\s+(?:car|vehicle)s?\b", re.IGNORECASE)
_JSON_TIME_FRAGMENT_RE = re.compile(
    r'"(?:logged|timestamp|time|at)"\s*:\s*(?:"[^"]*"|[-\d.]+)')
_JSON_ID_FRAGMENT_RE = re.compile(r'"id"\s*:\s*"[^"]*"')


# ---------------------------------------------------------------- quotes

def quote_for(row):
    """An exact substring of the row's raw text that carries the fact."""
    if row.file.lower().endswith(".json"):
        match = _JSON_ID_FRAGMENT_RE.search(row.raw_text)
        if match:
            return match.group(0)
        return row.raw_text[:120]
    return row.quote_line or row.raw_text


def quote_for_time(row):
    if row.file.lower().endswith(".json"):
        match = _JSON_TIME_FRAGMENT_RE.search(row.raw_text)
        if match:
            return match.group(0)
    return quote_for(row)


# ---------------------------------------------------------------- helpers

def _claim_time_epoch(claim_time, tz, incident_date):
    if tz is None or incident_date is None:
        return None
    hour, minute, second = claim_time
    moment = datetime.combine(incident_date,
                              dt_time(hour, minute, second or 0), tzinfo=tz)
    return moment.timestamp(), (1.0 if second is not None else 30.0)


def _aligned_candidates(rows, offsets, event_type):
    out = []
    for row in rows:
        if row.event_type != event_type or row.time is None:
            continue
        aligned = row.aligned_time(offsets.get(row.file))
        if aligned:
            out.append((row, aligned[0], aligned[1]))
    return out


def _row_speed_zone(row):
    speed = zone = None
    for key, value in row.fields.items():
        lowered = str(key).lower()
        try:
            number = int(float(str(value).strip()))
        except (TypeError, ValueError):
            continue
        if "speed" in lowered:
            speed = number
        elif "zone" in lowered:
            zone = number
    return speed, zone


def _text_speed_pairs(row):
    return [(int(s), int(z)) for s, z in _SPEED_PAIR_RE.findall(row.text)]


# ---------------------------------------------------------------- verdicts
# A verdict is (kind, priority, row, quote) with kind in
# "support" | "conflict" | "unknown" | "nocand".

def _count_verdict(claim, rows):
    evidence = []  # (count_or_None_for_more, row)
    for row in rows:
        text = row.text or ""
        if _COUNT_ONLY_RE.search(text):
            evidence.append((1, row))
        elif _COUNT_MORE_RE.search(text):
            evidence.append((2, row))
        else:
            match = _COUNT_NUM_RE.search(text)
            if match:
                evidence.append((int(match.group(1)), row))
    if not evidence:
        return ("nocand", 4, None, None)
    wanted = 1 if claim.only_vehicle else claim.vehicle_count
    for count, row in evidence:
        if count == wanted:
            return ("support", 4, row, quote_for(row))
    count, row = evidence[0]
    return ("conflict", 4, row, quote_for(row))


def _speed_verdict(claim, speed, zone, rows):
    structured_hit = None
    any_speed_info = False
    for row in rows:
        pairs = _text_speed_pairs(row)
        if pairs:
            any_speed_info = True
            if any(s == speed and (zone is None or z == zone)
                   for s, z in pairs):
                return ("support", 0, row, quote_for(row))
        row_speed, row_zone = _row_speed_zone(row)
        if row_speed is not None:
            any_speed_info = True
            if row_speed == speed and (zone is None or row_zone == zone):
                structured_hit = structured_hit or row
    if structured_hit is not None:
        return ("support", 3, structured_hit, quote_for(structured_hit))
    # A different speed stated for the very event the claim describes
    # (e.g. the officer's own transcript line) is a real conflict;
    # unrelated camera readings are not -- many vehicles pass a camera.
    if claim.event_type:
        for row in rows:
            if row.event_type != claim.event_type:
                continue
            pairs = _text_speed_pairs(row)
            if pairs and not any(s == speed for s, _ in pairs):
                return ("conflict", 0, row, quote_for(row))
    return ("unknown" if any_speed_info else "nocand", 3, None, None)


def _time_verdict(claim, claim_time, rows, offsets, tz, incident_date):
    parsed = _claim_time_epoch(claim_time, tz, incident_date)
    if parsed is None or claim.event_type is None:
        return ("unknown", 2, None, None)
    epoch, claim_unc = parsed
    tol = TOL_HEDGED if claim.hedged else TOL_EXACT
    candidates = [(row, at, au) for row, at, au in
                  _aligned_candidates(rows, offsets, claim.event_type)
                  if abs(at - epoch) <= EVENT_WINDOW]
    if not candidates:
        any_exist = any(row.event_type == claim.event_type for row in rows)
        return ("unknown" if any_exist else "nocand", 2, None, None)
    row, at, au = min(candidates, key=lambda c: (abs(c[1] - epoch), c[2]))
    delta = abs(at - epoch)
    limit = tol + au + claim_unc
    if delta <= limit:
        return ("support", 2, row, quote_for_time(row))
    if delta > limit + CONFLICT_MARGIN:
        return ("conflict", 2, row, quote_for_time(row))
    return ("unknown", 2, None, None)


def _best_event_time(rows, offsets, event_type):
    candidates = _aligned_candidates(rows, offsets, event_type)
    if not candidates:
        return None
    return min(candidates, key=lambda c: (c[2], c[1]))


def _duration_verdict(claim, minutes, anchor_type, rows, offsets):
    if claim.event_type is None:
        return ("unknown", 1, None, None)
    event = _best_event_time(rows, offsets, claim.event_type)
    anchor = _best_event_time(rows, offsets, anchor_type)
    if event is None or anchor is None:
        any_exist = any(row.event_type in (claim.event_type, anchor_type)
                        for row in rows)
        return ("unknown" if any_exist else "nocand", 1, None, None)
    gap = event[1] - anchor[1]
    claimed = minutes * 60.0
    tol = DUR_TOL_HEDGED if claim.hedged else DUR_TOL_EXACT
    limit = tol + event[2] + anchor[2]
    row = event[0]
    if abs(gap - claimed) <= limit:
        return ("support", 1, row, quote_for_time(row))
    if abs(gap - claimed) > limit + CONFLICT_MARGIN:
        return ("conflict", 1, row, quote_for_time(row))
    return ("unknown", 1, None, None)


# ---------------------------------------------------------------- combine

def evaluate_claim(claim, rows, offsets, tz, incident_date):
    """Return the output dict for one claim."""
    verdicts = []
    if claim.only_vehicle or claim.vehicle_count is not None:
        verdict = _count_verdict(claim, rows)
        if verdict[0] == "nocand":
            return {"claim": claim.text, "finding": "not_checkable"}
        verdicts.append(verdict)
    for speed, zone in claim.speeds:
        verdicts.append(_speed_verdict(claim, speed, zone, rows))
    for claim_time in claim.times:
        verdicts.append(_time_verdict(claim, claim_time, rows, offsets,
                                      tz, incident_date))
    for minutes, anchor in claim.durations:
        verdicts.append(_duration_verdict(claim, minutes, anchor, rows,
                                          offsets))

    supports = [v for v in verdicts if v[0] == "support"]
    conflicts = [v for v in verdicts if v[0] == "conflict"]
    unknowns = [v for v in verdicts if v[0] == "unknown"]

    if conflicts and not supports:
        return _emit(claim, "conflict", conflicts[0])
    if conflicts and supports:
        # Evidence points both ways; a split claim is not settled,
        # and calling it a conflict risks the worst-scored error.
        return {"claim": claim.text, "finding": "not_settled"}
    if supports and not unknowns:
        best = min(supports, key=lambda v: v[1])
        return _emit(claim, "match", best)
    if supports and unknowns:
        return {"claim": claim.text, "finding": "not_settled"}
    if verdicts and all(v[0] == "nocand" for v in verdicts):
        return {"claim": claim.text, "finding": "not_checkable"}
    return {"claim": claim.text, "finding": "not_settled"}


def _emit(claim, finding, verdict):
    _, _, row, quote = verdict
    if row is None or not quote or quote not in row.raw_text:
        # Rule 1: an unverifiable citation downgrades the finding.
        return {"claim": claim.text, "finding": "not_settled"}
    return {"claim": claim.text, "finding": finding,
            "cite": {"file": row.file, "row": row.row_no}, "quote": quote}
