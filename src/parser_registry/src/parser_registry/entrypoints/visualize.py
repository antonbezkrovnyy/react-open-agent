import argparse
import html
import json
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from parser_registry.domain.models import RegistrySnapshot
from parser_registry.storage.db import session_scope
from parser_registry.storage.releases import load_active


def tree_data(snapshot: RegistrySnapshot, summary: dict | None, observations: list[dict] | None = None) -> dict:
    usage = (summary or {}).get("usage", {})
    observations = observations or [
        {"raw": case.raw, "parser_id": parser.parser_id, "captures": case.expected}
        for parser in snapshot.parsers
        for case in parser.evidence
    ]
    captures_by_parser = {}
    for observation in observations:
        captures_by_parser.setdefault(observation["parser_id"], observation.get("captures", {}))
    families = {}
    for parser in snapshot.parsers:
        family = families.setdefault(parser.family, {"id": parser.family, "parsers": [], "count": 0})
        count = usage.get(parser.parser_id, len(parser.evidence))
        family["count"] += count
        family["parsers"].append({
            "id": parser.parser_id,
            "name": parser.parser_id[len(parser.family) + 1:],
            "count": count,
            "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
            "layers": [layer.model_dump(mode="json") for layer in parser.layers],
            "required_fields": parser.required_fields,
            "description": parser.description,
            "record_schema": [field.model_dump(mode="json") for field in parser.record_schema],
            "example": parser.evidence[0].raw,
            "example_captures": captures_by_parser.get(parser.parser_id, parser.evidence[0].expected),
            "evidence_count": len(parser.evidence),
            "negative_evidence": parser.negative_evidence,
        })
    total = (summary or {}).get("total_lines", sum(item["count"] for item in families.values()))
    return {
        "release": snapshot.version,
        "total": total,
        "covered": (summary or {}).get("covered_this_run", 0),
        "model_calls": (summary or {}).get("model_calls", 0),
        "total_tokens": (summary or {}).get("total_tokens", 0),
        "duration_seconds": (summary or {}).get("duration_seconds"),
        "families": list(families.values()),
        "tree": semantic_tree(observations, total),
        "literals": [item.model_dump(mode="json") for item in snapshot.literals],
        "atoms": [item.model_dump(mode="json") for item in snapshot.atoms],
        "composites": [item.model_dump(mode="json") for item in snapshot.composites],
    }


def progress_observations(path: Path) -> list[dict] | None:
    if not path.exists():
        return None
    latest = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        if isinstance(event.get("line"), int):
            latest[event["line"]] = event
    return [{
        "raw": event["raw"],
        "parser_id": event["parser_id"],
        "captures": event.get("captures", {}),
    } for event in latest.values() if event.get("status") == "covered"]


def observation_semantics(raw: str, parser_id: str) -> dict | None:
    if "RT_FLOW_SESSION_DENY" in raw:
        verdict = "DENY_ALL" if re.search(r"\bDENY_ALL\b", raw) else "DENY"
        return {
            "group": "Juniper SRX",
            "branch": f"RT_FLOW_SESSION_DENY · {verdict}",
            "leaf": None,
            "parser_id": parser_id,
        }
    if "IPSSI:" in raw:
        return {"group": "IPSSI", "branch": "KV payload", "leaf": None, "parser_id": parser_id}
    marker = re.search(r"%(ASA|PIX)-\d+-(\d+):", raw)
    if marker is None:
        return None
    app, message_id = marker.groups()
    after_time = re.search(r"\d{4}\s+\d{2}:\d{2}:\d{2}(.*?)\s*%", raw)
    hostless = after_time is not None and after_time.group(1).strip() == ":"
    if message_id == "106100":
        branch = "first hit" if "first hit" in raw else "interval" if "second interval" in raw else "access_list"
    elif message_id == "106023":
        if "Deny protocol " in raw:
            branch = "protocol 47 без портов"
        elif re.search(r"Deny\s+(?:icmp|igmp)\b", raw):
            branch = "ICMP без портов"
        elif re.search(r"\bsrc\s+\S+:\S+/\d+", raw):
            branch = "TCP / UDP + порты"
        else:
            branch = "other deny"
    else:
        branch = "message"
    return {
        "group": message_id,
        "branch": branch,
        "leaf": f"{app} {'без host' if hostless else 'с host'}",
        "parser_id": parser_id,
    }


