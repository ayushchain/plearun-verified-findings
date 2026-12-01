"""Verified Findings -- check an incident report's factual claims
against machine records and print a finding for each claim.

Usage:
    python3 plearun_cli.py REPORT RECORDS_DIR [--llm] > findings.json

Pipeline: parse the report into claims (claims.py), load every record
file into rows with their exact source text (records.py), estimate
each file's clock offset from events shared between sources
(clocks.py), then judge every claim on the aligned timeline with
verified exact-quote citations (checker.py).  Fully offline, standard
library only.  --llm additionally runs the guarded candidate-selection
path (llm_select.py); it can never create a finding.
"""

import json
import sys

from checker import evaluate_claim
from claims import extract_claims
from clocks import estimate_offsets
from records import load_records


def _read_text(path):
    with open(path, "rb") as handle:
        raw = handle.read()
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def main(argv):
    positional = [a for a in argv[1:] if not a.startswith("--")]
    use_llm = "--llm" in argv
    if len(positional) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    report_path, records_dir = positional
    try:
        report_text = _read_text(report_path)
    except OSError as exc:
        print(f"error: cannot read report: {exc}", file=sys.stderr)
        return 2

    claims = extract_claims(report_text)
    rows, (tz, incident_date) = load_records(
        records_dir, extra_texts=[report_text])
    offsets = estimate_offsets(rows)

    if use_llm:
        from llm_select import choose_among_candidates
        for claim in claims:
            candidates = [row for row in rows
                          if claim.event_type and
                          row.event_type == claim.event_type]
            chosen = choose_among_candidates(claim.text, candidates)
            print(f"llm shadow selection for claim "
                  f"{claim.text[:40]!r}: {chosen}", file=sys.stderr)

    findings = [evaluate_claim(claim, rows, offsets, tz, incident_date)
                for claim in claims]
    json.dump({"findings": findings}, sys.stdout, indent=2,
              ensure_ascii=False)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
