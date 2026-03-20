#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any


RISK_ORDER = {"high": 0, "medium": 1, "low": 2, "unclear": 3}
RELATIONSHIP_ORDER = {
    "conflict": 0,
    "potential_conflict": 1,
    "more_restrictive_local_rule": 2,
    "less_restrictive_local_rule": 3,
    "consistent": 4,
    "irrelevant": 5,
    "unclear": 6,
}
RISK_COLORS = {
    "high": "RiskHigh",
    "medium": "RiskMedium",
    "low": "RiskLow",
    "unclear": "RiskUnclear",
}
RELATIONSHIP_COLORS = {
    "conflict": "RiskHigh",
    "potential_conflict": "RiskMedium",
    "more_restrictive_local_rule": "RiskMedium",
    "less_restrictive_local_rule": "RiskLow",
    "consistent": "RiskLow",
    "irrelevant": "RiskUnclear",
    "unclear": "RiskUnclear",
}


@dataclass
class ProvisionSummary:
    chunk_id: str
    section_label: str
    risk: str
    reason: str
    findings: list[dict[str, Any]]


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def normalize_bill_id(bill: str) -> str:
    return bill.strip().lower()


def clean_snippet(snippet: str) -> str:
    return snippet.strip().strip('"').strip()


def escape_tex(value: str) -> str:
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(ch, ch) for ch in value)