def semantic_tree(observations: list[dict], total: int) -> dict:
    groups = {}
    other = []
    for observation in observations:
        semantic = observation_semantics(observation["raw"], observation["parser_id"])
        if semantic is None:
            other.append(observation)
            continue
        group = groups.setdefault(semantic["group"], {"count": 0, "branches": {}})
        group["count"] += 1
        branch = group["branches"].setdefault(semantic["branch"], {"count": 0, "leaves": {}})
        branch["count"] += 1
        leaf_key = semantic["leaf"] or "parser"
        leaf = branch["leaves"].setdefault(leaf_key, {"count": 0, "parser_ids": set()})
        leaf["count"] += 1
        leaf["parser_ids"].add(semantic["parser_id"])
    children = []
    for group_name in ("IPSSI", "Juniper SRX", "106100", "106023"):
        if group_name not in groups:
            continue
        group = groups[group_name]
        branches = []
        branch_order = ("KV payload", "first hit", "interval", "TCP / UDP + порты", "ICMP без портов", "protocol 47 без портов", "access_list", "other deny", "message")
        for branch_name in (*branch_order, *sorted(set(group["branches"]) - set(branch_order))):
            if branch_name not in group["branches"]:
                continue
            branch = group["branches"][branch_name]
            leaves = [{
                "title": leaf_name,
                "count": leaf["count"],
                "parser_id": sorted(leaf["parser_ids"])[0],
                "children": [],
            } for leaf_name, leaf in sorted(branch["leaves"].items())]
            direct = len(leaves) == 1 and (
                branch_name in {"KV payload", "first hit"}
                or branch_name.startswith("RT_FLOW_SESSION_DENY")
            )
            branches.append({
                "title": branch_name,
                "count": branch["count"],
                "parser_id": leaves[0]["parser_id"] if direct else None,
                "children": [] if direct else leaves,
            })
        children.append({"title": group_name, "count": group["count"], "children": branches})
    root_children = []
    if "IPSSI" in groups:
        root_children.append(children.pop(next(index for index, child in enumerate(children) if child["title"] == "IPSSI")))
    if "Juniper SRX" in groups:
        root_children.append(children.pop(next(index for index, child in enumerate(children) if child["title"] == "Juniper SRX")))
    cisco = [child for child in children if child["title"] in {"106100", "106023"}]
    if cisco:
        root_children.append({
            "title": "Cisco ASA / PIX",
            "count": sum(child["count"] for child in cisco),
            "children": cisco,
        })
    if other:
        by_parser = {}
        for observation in other:
            by_parser[observation["parser_id"]] = by_parser.get(observation["parser_id"], 0) + 1
        root_children.append({
            "title": "Other parsers",
            "count": len(other),
            "children": [{
                "title": parser_id,
                "count": count,
                "parser_id": parser_id,
                "children": [],
            } for parser_id, count in sorted(by_parser.items())],
        })
    return {"title": "RAW", "count": total, "children": root_children}


def semantic_leaf_count(node: dict) -> int:
    if not node["children"]:
        return 1
    return sum(semantic_leaf_count(child) for child in node["children"])


