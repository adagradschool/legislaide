from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup


BASE_URL = "https://leginfo.legislature.ca.gov"
TEXT_URL = BASE_URL + "/faces/billTextClient.xhtml?bill_id={bill_id}"


@dataclass(frozen=True)
class Bill:
    slug: str
    bill_id: str


BILLS: tuple[Bill, ...] = (
    Bill("AB130", "202520260AB130"),
    Bill("AB507", "202520260AB507"),
    Bill("SB543", "202520260SB543"),
    Bill("SB340", "202520260SB340"),
    Bill("AB1078", "202520260AB1078"),
    Bill("SB707", "202520260SB707"),
    Bill("SB634", "202520260SB634"),
    Bill("AB462", "202520260AB462"),
)


def normalize_ws(text: str) -> str:
    text = text.replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def clean_lines(lines: Iterable[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in lines:
        line = normalize_ws(raw)
        if not line:
            if cleaned and cleaned[-1] != "":
                cleaned.append("")
            continue
        cleaned.append(line)

    while cleaned and cleaned[-1] == "":
        cleaned.pop()
    return cleaned


def extract_body_markdown(soup: BeautifulSoup) -> str:
    container = soup.select_one("#bill_all")
    if container is None:
        raise RuntimeError("Could not locate #bill_all in bill page")

    text = container.get_text("\n", strip=True)
    lines = clean_lines(text.splitlines())
    return "\n".join(lines) + "\n"


def extract_title(soup: BeautifulSoup) -> str:
    for title_node in soup.find_all("h1"):
        text = normalize_ws(title_node.get_text(" ", strip=True))
        if re.match(r"^(AB|SB)-\d+\b", text):
            return text
    raise RuntimeError("Could not locate bill title heading")


def extract_version_line(soup: BeautifulSoup) -> str:
    version_node = soup.select_one("#bill_version")
    if version_node is None:
        raise RuntimeError("Could not locate #bill_version")
    text = normalize_ws(version_node.get_text(" ", strip=True))
    if "Version:" not in text:
        raise RuntimeError("Could not locate version information")
    return text[text.index("Version:") :]


def extract_date_published(soup: BeautifulSoup) -> str:
    billtext = soup.select_one("#billtext")
    if billtext is None:
        raise RuntimeError("Could not locate #billtext")
    text = normalize_ws(billtext.get_text(" ", strip=True))
    match = re.search(r"Date Published:\s*([0-9/]+\s+[0-9:]+\s+[AP]M)", text)
    if not match:
        raise RuntimeError("Could not locate date published")
    return match.group(1)


def extract_pdf_url(soup: BeautifulSoup) -> str:
    for link in soup.find_all("a", href=True):
        if normalize_ws(link.get_text(" ", strip=True)) == "Bill PDF":
            return urljoin(BASE_URL, link["href"])
    raise RuntimeError("Could not locate Bill PDF link")


def download_pdf(session: requests.Session, pdf_url: str, bill_id: str) -> bytes:
    response = session.get(pdf_url, timeout=60)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    view_state = soup.select_one('input[name="javax.faces.ViewState"]')
    if view_state is None:
        raise RuntimeError("Could not locate JSF view state for PDF download")

    version_match = re.search(r"&version=([^&]+)", pdf_url)
    if not version_match:
        raise RuntimeError("Could not locate version query parameter in PDF URL")

    post_data = {
        "downloadForm": "downloadForm",
        "pdf_link2": "PDF2",
        "bill_id": bill_id,
        "version": version_match.group(1),
        "javax.faces.ViewState": view_state["value"],
    }
    pdf_response = session.post(pdf_url, data=post_data, timeout=60)
    pdf_response.raise_for_status()

    content_type = pdf_response.headers.get("content-type", "")
    if "application/pdf" not in content_type:
        raise RuntimeError(f"Unexpected PDF content type: {content_type}")

    return pdf_response.content


def fetch_bill(session: requests.Session, bill: Bill, out_dir: Path) -> dict[str, str]:
    text_url = TEXT_URL.format(bill_id=bill.bill_id)
    response = session.get(text_url, timeout=60)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")

    title = extract_title(soup)
    version_line = extract_version_line(soup)
    date_published = extract_date_published(soup)
    pdf_url = extract_pdf_url(soup)
    body = extract_body_markdown(soup)

    pdf_bytes = download_pdf(session, pdf_url, bill.bill_id)

    md_path = out_dir / "markdown" / f"{bill.slug}.md"
    pdf_path = out_dir / "pdfs" / f"{bill.slug}.pdf"

    markdown = "\n".join(
        [
            f"# {title}",
            "",
            f"- Source: [{text_url}]({text_url})",
            f"- PDF: [{pdf_url}]({pdf_url})",
            f"- {version_line}",
            f"- Date Published: {date_published}",
            "",
            "## Official Text",
            "",
            body.rstrip(),
            "",
        ]
    )
    md_path.write_text(markdown, encoding="utf-8")
    pdf_path.write_bytes(pdf_bytes)

    return {
        "slug": bill.slug,
        "title": title,
        "text_url": text_url,
        "pdf_url": pdf_url,
        "version_line": version_line,
        "date_published": date_published,
        "md_path": str(md_path),
        "pdf_path": str(pdf_path),
    }


def write_index(rows: list[dict[str, str]], out_dir: Path) -> None:
    index_path = out_dir / "README.md"
    lines = [
        "# California Bill Downloads",
        "",
        "Official source: California Legislative Information.",
        "",
        "| Bill | Latest version | Date published | Markdown | PDF |",
        "| --- | --- | --- | --- | --- |",
    ]

    for row in rows:
        md_rel = Path(row["md_path"]).relative_to(out_dir)
        pdf_rel = Path(row["pdf_path"]).relative_to(out_dir)
        lines.append(
            "| "
            + " | ".join(
                [
                    row["title"],
                    row["version_line"].removeprefix("Version: "),
                    row["date_published"],
                    f"[{md_rel}]({md_rel.as_posix()})",
                    f"[{pdf_rel}]({pdf_rel.as_posix()})",
                ]
            )
            + " |"
        )

    lines.append("")
    index_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    out_dir = Path("bills")
    out_dir.mkdir(exist_ok=True)
    (out_dir / "markdown").mkdir(exist_ok=True)
    (out_dir / "pdfs").mkdir(exist_ok=True)

    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": "Mozilla/5.0 (compatible; Codex bill fetcher)",
        }
    )

    rows = [fetch_bill(session, bill, out_dir) for bill in BILLS]
    write_index(rows, out_dir)

    for row in rows:
        print(f"{row['slug']}: {row['version_line']} -> {row['pdf_path']}")


if __name__ == "__main__":
    main()
