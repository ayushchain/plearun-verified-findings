"""Clock offset estimation.

The record clocks are not synchronised and the offsets are not given
(assignment rule 3).  This module estimates each file's offset from
events that appear in more than one source: the same kind of event,
close in raw time, ideally linked by shared words (the caller
"weaving", a unit id, an officer's name).

An offset is only trusted when the evidence is reliable:

  * two or more shared events whose implied offsets agree, or
  * one shared event linked by shared content words, or
  * one shared event where at least one side is known to the second.

Files that cannot be tied to the rest keep offset None -- the checker
then refuses to use their times to settle a claim, exactly as the
assignment requires ("if you cannot estimate an offset reliably, do
not align that device").  The reference frame is the best-connected
file's clock; every other offset is expressed against it.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict

MAX_PAIR_GAP = 600.0        # shared events must start within 10 min
_TOKEN_RE = re.compile(r"[a-z]{4,}")
_STOP_PREFIXES = {"the", "and", "with", "from", "that", "this", "were",
                  "have", "been", "says", "said", "copy", "into"}


def _content_prefixes(text):
    prefixes = set()
    for token in _TOKEN_RE.findall((text or "").lower()):
        prefix = token[:4]
        if prefix not in _STOP_PREFIXES:
            prefixes.add(prefix)
    return prefixes


def estimate_offsets(rows):
    """Return {file_name: (offset_seconds, uncertainty_seconds) | None}."""
    files = sorted({row.file for row in rows})
    events = defaultdict(list)  # (file, event_type) -> [row]
    for row in rows:
        if row.event_type and row.time is not None:
            events[(row.file, row.event_type)].append(row)

    # Pairwise candidate edges between files.
    edges = defaultdict(list)  # (file_a, file_b) -> [(delta, unc, linked)]
    for (file_a, etype), rows_a in events.items():
        for (file_b, etype_b), rows_b in events.items():
            if file_a >= file_b or etype != etype_b:
                continue
            for row_a in rows_a:
                for row_b in rows_b:
                    if abs(row_a.time - row_b.time) > MAX_PAIR_GAP:
                        continue
                    linked = bool(_content_prefixes(row_a.text) &
                                  _content_prefixes(row_b.text))
                    edges[(file_a, file_b)].append(
                        (row_b.time - row_a.time,
                         row_a.time_unc + row_b.time_unc, linked,
                         min(row_a.time_unc, row_b.time_unc)))

    # Keep only reliable edges, summarised as one offset per file pair.
    reliable = defaultdict(dict)  # file -> {other: (delta, unc)}
    for (file_a, file_b), candidates in edges.items():
        linked = [c for c in candidates if c[2]]
        pool = linked if linked else candidates
        deltas = [c[0] for c in pool]
        spread = max(deltas) - min(deltas) if len(deltas) > 1 else 0.0
        is_reliable = (
            (len(pool) >= 2 and spread <= 60.0) or
            (len(pool) == 1 and pool[0][2]) or
            (len(pool) == 1 and pool[0][3] <= 2.0))
        if not is_reliable:
            continue
        # delta = how far file_b's clock reads ahead of file_a's for the
        # same event, so the correction that moves file_b's raw times
        # into file_a's frame is -delta (and +delta the other way).
        delta = statistics.median(deltas)
        unc = statistics.median([c[1] for c in pool]) + spread / 2.0
        reliable[file_a][file_b] = (-delta, unc)
        reliable[file_b][file_a] = (delta, unc)

    if not files:
        return {}
    reference = max(files, key=lambda f: (len(reliable.get(f, {})),
                                          f))
    offsets = {reference: (0.0, 0.0)}
    queue = [reference]
    while queue:
        current = queue.pop(0)
        base_delta, base_unc = offsets[current]
        for other, (delta, unc) in reliable.get(current, {}).items():
            if other in offsets:
                continue
            offsets[other] = (base_delta + delta, base_unc + unc)
            queue.append(other)
    return {name: offsets.get(name) for name in files}
