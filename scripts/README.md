# Scripts

## Core Interfaces

- `leg_cli.py`
  Typer CLI behind `leg`.
- `query_graph.py`
  Deterministic graph loading, traversal, and lexical search helpers.

## Graph Generation

- `jsonl_to_markdown.py`
  Converts the raw municode JSONL export into markdown files with frontmatter.
- `run_codex_section_extraction.py`
  Runs headless Codex against municipal sections and validates structured extraction.
- `build_cluster_graph.py`
  Builds the current sample graph artifacts from extracted sections.
- `inspect_sample_graph.py`
  Summarizes graph quality and unresolved references.

## Bill Analysis

- `fetch_bills.py`
  Downloads bill markdown and PDFs.
- `parse_bill_with_codex.py`
  Parses bill sections into structured provision records.
- `retrieve_bill_provisions.py`
  Retrieves likely municipal-code matches for parsed bill provisions.
- `analyze_bill_conflicts_with_codex.py`
  Produces first-pass structured conflict memos from bill provisions plus retrieved local sections.
