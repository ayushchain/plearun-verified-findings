"""Claim extraction: turn the report's prose into checkable claims.

A sentence becomes a claim only when it carries at least one checkable
atom:

  * a clock time ("logged at 21:11", "stopped around 21:16")
  * a speed, with its posted zone when stated ("58 mph in a posted 45 zone")
  * a duration tied to another event ("2 minutes after the stop")
  * a vehicle count / uniqueness statement ("the only car in the lane")

Framing lines (case headers, dates, scene-setting) carry no atom and
are skipped -- reporting them as findings would only dilute the
result.  The claim text kept for the output is the sentence exactly as
written in the report.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?\b")
_SPEED_RE = re.compile(r"\b(\d{1,3})\s*mph\b", re.IGNORECASE)
_ZONE_RE = re.compile(r"\b(?:posted\s+)?(\d{1,3})\s*(?:mph\s+)?zone\b",
                      re.IGNORECASE)
_DURATION_RE = re.compile(
    r"\b(\d{1,3})\s*minutes?\s+after\s+(?:the\s+)?([a-z]+)", re.IGNORECASE)
_ONLY_RE = re.compile(r"\bonly\s+(?:car|vehicle|automobile)\b", re.IGNORECASE)
_COUNT_RE = re.compile(r"\b(\d{1,2})\s+(?:cars|vehicles)\b", re.IGNORECASE)
_HEDGE_RE = re.compile(r"\b(about|around|roughly|approximately)\b|~",
                       re.IGNORECASE)

_EVENT_KEYWORDS = (
    ("911_call", (("911", "call"), ("call", "logged"), ("call", "received"))),
    ("unit_on_scene", (("on scene",), ("on-scene",), ("arrived",))),
    ("unit_dispatched", (("dispatched",), ("dispatch sent",))),
    ("stop", (("stop",), ("pulled in",), ("pulled into",))),
    ("observation", (("observed",), ("spotted",), ("first seen",))),
)


@dataclass
class Claim:
    text: str
    times: list = field(default_factory=list)      # (hour, minute, second|None)
    speeds: list = field(default_factory=list)     # (speed, zone|None)
    durations: list = field(default_factory=list)  # (minutes, anchor_event)
    only_vehicle: bool = False
    vehicle_count: int | None = None
    hedged: bool = False
    event_type: str | None = None

    def has_atoms(self):
        return bool(self.times or self.speeds or self.durations or
                    self.only_vehicle or self.vehicle_count is not None)


def split_sentences(report_text):
    """Split the report into sentences, keeping each exactly as written
    (minus surrounding whitespace).  Newlines end sentences too, which
    keeps one-claim-per-line reports intact."""
    sentences = []
    for line in report_text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", line)
        sentences.extend(p.strip() for p in parts if p.strip())
    return sentences


def extract_claims(report_text):
    claims = []
    for sentence in split_sentences(report_text):
        claim = _parse_sentence(sentence)
        if claim.has_atoms():
            claims.append(claim)
    return claims


def _parse_sentence(sentence):
    claim = Claim(text=sentence)
    claim.hedged = bool(_HEDGE_RE.search(sentence))
    for match in _TIME_RE.finditer(sentence):
        claim.times.append((int(match.group(1)), int(match.group(2)),
                            int(match.group(3)) if match.group(3) else None))
    zone_match = _ZONE_RE.search(sentence)
    zone = int(zone_match.group(1)) if zone_match else None
    for match in _SPEED_RE.finditer(sentence):
        claim.speeds.append((int(match.group(1)), zone))
    for match in _DURATION_RE.finditer(sentence):
        anchor_word = match.group(2).lower()
        anchor = _event_for_word(anchor_word)
        if anchor:
            claim.durations.append((int(match.group(1)), anchor))
    if _ONLY_RE.search(sentence):
        claim.only_vehicle = True
    count_match = _COUNT_RE.search(sentence)
    if count_match:
        claim.vehicle_count = int(count_match.group(1))
    claim.event_type = _sentence_event(sentence)
    return claim


def _event_for_word(word):
    mapping = {"stop": "stop", "stopped": "stop", "call": "911_call",
               "arrival": "unit_on_scene", "scene": "unit_on_scene",
               "dispatch": "unit_dispatched", "observation": "observation"}
    return mapping.get(word)


def _sentence_event(sentence):
    lowered = sentence.lower()
    for event_type, groups in _EVENT_KEYWORDS:
        if any(all(keyword in lowered for keyword in group)
               for group in groups):
            return event_type
    return None
