# Legislaide

Local tooling for:

- converting municipal code exports into markdown
- extracting structured legal graph data with headless Codex
- building and querying a local graph through `leg`
- parsing bills and generating first-pass conflict memos

## Repository Layout

- `scripts/`
  Project scripts and CLI entrypoints.
- `docs/`
  Method notes, pipeline design docs, and technical assessments.
- `data/raw/municode/`
  Raw municipal code exports used to generate markdown source sections.
- `municipal_code_markdown/`
  Canonical municipal code section markdown used by extraction and graph-building.
- `bills/`
  Downloaded state bill markdown and PDFs.
- `artifacts/`
  Generated extraction, graph, retrieval, and conflict-analysis outputs.
- `leg`
  Thin local wrapper for the Typer CLI.

## Main Workflows

- Build markdown from the raw municode export:
  `python3 scripts/jsonl_to_markdown.py`
- Extract structured section data:
  `python3 scripts/run_codex_section_extraction.py ...`
- Build the sample cluster graph:
  `python3 scripts/build_cluster_graph.py`
- Query the graph:
  `uv run --with-editable . leg graph stats --json`
- Parse a bill into structured provisions:
  `python3 scripts/parse_bill_with_codex.py SB543`
- Retrieve local candidate sections for bill provisions:
  `python3 scripts/retrieve_bill_provisions.py SB543`
- Analyze possible conflicts:
  `python3 scripts/analyze_bill_conflicts_with_codex.py SB543`

## Notes

- `leg` is the stable deterministic interface for headless Codex.
- The municipal markdown corpus remains at the repo root because many scripts assume that location.
- The directories under `artifacts/` are generated outputs, not source data.
