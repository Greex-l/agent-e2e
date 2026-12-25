"""Compact page digest built from aria snapshot YAML for small local models."""

import re
from dataclasses import dataclass
from pathlib import Path

from .pw_cli import CommandResult

MAX_ELEMENTS = 150
HEAD_ELEMENTS = 120
TAIL_ELEMENTS = 20

INTERACTIVE_ROLES = {
    "link",
    "button",
    "textbox",
    "checkbox",
    "radio",
    "combobox",
    "searchbox",
    "menuitem",
    "tab",
    "treeitem",
    "switch",
    "slider",
    "option",
}

_NODE_RE = re.compile(
    r'^(?P<indent>\s*)-\s+(?:(?P<role>[A-Za-z_]+)\s+)?(?:"(?P<name>(?:[^"\\]|\\.)*)"\s+)?'
    r"\[ref=(?P<ref>[^\]]+)\](?P<attrs>.*)$"
)
_LOADING_TEXT_RE = re.compile(r"progress|spinner|loading|加载", re.I)


@dataclass
class _Node:
    role: str
    name: str | None
    ref: str
    pointer: bool
    indent: int
    order: int


def parse_snapshot_nodes(yaml_text: str) -> tuple[list[_Node], tuple[str, int, int] | None, bool]:
    nodes: list[_Node] = []
    dialog_info: tuple[str, int, int] | None = None
    loading_text = False
    skip_indent: int | None = None
    for order, raw in enumerate(yaml_text.splitlines()):
        indent = len(raw) - len(raw.lstrip())
        if skip_indent is not None:
            if indent > skip_indent:
                continue
            skip_indent = None
        if _LOADING_TEXT_RE.search(raw) and "ref=" not in raw:
            loading_text = True
        match = re.match(r"^\s*-\s+dialog\b(?P<rest>.*)$", raw)
        if (
            match
            and dialog_info is None
            and "aria-hidden" not in match.group("rest")
            and "[hidden]" not in match.group("rest")
        ):
            name = re.search(r'"(?P<name>(?:[^"\\]|\\.)*)"', match.group("rest"))
            dialog_info = (
                name.group("name") if name else "dialog",
                order,
                indent,
            )
        if "aria-hidden" in raw or "[hidden]" in raw:
            skip_indent = indent
            continue
        node = _NODE_RE.match(raw)
        if not node:
            continue
        attrs = node.group("attrs") or ""
        nodes.append(
            _Node(
                role=node.group("role") or "generic",
                name=node.group("name"),
                ref=node.group("ref").strip(),
                pointer="cursor=pointer" in attrs,
                indent=len(node.group("indent")),
                order=order,
            )
        )
    return nodes, dialog_info, loading_text


def _render(node: _Node) -> str:
    if node.name is not None:
        return f'{node.role} "{node.name}" [ref={node.ref}]'
    return f"{node.role} [ref={node.ref}]"


def build_digest_from_yaml(yaml_text: str, page_url: str | None, page_title: str | None) -> str:
    nodes, dialog_info, loading_text = parse_snapshot_nodes(yaml_text)
    interactive = [node for node in nodes if node.role in INTERACTIVE_ROLES or node.pointer]
    if dialog_info is not None:
        _name, dialog_order, dialog_indent = dialog_info
        interactive = [
            node
            for node in interactive
            if node.order > dialog_order and node.indent > dialog_indent
        ]
    main_node = next((node for node in nodes if node.role == "main"), None)
    main_empty = False
    if main_node is not None:

        def in_main(node: _Node) -> bool:
            return node.order > main_node.order and node.indent > main_node.indent

        main_all_count = sum(1 for node in nodes if in_main(node))
        interactive = [node for node in interactive if in_main(node)] + [
            node for node in interactive if not in_main(node)
        ]
        main_empty = main_all_count <= 2

    loading = bool(loading_text and len(interactive) < 5)
    lines = [f"URL: {page_url or '?'} | TITLE: {page_title or '?'}"]
    if dialog_info is not None:
        lines.append(f"DIALOG: {dialog_info[0]}")
    lines.append(f"LOADING: {'true' if loading else 'false'}")
    if main_empty:
        lines.append(
            "MAIN: empty (page may still be rendering — wait briefly then snapshot, "
            "do NOT keep find/snapshot)"
        )
    if not interactive:
        lines.append("ELEMENTS: (none)")
    else:
        lines.append(f"ELEMENTS ({len(interactive)}):")
        if len(interactive) <= MAX_ELEMENTS:
            lines.extend(f"  {_render(node)}" for node in interactive)
        else:
            head = interactive[:HEAD_ELEMENTS]
            tail = interactive[-TAIL_ELEMENTS:]
            lines.extend(f"  {_render(node)}" for node in head)
            folded = len(interactive) - HEAD_ELEMENTS - TAIL_ELEMENTS
            lines.append(f"  ... +{folded} more (middle omitted) ...")
            lines.extend(f"  {_render(node)}" for node in tail)
    return "\n".join(lines)


def build_digest(result: CommandResult) -> str:
    snapshot: Path | None = result.snapshot_path
    yaml_text = ""
    if snapshot is not None and snapshot.exists():
        try:
            yaml_text = snapshot.read_text(encoding="utf-8", errors="replace")
        except OSError:
            yaml_text = ""
    if yaml_text.strip():
        return build_digest_from_yaml(yaml_text, result.page_url, result.page_title)
    head = f"URL: {result.page_url or '?'} | TITLE: {result.page_title or '?'}"
    warn = "SNAPSHOT: none" if snapshot is None else f"SNAPSHOT: unreadable ({snapshot.name})"
    err = f"\nERROR: {result.error}" if result.error else ""
    return f"{head}\n{warn}{err}"


def digest_and_archive(result: CommandResult, archive=None) -> str:
    if archive is not None and result.ok and result.blocks:
        archive.append_blocks(result.blocks)
    return build_digest(result)
