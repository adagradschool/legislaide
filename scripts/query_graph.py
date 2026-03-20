#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    from .run_codex_section_extraction import load_documents
except ImportError:
    from run_codex_section_extraction import load_documents


TOKEN_RE = re.compile(r"[A-Za-z0-9_.-]+")


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in TOKEN_RE.findall(text)]


def compact_json(data: Any) -> str:
    return json.dumps(data, indent=2, sort_keys=False)


def compact_node(node: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in node.items()
        if not key.endswith("_json")
    }


@dataclass
class GraphStore:
    root: Path
    graph_path: Path
    nodes: dict[str, dict[str, Any]]
    edges: list[dict[str, Any]]
    out_edges: dict[str, list[dict[str, Any]]]
    in_edges: dict[str, list[dict[str, Any]]]
    docs: dict[str, Any]

    @classmethod
    def load(cls, root: Path, graph_path: Path) -> "GraphStore":
        root = root.resolve()
        graph_path = (root / graph_path).resolve()
        data = json.loads(graph_path.read_text())
        nodes = {node["id"]: node for node in data["nodes"]}
        edges = data["edges"]
        out_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
        in_edges: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for edge in edges:
            out_edges[edge["source"]].append(edge)
            in_edges[edge["target"]].append(edge)
        docs = load_documents(root)
        return cls(
            root=root,
            graph_path=graph_path,
            nodes=nodes,
            edges=edges,
            out_edges=out_edges,
            in_edges=in_edges,
            docs=docs,
        )


def edge_allowed(edge: dict[str, Any], edge_types: set[str] | None) -> bool:
    if edge_types is None:
        return True
    return edge.get("type") in edge_types


def neighbor_records(
    store: GraphStore,
    node_id: str,
    edge_types: set[str] | None,
    direction: str,
    depth: int,
) -> list[dict[str, Any]]:
    if node_id not in store.nodes:
        raise KeyError(node_id)

    visited: set[tuple[str, int]] = set()
    frontier = [(node_id, 0)]
    results: list[dict[str, Any]] = []

    while frontier:
        current_id, current_depth = frontier.pop(0)
        if current_depth >= depth:
            continue

        edge_sets: list[tuple[str, list[dict[str, Any]]]] = []
        if direction in {"out", "both"}:
            edge_sets.append(("out", store.out_edges.get(current_id, [])))
        if direction in {"in", "both"}:
            edge_sets.append(("in", store.in_edges.get(current_id, [])))

        for edge_direction, edges in edge_sets:
            for edge in edges:
                if not edge_allowed(edge, edge_types):
                    continue
                neighbor_id = edge["target"] if edge_direction == "out" else edge["source"]
                step_key = (neighbor_id, current_depth + 1)
                if step_key in visited:
                    continue
                visited.add(step_key)
                results.append(
                    {
                        "depth": current_depth + 1,
                        "direction": edge_direction,
                        "edge": edge,
                        "neighbor": compact_node(store.nodes.get(neighbor_id, {"id": neighbor_id})),
                    }
                )
                frontier.append((neighbor_id, current_depth + 1))
    return results


def node_summary(store: GraphStore, node_id: str) -> dict[str, Any]:
    node = store.nodes[node_id]
    outgoing = store.out_edges.get(node_id, [])
    incoming = store.in_edges.get(node_id, [])
    return {
        "node": compact_node(node),
        "outgoing_edge_counts": dict(Counter(edge["type"] for edge in outgoing)),
        "incoming_edge_counts": dict(Counter(edge["type"] for edge in incoming)),
        "out_degree": len(outgoing),
        "in_degree": len(incoming),
    }


def section_text_payload(store: GraphStore, section_id: str) -> dict[str, Any]:
    if section_id not in store.nodes:
        raise KeyError(section_id)
    doc = store.docs.get(section_id)
    if not doc:
        raise KeyError(f"no markdown document for section {section_id}")
    node = store.nodes[section_id]
    return {
        "node": node,
        "path": str(doc.path.relative_to(store.root)),
        "metadata": doc.metadata,
        "body": doc.body,
    }


def bm25_scores(corpus_tokens: list[list[str]], query_tokens: list[str]) -> list[float]:
    if not corpus_tokens:
        return []
    N = len(corpus_tokens)
    avgdl = sum(len(tokens) for tokens in corpus_tokens) / max(N, 1)
    doc_freq: Counter[str] = Counter()
    for tokens in corpus_tokens:
        for token in set(tokens):
            doc_freq[token] += 1

    k1 = 1.5
    b = 0.75
    scores: list[float] = []
    for tokens in corpus_tokens:
        tf = Counter(tokens)
        dl = len(tokens)
        score = 0.0
        for token in query_tokens:
            if token not in tf:
                continue
            df = doc_freq[token]
            idf = math.log(1 + (N - df + 0.5) / (df + 0.5))
            freq = tf[token]
            denom = freq + k1 * (1 - b + b * dl / max(avgdl, 1))
            score += idf * (freq * (k1 + 1)) / denom
        scores.append(score)
    return scores


