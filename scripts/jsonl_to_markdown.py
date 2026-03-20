from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path


DEFAULT_INPUT = Path("data/raw/municode/MountainViewCACodeofOrdinancesEXPORT20260316.jsonl")
DEFAULT_OUTPUT_DIR = Path("municipal_code_markdown")


def classify_title(title: str) -> str:
    normalized = title.upper()
    if normalized.startswith("CHAPTER "):
        return "chapter"
    if normalized.startswith("ARTICLE "):
        return "article"
    if normalized.startswith("DIVISION "):
        return "division"
    if normalized.startswith("SECTION ") or normalized.startswith("SEC. "):
        return "section"
    if normalized.startswith("PART "):
        return "part"
    return "other"


def clean_text(value: str | None) -> str:
    if value is None:
        return ""

    text = html.unescape(value)
    text = text.replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)

    lines = [line.strip() for line in text.splitlines()]
    cleaned_lines: list[str] = []
    for line in lines:
        if not line:
            if cleaned_lines and cleaned_lines[-1] != "":
                cleaned_lines.append("")
            continue
        cleaned_lines.append(line)

    while cleaned_lines and cleaned_lines[-1] == "":
        cleaned_lines.pop()
    return "\n".join(cleaned_lines)


def yaml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def slugify(value: str) -> str:
    slug = value.strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", slug)
    slug = slug.strip("-")
    return slug or "untitled"


def frontmatter(record: dict[str, object]) -> str:
    values = {
        "row": record["_row"],
        "url": record["Url"],
        "node_id": record["NodeId"],
        "title": record["Title"],
        "subtitle": record["Subtitle"],
        "node_type": record["node_type"],
        "source_format": "jsonl",
        "source_file": str(record["source_file"]),
    }

    lines = ["---"]
    for key, value in values.items():
        if isinstance(value, int):
            lines.append(f"{key}: {value}")
        else:
            lines.append(f"{key}: {yaml_string(str(value))}")
    lines.append("---")
    return "\n".join(lines)


def render_markdown(record: dict[str, object]) -> str:
    title = clean_text(str(record["Title"]))
    subtitle = clean_text(str(record["Subtitle"]))
    content = clean_text(str(record["Content"]))

    lines = [frontmatter(record), ""]
    if title:
        lines.append(f"# {title}")
    if subtitle:
        lines.append("")
        lines.append(f"## {subtitle}")
    if content:
        lines.append("")
        lines.append(content)
    lines.append("")
    return "\n".join(lines)


def write_index(output_dir: Path, input_path: Path, rows: list[dict[str, object]]) -> None:
    lines = [
        "# Municipal Code Markdown Export",
        "",
        f"- Source JSONL: `{input_path}`",
        f"- Markdown files: `{output_dir}`",
        f"- Record count: `{len(rows)}`",
        "",
        "| Row | Node ID | Type | Title | File |",
        "| --- | --- | --- | --- | --- |",
    ]

    for row in rows:
        rel_path = Path(str(row["output_path"])).relative_to(output_dir)
        lines.append(
            "| "
            + " | ".join(
                [
                    str(row["_row"]),
                    str(row["NodeId"]),
                    str(row["node_type"]),
                    clean_text(str(row["Title"])).replace("|", "\\|"),
                    f"[{rel_path.as_posix()}]({rel_path.as_posix()})",
                ]
            )
            + " |"
        )

    (output_dir / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Convert Mountain View code JSONL rows into Markdown files with YAML frontmatter."
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=DEFAULT_INPUT,
        help=f"Path to the source JSONL file. Default: {DEFAULT_INPUT}",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help=f"Directory where Markdown files should be written. Default: {DEFAULT_OUTPUT_DIR}",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    input_path: Path = args.input
    output_dir: Path = args.output_dir

    if not input_path.exists():
        raise SystemExit(f"Input file not found: {input_path}")

    output_dir.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, object]] = []
    with input_path.open(encoding="utf-8") as infile:
        for line in infile:
            record = json.loads(line)
            title = clean_text(record.get("Title", ""))
            node_id = clean_text(record.get("NodeId", ""))
            record["node_type"] = classify_title(title)
            record["source_file"] = str(input_path)

            filename = f"{int(record['_row']):04d}-{slugify(node_id)}.md"
            output_path = output_dir / filename
            record["output_path"] = str(output_path)

            output_path.write_text(render_markdown(record), encoding="utf-8")
            rows.append(record)

    write_index(output_dir, input_path, rows)
    print(f"Wrote {len(rows)} Markdown files to {output_dir}")


if __name__ == "__main__":
    main()
