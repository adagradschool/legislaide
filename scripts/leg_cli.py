#!/usr/bin/env python3

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from . import query_graph


app = typer.Typer(
    help="Legislaide CLI.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
graph_app = typer.Typer(
    help="Query the local graph and source sections.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
node_app = typer.Typer(
    help="Inspect graph nodes.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
section_app = typer.Typer(
    help="Read source section text.",
    no_args_is_help=True,
    rich_markup_mode=None,
)
search_app = typer.Typer(
    help="Search graph-backed sections and defined terms.",
    no_args_is_help=True,
    rich_markup_mode=None,
)

app.add_typer(graph_app, name="graph")
graph_app.add_typer(node_app, name="node")
graph_app.add_typer(section_app, name="section")
graph_app.add_typer(search_app, name="search")


def _store(root: Path, graph: Path) -> query_graph.GraphStore:
    return query_graph.GraphStore.load(root, graph)


def _emit(data: object, as_json: bool) -> None:
    query_graph.print_output(data, as_json)


RootOption = Annotated[
    Path,
    typer.Option(
        "--root",
        help="Repository root.",
        dir_okay=True,
        file_okay=False,
        resolve_path=False,
    ),
]

GraphOption = Annotated[
    Path,
    typer.Option(
        "--graph",
        help="Path to the graph JSON artifact, relative to --root.",
        dir_okay=False,
        file_okay=True,
        resolve_path=False,
    ),
]

JsonOption = Annotated[
    bool,
    typer.Option("--json", help="Emit JSON output."),
]


@graph_app.command("stats")
def graph_stats(
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    data = {
        "graph_path": str(store.graph_path.relative_to(store.root)),
        "node_counts": dict(query_graph.Counter(node["node_type"] for node in store.nodes.values())),
        "edge_counts": dict(query_graph.Counter(edge["type"] for edge in store.edges)),
        "node_count": len(store.nodes),
        "edge_count": len(store.edges),
    }
    _emit(data, as_json)


@node_app.command("get")
def node_get(
    node_id: Annotated[str, typer.Argument(help="Graph node identifier.")],
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    data = query_graph.node_summary(store, node_id)
    _emit(data, as_json)


@graph_app.command("neighbors")
def graph_neighbors(
    node_id: Annotated[str, typer.Argument(help="Graph node identifier.")],
    edge_types: Annotated[
        str | None,
        typer.Option("--edge-types", help="Comma-separated edge types to include."),
    ] = None,
    direction: Annotated[
        str,
        typer.Option("--direction", help="Edge direction to traverse."),
    ] = "both",
    depth: Annotated[
        int,
        typer.Option("--depth", min=1, help="Traversal depth."),
    ] = 1,
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    parsed_edge_types = query_graph.parse_edge_types(edge_types)
    data = {
        "node_id": node_id,
        "direction": direction,
        "depth": depth,
        "edge_types": sorted(parsed_edge_types or []),
        "results": query_graph.neighbor_records(
            store,
            node_id,
            parsed_edge_types,
            direction,
            depth,
        ),
    }
    _emit(data, as_json)


@section_app.command("text")
def section_text(
    section_id: Annotated[str, typer.Argument(help="Section node identifier.")],
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    data = query_graph.section_text_payload(store, section_id)
    _emit(data, as_json)


@search_app.command("sections")
def search_sections(
    query: Annotated[str, typer.Option("--query", help="Search query.")],
    limit: Annotated[int, typer.Option("--limit", min=1, help="Maximum results.")] = 10,
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    data = query_graph.search_records(store, "sections", query, limit)
    _emit(data, as_json)


@search_app.command("terms")
def search_terms(
    query: Annotated[str, typer.Option("--query", help="Search query.")],
    limit: Annotated[int, typer.Option("--limit", min=1, help="Maximum results.")] = 10,
    root: RootOption = Path.cwd(),
    graph: GraphOption = Path("artifacts/sb543_local_cluster.graph.json"),
    as_json: JsonOption = False,
) -> None:
    store = _store(root, graph)
    data = query_graph.search_records(store, "terms", query, limit)
    _emit(data, as_json)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