def search_records(
    store: GraphStore,
    kind: str,
    query: str,
    limit: int,
) -> dict[str, Any]:
    query_tokens = tokenize(query)
    if kind == "sections":
        records = []
        for node in store.nodes.values():
            if node.get("node_type") != "Section":
                continue
            doc = store.docs.get(node["id"])
            text_parts = [
                node.get("title", ""),
                node.get("subtitle", ""),
                doc.body if doc else "",
            ]
            text = "\n".join(part for part in text_parts if part)
            records.append(
                {
                    "node": node,
                    "path": str(doc.path.relative_to(store.root)) if doc else node.get("path"),
                    "text": text,
                }
            )
    elif kind == "terms":
        records = []
        for node in store.nodes.values():
            if node.get("node_type") != "DefinedTerm":
                continue
            text = f"{node.get('term', '')}\n{node.get('definition_summary', '')}"
            records.append({"node": node, "path": None, "text": text})
    else:
        raise ValueError(f"unsupported search kind: {kind}")

    corpus_tokens = [tokenize(record["text"]) for record in records]
    scores = bm25_scores(corpus_tokens, query_tokens)
    ranked = []
    for record, score in zip(records, scores):
        if score <= 0:
            continue
        ranked.append(
            {
                "node_id": record["node"]["id"],
                "node_type": record["node"]["node_type"],
                "title": record["node"].get("title") or record["node"].get("term"),
                "subtitle": record["node"].get("subtitle") or record["node"].get("definition_summary", ""),
                "path": record["path"],
                "score": round(score, 6),
            }
        )
    ranked.sort(key=lambda item: item["score"], reverse=True)
    return {
        "query": query,
        "kind": kind,
        "result_count": min(limit, len(ranked)),
        "results": ranked[:limit],
    }


def print_output(data: Any, as_json: bool) -> None:
    if as_json:
        print(compact_json(data))
        return
    if isinstance(data, str):
        print(data)
        return
    print(compact_json(data))


def parse_edge_types(raw: str | None) -> set[str] | None:
    if not raw:
        return None
    return {part.strip() for part in raw.split(",") if part.strip()}


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument(
        "--graph",
        type=Path,
        default=Path("artifacts/sb543_local_cluster.graph.json"),
    )
    parser.add_argument("--json", action="store_true")

    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("stats")

    node_parser = subparsers.add_parser("node")
    node_subparsers = node_parser.add_subparsers(dest="node_command", required=True)
    node_get_parser = node_subparsers.add_parser("get")
    node_get_parser.add_argument("node_id")

    neighbors_parser = subparsers.add_parser("neighbors")
    neighbors_parser.add_argument("node_id")
    neighbors_parser.add_argument("--edge-types")
    neighbors_parser.add_argument("--direction", choices=["in", "out", "both"], default="both")
    neighbors_parser.add_argument("--depth", type=int, default=1)

    section_parser = subparsers.add_parser("section")
    section_subparsers = section_parser.add_subparsers(dest="section_command", required=True)
    section_text_parser = section_subparsers.add_parser("text")
    section_text_parser.add_argument("section_id")

    search_parser = subparsers.add_parser("search")
    search_subparsers = search_parser.add_subparsers(dest="search_command", required=True)
    search_sections_parser = search_subparsers.add_parser("sections")
    search_sections_parser.add_argument("--query", required=True)
    search_sections_parser.add_argument("--limit", type=int, default=10)
    search_terms_parser = search_subparsers.add_parser("terms")
    search_terms_parser.add_argument("--query", required=True)
    search_terms_parser.add_argument("--limit", type=int, default=10)

    return parser


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    parser = build_parser(prog=prog)
    args = parser.parse_args(argv)
    store = GraphStore.load(args.root, args.graph)

    if args.command == "stats":
        data = {
            "graph_path": str(store.graph_path.relative_to(store.root)),
            "node_counts": dict(Counter(node["node_type"] for node in store.nodes.values())),
            "edge_counts": dict(Counter(edge["type"] for edge in store.edges)),
            "node_count": len(store.nodes),
            "edge_count": len(store.edges),
        }
        print_output(data, args.json)
        return 0

    if args.command == "node" and args.node_command == "get":
        data = node_summary(store, args.node_id)
        print_output(data, args.json)
        return 0

    if args.command == "neighbors":
        data = {
            "node_id": args.node_id,
            "direction": args.direction,
            "depth": args.depth,
            "edge_types": sorted(parse_edge_types(args.edge_types) or []),
            "results": neighbor_records(
                store,
                args.node_id,
                parse_edge_types(args.edge_types),
                args.direction,
                args.depth,
            ),
        }
        print_output(data, args.json)
        return 0

    if args.command == "section" and args.section_command == "text":
        data = section_text_payload(store, args.section_id)
        print_output(data, args.json)
        return 0

    if args.command == "search" and args.search_command == "sections":
        data = search_records(store, "sections", args.query, args.limit)
        print_output(data, args.json)
        return 0

    if args.command == "search" and args.search_command == "terms":
        data = search_records(store, "terms", args.query, args.limit)
        print_output(data, args.json)
        return 0

    raise ValueError("unhandled command")


if __name__ == "__main__":
    raise SystemExit(main())