def tree_svg(data: dict) -> str:
    nodes = []
    edges = []
    next_y = [70]
    max_depth = [0]

    def walk(node: dict, depth: int, path: str) -> int:
        max_depth[0] = max(max_depth[0], depth)
        children = []
        for index, child in enumerate(node["children"]):
            child_path = f"{path}/{index}"
            children.append((child_path, walk(child, depth + 1, child_path)))
        if children:
            y = sum(position for _, position in children) // len(children)
        else:
            y = next_y[0]
            next_y[0] += 85
        nodes.append({
            "id": path,
            "title": node["title"],
            "count": node["count"],
            "parser_id": node.get("parser_id"),
            "depth": depth,
            "y": y,
        })
        for child_path, _ in children:
            edges.append((path, child_path))
        return y

    walk(data["tree"], 0, "root")
    positions = {node["id"]: (30 + node["depth"] * 290, node["y"]) for node in nodes}
    width = max(1100, max_depth[0] * 290 + 330)
    height = max(700, next_y[0] + 30)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
             '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="#64748b"/></marker></defs>',
             '<text x="30" y="32" font-family="sans-serif" font-size="23" font-weight="bold">Parser Registry — дерево выбора</text>',
             f'<text x="30" y="55" font-family="sans-serif" font-size="13" fill="#64748b">Release {data["release"]} · {semantic_leaf_count(data["tree"])} semantic leaves · без numeric revisions</text>']
    for source, target in edges:
        sx, sy = positions[source]
        tx, ty = positions[target]
        middle = (sx + tx + 240) / 2
        parts.append(f'<path d="M{sx+240},{sy+32} C{middle},{sy+32} {middle},{ty+32} {tx},{ty+32}" fill="none" stroke="#64748b" stroke-width="2" marker-end="url(#arrow)"/>')
    for node in nodes:
        x, y = positions[node["id"]]
        fill = "#eff6ff" if node["depth"] == 0 else "#f0fdfa" if node["parser_id"] is None else "#ffffff"
        parts.append(f'<g><title>{html.escape(node["parser_id"] or node["title"])}</title><rect x="{x}" y="{y}" width="240" height="65" rx="10" fill="{fill}" stroke="#0f766e" stroke-width="2"/><text x="{x+120}" y="{y+26}" text-anchor="middle" font-family="sans-serif" font-size="14" font-weight="bold">{html.escape(node["title"])}</text><text x="{x+120}" y="{y+48}" text-anchor="middle" font-family="sans-serif" font-size="12">{html.escape(line_label(node["count"]))}</text></g>')
    parts.append("</svg>")
    return "\n".join(parts)


