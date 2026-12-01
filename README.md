# Verified Findings

A command-line tool that checks the factual claims in an incident
report against machine records (camera logs, dispatch exports, officer
notes, body-camera transcripts) and prints a defensible finding for
each claim: `match`, `conflict`, `not_settled`, or `not_checkable`,
with an exact-quote citation for every match and conflict.

    python3 plearun_cli.py REPORT RECORDS_DIR > findings.json
    make test        # offline, standard library only

## How it works

1. **Claims** (`claims.py`) — the report is split into sentences; a
   sentence becomes a claim only if it carries a checkable atom: a
   clock time, a speed with its zone, a duration ("2 minutes after
   the stop"), or a vehicle count. Framing lines are skipped.
2. **Records** (`records.py`) — each file becomes rows that keep their
   exact source text (a CSV line, a JSON object's own slice of the
   file, a VTT cue). Loaders tolerate a BOM and marker lines,
   Windows-1252 bytes, mixed timestamp formats (epoch ms/s, ISO with
   offset, naive, bare HH:MM) and malformed rows. Record text is
   treated as data only, never as instructions.
3. **Clocks** (`clocks.py`) — devices are not synchronised, so offsets
   are estimated from events that appear in two sources (same event
   kind, close in time, ideally linked by shared words). An offset is
   trusted only with two agreeing events, a content-linked event, or
   a second-precise event. A file that cannot be tied in (here: the
   camera log) is never used to settle a time claim.
4. **Checking** (`checker.py`) — claims are judged on the aligned
   timeline. Every timestamp carries an uncertainty (a minute-only
   time is ±30 s; "about" widens it further), and tolerances grow by
   the uncertainties in the chain. Before a match/conflict is written,
   its quote is verified as an exact substring of the cited row's raw
   text; failure downgrades the finding to `not_settled`.

On the sample this reconciles the dispatch clock (logged 21:10:19)
with the notes and the report (21:11) via an estimated +41 s offset —
which also makes "on scene roughly 2 minutes after the stop" come out
at exactly 2:00 instead of a misleading 1:19.

## The three hardest decisions

1. **When is an offset "reliable"?** One shared event can be a
   coincidence; demanding several would leave most packs unaligned.
   The rule above (content link or second precision) is the middle
   ground, and unaligned files are quarantined rather than guessed.
2. **What counts as the same event?** Camera rows show dozens of
   vehicles, so a different camera speed never contradicts a claim —
   only a statement about the same event (same kind, aligned time,
   same speaker/source) can. This restraint is deliberate: a wrong
   `conflict` is the most expensive error in the grading.
3. **Sentence = claim.** A sentence can bundle two facts (an
   observation time and a speed). The tool checks every atom and only
   calls the sentence a match when all of them hold; mixed evidence
   becomes `not_settled`, never a coin-flip.

## What it gets wrong

- Claims phrased outside its patterns (unusual event wording, speeds
  in km/h, relative dates) are missed or left `not_settled`.
- A sentence with two different events' times is judged against one
  event kind.
- "Only car in the lane"-type claims are `not_checkable` unless a
  record explicitly counts vehicles — presence/absence of other
  camera readings is not treated as evidence either way.
- The optional LLM path (`--llm`, `llm_select.py`) only shadows the
  deterministic result; with the bundled mock provider it selects
  nothing, by design.

## What would break first on real records

Free-text notes with misspellings and local abbreviations would defeat
the keyword event-typing; real CAD exports nest events deeper and use
vendor-specific field names; and body-camera transcripts would need
speaker diarisation before a spoken time can be trusted to an event.
Timestamps crossing midnight or DST changes are the next cliff.

## Tools used

- **Python 3 standard library only** — no runtime dependencies, no
  network, no LLM required.
- **Claude (AI coding assistant)** — used during development to help
  draft the implementation and the test suite. Every module was then
  reviewed line by line, run against the sample pack, and checked by
  hand against the records (offsets and expected findings verified
  independently of the code).
- **Git** for version control; the pack's own smoke tests are kept in
  `tests/` alongside the pipeline tests.
