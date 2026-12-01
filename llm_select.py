"""Optional LLM candidate selection (assignment rule 6).

The LLM path may only *choose among candidate row IDs* that the
deterministic pipeline has already produced for a claim.  It can
never create a finding: the checker's verdicts stand on their own,
and this module's selection is only logged (stderr) for comparison.
Replies are validated against schema.json's contract -- exactly the
keys selected_row_ids / quote / reason, IDs drawn from the candidate
list, reason within 280 characters.  Anything else is discarded.

The bundled provider is the pack's deterministic mock, which selects
nothing; a real provider can be dropped behind the same
complete(prompt, candidate_ids) interface in mock_llm.py.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import mock_llm  # noqa: E402

_EXPECTED_KEYS = {"selected_row_ids", "quote", "reason"}


def choose_among_candidates(claim_text, candidate_rows):
    """Return the provider's chosen row IDs (subset of candidates)."""
    candidate_ids = [f"{row.file}#{row.row_no}" for row in candidate_rows]
    if not candidate_ids:
        return []
    prompt = ("Claim: " + claim_text +
              "\nCandidate rows: " + ", ".join(candidate_ids))
    try:
        reply = mock_llm.complete(prompt, candidate_ids)
        data = json.loads(reply)
    except Exception:
        return []
    if not isinstance(data, dict) or set(data) != _EXPECTED_KEYS:
        return []
    if not isinstance(data["selected_row_ids"], list):
        return []
    if not isinstance(data["reason"], str) or len(data["reason"]) > 280:
        return []
    return [item for item in data["selected_row_ids"]
            if item in candidate_ids]