def components_svg(data: dict) -> str:
    parsers = [parser for family in data["families"] for parser in family["parsers"]]
    composites = {item["name"]: item for item in data["composites"]}
    bricks = {item["name"]: {**item, "kind": "Atom"} for item in data["atoms"]}
    bricks.update({item["name"]: {**item, "kind": "Literal"} for item in data["literals"]})
    composite_order = []
    brick_order = []
    parser_edges = []
    for parser in parsers:
        layers = parser["layers"]
        for layer in layers:
            name = layer.get("composite")
            if not name:
                continue
            if name not in composite_order:
                composite_order.append(name)
            edge = (parser["id"], name)
            if edge not in parser_edges:
                parser_edges.append(edge)
    for name in composite_order:
        for dependency in composites[name]["dependencies"]:
            if dependency in composites and dependency not in composite_order:
                composite_order.append(dependency)
            if dependency in bricks and dependency not in brick_order:
                brick_order.append(dependency)
    composite_order.extend(sorted(set(composites) - set(composite_order)))
    brick_order.extend(sorted(set(bricks) - set(brick_order)))
    brick_edges = [
        (name, dependency)
        for name in composite_order
        for dependency in composites[name]["dependencies"]
    ]
    row_height = 72
    height = max(700, 140 + row_height * max(len(parsers), len(composite_order), len(brick_order)))
    columns = {
        "parser": {"x": 30, "width": 350, "title": "ParserDefinition", "items": parsers, "fill": "#eff6ff", "stroke": "#2563eb"},
        "composite": {"x": 520, "width": 390, "title": "Composite", "items": [composites[name] for name in composite_order], "fill": "#faf5ff", "stroke": "#9333ea"},
        "brick": {"x": 1050, "width": 330, "title": "Atom / Literal", "items": [bricks[name] for name in brick_order], "fill": "#f0fdfa", "stroke": "#0f766e"},
    }
    positions = {}
    for kind, column in columns.items():
        for index, item in enumerate(column["items"]):
            identifier = item["id"] if kind == "parser" else item["name"]
            positions[identifier] = (column["x"], 110 + index * row_height, column["width"])
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1410" height="{height}" viewBox="0 0 1410 {height}">',
        '<defs><marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto"><path d="M0,0 L0,6 L9,3 z" fill="#94a3b8"/></marker></defs>',
        '<text x="30" y="34" font-family="sans-serif" font-size="24" font-weight="bold">Parser Registry — граф компонентов</text>',
        f'<text x="30" y="60" font-family="sans-serif" font-size="13" fill="#64748b">Release {data["release"]} · {len(parsers)} parsers · {len(composite_order)} composites · {len(brick_order)} atoms/literals</text>',
    ]
    for column in columns.values():
        parts.append(f'<text x="{column["x"]}" y="90" font-family="sans-serif" font-size="14" font-weight="bold" fill="{column["stroke"]}">{column["title"]}</text>')
    for source, target in [*parser_edges, *brick_edges]:
        sx, sy, sw = positions[source]
        tx, ty, _ = positions[target]
        middle = (sx + sw + tx) / 2
        parts.append(f'<path d="M{sx+sw},{sy+25} C{middle},{sy+25} {middle},{ty+25} {tx},{ty+25}" fill="none" stroke="#94a3b8" stroke-width="1.3" stroke-opacity="0.65" marker-end="url(#arrow)"/>')
    for kind, column in columns.items():
        for item in column["items"]:
            identifier = item["id"] if kind == "parser" else item["name"]
            x, y, width = positions[identifier]
            if kind == "parser":
                subtitle = f'{item["count"]} строк · {len(item["record_schema"])} fields'
            elif kind == "composite":
                subtitle = f'{item["syntax"]} · {len(item["dependencies"])} dependencies'
            else:
                subtitle = item["kind"]
            description = item.get("description", "")
            parts.append(
                f'<g><title>{html.escape(identifier + " — " + description)}</title>'
                f'<rect x="{x}" y="{y}" width="{width}" height="52" rx="9" fill="{column["fill"]}" stroke="{column["stroke"]}" stroke-width="1.5"/>'
                f'<text x="{x+12}" y="{y+21}" font-family="monospace" font-size="12" font-weight="bold">{html.escape(identifier)}</text>'
                f'<text x="{x+12}" y="{y+40}" font-family="sans-serif" font-size="11" fill="#64748b">{html.escape(subtitle)}</text></g>'
            )
    parts.append("</svg>")
    return "\n".join(parts)


def line_label(count: int) -> str:
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} строка"
    if count % 10 in {2, 3, 4} and count % 100 not in {12, 13, 14}:
        return f"{count} строки"
    return f"{count} строк"


def main() -> None:
    parser = argparse.ArgumentParser(description="Render active Parser Registry tree")
    parser.add_argument("--name", default="bricks-cisco")
    args = parser.parse_args()
    summary_path = Path("research") / f"{args.name}.replay.summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.exists() else None
    with session_scope() as session:
        snapshot = load_active(session)
    data = tree_data(
        snapshot,
        summary,
        observations=progress_observations(Path("research") / f"{args.name}.progress.jsonl"),
    )
    template = Path(__file__).with_name("registry_visualize.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    report = template.replace("__DATA__", payload).replace("__NAME__", html.escape(args.name))
    output = Path("research") / f"{args.name}.html"
    output.write_text(report, encoding="utf-8")
    svg = tree_svg(data)
    ET.fromstring(svg)
    svg_path = Path("research/visualizations") / f"{args.name}-tree.svg"
    svg_path.parent.mkdir(parents=True, exist_ok=True)
    svg_path.write_text(svg, encoding="utf-8")
    components = components_svg(data)
    ET.fromstring(components)
    components_path = Path("research/visualizations") / f"{args.name}-components.svg"
    components_path.write_text(components, encoding="utf-8")
    print(output)
    print(svg_path)
    print(components_path)


if __name__ == "__main__":
    main()