def build_section_lookup(retrieval_records: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    lookup: dict[str, dict[str, str]] = {}
    for record in retrieval_records:
        for candidate in record.get("candidates", []):
            section_id = candidate["section_id"]
            lookup.setdefault(
                section_id,
                {
                    "title": candidate.get("title") or section_id,
                    "subtitle": candidate.get("subtitle") or "",
                    "path": candidate.get("path") or "",
                },
            )
    return lookup


def summarize_conflicts(
    conflict_records: list[dict[str, Any]],
    section_lookup: dict[str, dict[str, str]],
) -> list[ProvisionSummary]:
    summaries: list[ProvisionSummary] = []
    for record in conflict_records:
        analysis = record["analysis"]
        provision = analysis["provision_assessment"]
        findings: list[dict[str, Any]] = []
        for item in analysis["section_assessments"]:
            if item["relationship"] in {"consistent", "irrelevant"}:
                continue
            section_meta = section_lookup.get(item["section_id"], {})
            findings.append(
                {
                    "section_id": item["section_id"],
                    "title": section_meta.get("title", item["section_id"]),
                    "subtitle": section_meta.get("subtitle", ""),
                    "path": section_meta.get("path", ""),
                    "relationship": item["relationship"],
                    "confidence": item["confidence"],
                    "reason": item["reason"],
                    "bill_evidence": [clean_snippet(s) for s in item.get("bill_evidence", []) if clean_snippet(s)],
                    "local_evidence": [clean_snippet(s) for s in item.get("local_evidence", []) if clean_snippet(s)],
                }
            )
        findings.sort(
            key=lambda item: (
                RELATIONSHIP_ORDER.get(item["relationship"], 99),
                item["section_id"],
            )
        )
        summaries.append(
            ProvisionSummary(
                chunk_id=record["chunk_id"],
                section_label=record["section_label"],
                risk=provision["overall_conflict_risk"],
                reason=provision["reason"],
                findings=findings,
            )
        )
    summaries.sort(key=lambda item: (RISK_ORDER.get(item.risk, 99), item.section_label))
    return summaries


def relationship_badge(relationship: str) -> str:
    color = RELATIONSHIP_COLORS.get(relationship, "RiskUnclear")
    label = escape_tex(relationship.replace("_", " "))
    return rf"\badge{{{color}}}{{{label}}}"


def risk_badge(risk: str) -> str:
    color = RISK_COLORS.get(risk, "RiskUnclear")
    return rf"\badge{{{color}}}{{{escape_tex(risk)}}}"


def format_itemize(items: list[str]) -> str:
    if not items:
        return "\\emph{No evidence snippets captured.}\n"
    lines = ["\\begin{itemize}"]
    for item in items[:4]:
        lines.append(f"\\item {escape_tex(item)}")
    lines.append("\\end{itemize}")
    return "\n".join(lines) + "\n"


def format_finding(summary: ProvisionSummary, finding: dict[str, Any]) -> str:
    parts: list[str] = []
    heading = (
        f"{escape_tex(finding['title'])} "
        f"{relationship_badge(finding['relationship'])} "
        f"\\textit{{{escape_tex(finding['confidence'])} confidence}}"
    )
    parts.append(rf"\subsubsection{{{heading}}}")
    parts.append(r"\begin{tabularx}{\textwidth}{@{}lX@{}}")
    parts.append(r"\toprule")
    parts.append(r"Field & Detail \\")
    parts.append(r"\midrule")
    parts.append(rf"Node ID & \texttt{{{escape_tex(finding['section_id'])}}} \\")
    if finding["subtitle"]:
        parts.append(rf"Subtitle & {escape_tex(finding['subtitle'])} \\")
    parts.append(rf"Reason & {escape_tex(finding['reason'])} \\")
    parts.append(r"\bottomrule")
    parts.append(r"\end{tabularx}")
    parts.append(r"\paragraph{Bill Evidence}")
    parts.append(format_itemize(finding["bill_evidence"]))
    parts.append(r"\paragraph{Local Evidence}")
    parts.append(format_itemize(finding["local_evidence"]))
    return "\n".join(parts)


def render_latex(bill_id: str, summaries: list[ProvisionSummary]) -> str:
    risk_counts = Counter(summary.risk for summary in summaries)
    relationship_counts = Counter(
        finding["relationship"] for summary in summaries for finding in summary.findings
    )
    top_findings: list[tuple[ProvisionSummary, dict[str, Any]]] = []
    for summary in summaries:
        for finding in summary.findings:
            if finding["relationship"] in {"conflict", "potential_conflict"}:
                top_findings.append((summary, finding))
    top_findings.sort(
        key=lambda item: (
            RELATIONSHIP_ORDER.get(item[1]["relationship"], 99),
            RISK_ORDER.get(item[0].risk, 99),
            item[0].section_label,
        )
    )

    high_priority_items = []
    for summary, finding in top_findings[:8]:
        high_priority_items.append(
            "\n".join(
                [
                    rf"\item \textbf{{{escape_tex(summary.section_label)}}} "
                    rf"({risk_badge(summary.risk)}) "
                    rf"vs. \textbf{{{escape_tex(finding['title'])}}} "
                    rf"{relationship_badge(finding['relationship'])}",
                    rf"\begin{{itemize}}",
                    rf"\item {escape_tex(finding['reason'])}",
                    rf"\item \texttt{{{escape_tex(finding['section_id'])}}}",
                    r"\end{itemize}",
                ]
            )
        )

    grouped = {"high": [], "medium": [], "low": [], "unclear": []}
    for summary in summaries:
        grouped.setdefault(summary.risk, []).append(summary)

    parts: list[str] = []
    parts.append(r"\documentclass[11pt]{article}")
    parts.append(r"\usepackage[margin=1in]{geometry}")
    parts.append(r"\usepackage{fontspec}")
    parts.append(r"\usepackage[dvipsnames,table]{xcolor}")
    parts.append(r"\usepackage{hyperref}")
    parts.append(r"\usepackage{booktabs}")
    parts.append(r"\usepackage{tabularx}")
    parts.append(r"\usepackage{longtable}")
    parts.append(r"\usepackage{array}")
    parts.append(r"\usepackage{fancyhdr}")
    parts.append(r"\setmainfont{Times New Roman}")
    parts.append(r"\setsansfont{Helvetica}")
    parts.append(r"\setmonofont{Menlo}")
    parts.append(r"\definecolor{Ink}{HTML}{0F172A}")
    parts.append(r"\definecolor{Muted}{HTML}{475569}")
    parts.append(r"\definecolor{Line}{HTML}{CBD5E1}")
    parts.append(r"\definecolor{RiskHigh}{HTML}{B91C1C}")
    parts.append(r"\definecolor{RiskMedium}{HTML}{B45309}")
    parts.append(r"\definecolor{RiskLow}{HTML}{166534}")
    parts.append(r"\definecolor{RiskUnclear}{HTML}{475569}")
    parts.append(r"\hypersetup{colorlinks=true,linkcolor=MidnightBlue,urlcolor=MidnightBlue,pdftitle={" + escape_tex(bill_id.upper()) + r" Conflict Report}}")
    parts.append(r"\pagestyle{fancy}")
    parts.append(r"\fancyhf{}")
    parts.append(r"\fancyhead[L]{\textsf{" + escape_tex(bill_id.upper()) + r" Conflict Report}}")
    parts.append(r"\fancyhead[R]{\textsf{\thepage}}")
    parts.append(r"\renewcommand{\headrulewidth}{0.4pt}")
    parts.append(r"\setlength{\parindent}{0pt}")
    parts.append(r"\setlength{\parskip}{0.55em}")
    parts.append(r"\newcommand{\badge}[2]{\begingroup\setlength{\fboxsep}{4pt}\colorbox{#1!12}{\textcolor{#1}{\textsf{\textbf{\MakeUppercase{#2}}}}}\endgroup}")
    parts.append(r"\begin{document}")
    parts.append(r"\begin{titlepage}")
    parts.append(r"\vspace*{2.2cm}")
    parts.append(r"{\sffamily\Huge\bfseries " + escape_tex(bill_id.upper()) + r" Conflict Report\par}")
    parts.append(r"\vspace{0.8cm}")
    parts.append(r"{\Large Municipal Code Comparison\par}")
    parts.append(r"\vspace{1.6cm}")
    parts.append(r"\begin{tabular}{ll}")
    parts.append(r"\textbf{Bill:} & " + escape_tex(bill_id.upper()) + r" \\")
    parts.append(r"\textbf{Provisions analyzed:} & " + str(len(summaries)) + r" \\")
    parts.append(
        r"\textbf{Risk profile:} & "
        + ", ".join(
            f"{risk}={risk_counts.get(risk, 0)}"
            for risk in ["high", "medium", "low", "unclear"]
            if risk_counts.get(risk, 0)
        )
        + r" \\"
    )
    parts.append(r"\end{tabular}")
    parts.append(r"\vfill")
    parts.append(r"{\color{Muted}\small Generated from parsed bill provisions, graph retrieval results, and structured conflict memos.\par}")
    parts.append(r"\end{titlepage}")
    parts.append(r"\tableofcontents")
    parts.append(r"\newpage")

    parts.append(r"\section{Executive Summary}")
    parts.append(
        escape_tex(
            f"This report summarizes {len(summaries)} analyzed SB543 provisions against the current Mountain View municipal-code cluster. "
            "It distinguishes direct conflicts from potential conflicts that still depend on missing state-law context or broader article-level interpretation."
        )
    )
    parts.append(r"\begin{itemize}")
    parts.append(
        rf"\item {risk_badge('high')} "
        rf"{risk_counts.get('high', 0)} provision(s); "
        rf"{risk_badge('medium')} {risk_counts.get('medium', 0)}; "
        rf"{risk_badge('low')} {risk_counts.get('low', 0)}."
    )
    parts.append(
        rf"\item {relationship_badge('conflict')} {relationship_counts.get('conflict', 0)} direct conflict(s) "
        rf"and {relationship_badge('potential_conflict')} {relationship_counts.get('potential_conflict', 0)} potential conflict(s)."
    )
    parts.append(
        r"\item The clearest direct conflicts surfaced in the ADU review-process and multifamily detached-unit-count provisions; most remaining issues are narrower JADU or standards-preemption questions that still depend on cross-referenced state-law context."
    )
    parts.append(r"\end{itemize}")

    parts.append(r"\subsection{Highest-Priority Findings}")
    if high_priority_items:
        parts.append(r"\begin{enumerate}")
        parts.extend(high_priority_items)
        parts.append(r"\end{enumerate}")
    else:
        parts.append(r"\emph{No conflicts or potential conflicts were identified.}")

    parts.append(r"\section{Detailed Analysis}")
    for risk in ["high", "medium", "low", "unclear"]:
        bucket = grouped.get(risk, [])
        if not bucket:
            continue
        parts.append(rf"\subsection{{{escape_tex(risk.title())} Risk Provisions}}")
        for summary in bucket:
            heading = (
                f"{escape_tex(summary.section_label)} "
                f"({escape_tex(summary.chunk_id)}) "
                f"{risk_badge(summary.risk)}"
            )
            parts.append(rf"\subsubsection{{{heading}}}")
            parts.append(rf"\textbf{{Provision summary.}} {escape_tex(summary.reason)}")
            if not summary.findings:
                parts.append(r"\emph{No non-benign findings were recorded for this provision.}")
                continue
            for finding in summary.findings:
                parts.append(format_finding(summary, finding))

    parts.append(r"\end{document}")
    return "\n".join(parts) + "\n"


def compile_latex(tex_path: Path, output_dir: Path) -> Path:
    if not shutil.which("xelatex"):
        raise SystemExit("xelatex is required but was not found on PATH")
    cmd = [
        "xelatex",
        "-interaction=nonstopmode",
        "-halt-on-error",
        f"-output-directory={output_dir}",
        tex_path.name,
    ]
    for _ in range(2):
        subprocess.run(cmd, cwd=tex_path.parent, check=True, capture_output=True, text=True)
    pdf_path = output_dir / f"{tex_path.stem}.pdf"
    if not pdf_path.exists():
        raise SystemExit(f"expected PDF was not created: {pdf_path}")
    return pdf_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("bill", help="Bill id or artifact path fragment, e.g. SB543")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--conflicts-dir",
        type=Path,
        default=Path("artifacts/conflict_analysis"),
    )
    parser.add_argument(
        "--retrieval-dir",
        type=Path,
        default=Path("artifacts/retrieval"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("artifacts/reports"),
    )
    args = parser.parse_args()

    root = args.root.resolve()
    bill_id = normalize_bill_id(args.bill)
    conflicts_path = (root / args.conflicts_dir / bill_id / "conflicts.jsonl").resolve()
    retrieval_path = (root / args.retrieval_dir / bill_id / "retrieval.jsonl").resolve()
    if not conflicts_path.exists():
        raise SystemExit(f"missing conflicts artifact: {conflicts_path}")
    if not retrieval_path.exists():
        raise SystemExit(f"missing retrieval artifact: {retrieval_path}")

    conflict_records = load_jsonl(conflicts_path)
    retrieval_records = load_jsonl(retrieval_path)
    section_lookup = build_section_lookup(retrieval_records)
    summaries = summarize_conflicts(conflict_records, section_lookup)

    output_dir = (root / args.output_dir / bill_id).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    tex_path = output_dir / f"{bill_id}_conflict_report.tex"
    md_path = output_dir / f"{bill_id}_conflict_report.md"
    pdf_path = output_dir / f"{bill_id}_conflict_report.pdf"

    latex = render_latex(args.bill.upper(), summaries)
    tex_path.write_text(latex)

    md_lines = [
        f"# {args.bill.upper()} Conflict Report",
        "",
        "This PDF was generated from the LaTeX source in the same directory.",
        "",
        f"- TeX source: `{tex_path.name}`",
        f"- PDF output: `{pdf_path.name}`",
    ]
    md_path.write_text("\n".join(md_lines) + "\n")

    built_pdf = compile_latex(tex_path, output_dir)
    if built_pdf != pdf_path:
        built_pdf.replace(pdf_path)

    print(
        json.dumps(
            {
                "tex": str(tex_path.relative_to(root)),
                "markdown": str(md_path.relative_to(root)),
                "pdf": str(pdf_path.relative_to(root)),
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
