import argparse
from collections import defaultdict
import html
import json
import os
from pathlib import Path
import shutil
import tempfile
import textwrap

import dag_adapter
import storage


ROOT = Path(__file__).resolve().parent
REGISTRIES = {
    "cisco": {
        "label": "Cisco R043 clean-2",
        "database": "research/r043-cisco-clean-2.db",
        "progress": "research/r043-cisco-clean-2.progress.jsonl",
        "lines": 1763,
    },
    "axelnac-1": {
        "label": "AxelNAC R043 clean-1",
        "database": "research/r043-axelnac-clean-1.db",
        "progress": "research/r043-axelnac-clean-1.progress.jsonl",
        "lines": 4,
    },
    "axelnac-2": {
        "label": "AxelNAC R043 clean-2",
        "database": "research/r043-axelnac-clean-2-retry.db",
        "progress": "research/r043-axelnac-clean-2-retry.progress.jsonl",
        "lines": 4,
    },
    "lifecycle": {
        "label": "Lifecycle R042 / R043 replay",
        "database": "research/r043-lifecycle-replay.db",
        "progress": "research/r043-lifecycle-replay.progress.jsonl",
        "lines": 6,
    },
}
NODE_WIDTH = 240
NODE_HEIGHT = 92
COLUMN_GAP = 100
ROW_GAP = 32
MARGIN = 36


def wrap(value: str, width: int, max_lines: int) -> list[str]:
    lines = textwrap.wrap(
        value,
        width=width,
        break_long_words=True,
        break_on_hyphens=False,
    ) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(1, 27)] + "…"
    return lines


def layout(nodes: list[dict], edges: list[dict]) -> tuple[int, int]:
    columns = defaultdict(list)
    for node in nodes:
        columns[node["depth"]].append(node)
    if not columns:
        return 800, 500
    max_rows = max(map(len, columns.values()))
    max_depth = max(columns)
    for depth, column in columns.items():
        column.sort(key=lambda item: (item["label"], item["id"]))
        for index, node in enumerate(column):
            node["x"] = MARGIN + depth * (NODE_WIDTH + COLUMN_GAP)
            node["y"] = MARGIN + (max_rows - len(column)) * (NODE_HEIGHT + ROW_GAP) / 2 + index * (NODE_HEIGHT + ROW_GAP)
            node["w"] = NODE_WIDTH
            node["h"] = NODE_HEIGHT
    width = MARGIN * 2 + (max_depth + 1) * NODE_WIDTH + max_depth * COLUMN_GAP
    height = MARGIN * 2 + max_rows * NODE_HEIGHT + (max_rows - 1) * ROW_GAP
    return max(width, 800), max(height, 500)


def graph_svg(graph: dict) -> str:
    width, height = graph["width"], graph["height"]
    nodes = {node["id"]: node for node in graph["nodes"]}
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(graph["title"], quote=True)}">',
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b"/></marker></defs>',
        f'<title>{html.escape(graph["title"])}</title>',
        '<g class="viewport">',
    ]
    for edge in graph["edges"]:
        source = nodes[edge["source"]]
        target = nodes[edge["target"]]
        x1 = source["x"] + source["w"]
        y1 = source["y"] + source["h"] / 2
        x2 = target["x"] - 5
        y2 = target["y"] + target["h"] / 2
        middle = (x1 + x2) / 2
        path = f"M {x1:.1f} {y1:.1f} C {middle:.1f} {y1:.1f}, {middle:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"
        parts.append(f'<path d="{path}" fill="none" stroke="#94a3b8" stroke-width="1.6" marker-end="url(#arrow)"/>')
        if edge.get("label"):
            label = html.escape(edge["label"])
            parts.append(
                f'<text x="{middle:.1f}" y="{(y1 + y2) / 2 - 5:.1f}" text-anchor="middle" '
                f'font-family="Segoe UI,Arial,sans-serif" font-size="11" fill="#64748b" '
                f'stroke="#ffffff" stroke-width="4" paint-order="stroke">{label}</text>'
            )
    for node in graph["nodes"]:
        x, y, w, h = node["x"], node["y"], node["w"], node["h"]
        title = html.escape(node["details"][:1800])
        parts.append(
            f'<g class="node" data-node-id="{html.escape(node["id"], quote=True)}" style="cursor:pointer">'
            f'<title>{title}</title>'
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{node["fill"]}" '
            f'stroke="{node["stroke"]}" stroke-width="{node["stroke_width"]}"/>'
        )
        label_lines = wrap(node["label"], 29 if node["kind"] != "grok" else 27, 3)
        for index, line in enumerate(label_lines):
            parts.append(
                f'<text x="{x + w / 2}" y="{y + 21 + index * 16}" text-anchor="middle" '
                f'font-family="Segoe UI,Arial,sans-serif" font-size="13" font-weight="600" fill="#172033">'
                f'{html.escape(line)}</text>'
            )
        subtitle_y = y + h - 18
        subtitle = wrap(node["subtitle"], 39, 1)[0]
        parts.append(
            f'<text x="{x + w / 2}" y="{subtitle_y}" text-anchor="middle" '
            f'font-family="Segoe UI,Arial,sans-serif" font-size="11" fill="#526075">{html.escape(subtitle)}</text>'
            '</g>'
        )
    parts.extend(['</g>', '</svg>'])
    svg = "".join(parts)
    return "\n".join(line.rstrip() for line in svg.splitlines())


def finish_graph(title: str, nodes: list[dict], edges: list[dict], stats: str) -> dict:
    width, height = layout(nodes, edges)
    graph = {
        "title": title,
        "nodes": nodes,
        "edges": edges,
        "width": width,
        "height": height,
        "stats": stats,
    }
    graph["svg"] = graph_svg(graph)
    return graph


def grok_graph(registry, stored_patterns: list[dict]) -> dict:
    revisions = registry.grok
    parents = defaultdict(set)
    edges = []
    for revision in revisions.values():
        for name, dependency_id in revision.dependencies.items():
            parents[dependency_id].add(revision.revision_id)
            edges.append({
                "source": dependency_id,
                "target": revision.revision_id,
                "label": name if len(revision.dependencies) > 1 else "",
            })

    def depth(revision_id: str, visiting: set[str] | None = None) -> int:
        visiting = set() if visiting is None else visiting
        if revision_id in visiting:
            return 0
        revision = revisions[revision_id]
        if not revision.dependencies:
            return 0
        visiting.add(revision_id)
        return 1 + max(depth(item, visiting.copy()) for item in revision.dependencies.values())

    nodes = []
    for revision in revisions.values():
        shared = len(parents[revision.revision_id]) > 1
        details = (
            f"{revision.name}\nrevision: {revision.revision}\nID: {revision.revision_id}\n\n"
            f"Definition:\n{revision.definition}\n\nDescription:\n{revision.description}\n\n"
            f"Positive examples:\n" + "\n".join(revision.positive_examples) +
            "\n\nNegative examples:\n" + "\n".join(revision.negative_examples)
        )
        nodes.append({
            "id": revision.revision_id,
            "label": revision.name,
            "subtitle": f"{'shared' if shared else 'atomic' if not revision.dependencies else 'composite'} · {revision.revision_id[:8]}",
            "depth": depth(revision.revision_id),
            "fill": "#dcfce7" if not revision.dependencies else "#dbeafe",
            "stroke": "#d97706" if shared else "#16a34a" if not revision.dependencies else "#2563eb",
            "stroke_width": 2.6 if shared else 1.6,
            "kind": "grok",
            "details": details,
        })
    used_names = {revision.name for revision in revisions.values()}
    stored_names = {pattern["name"] for pattern in stored_patterns}
    unused = sorted(stored_names - used_names)
    stats = (
        f"{len(nodes)} versioned Grok nodes · {len(edges)} dependency edges · "
        f"{sum(len(items) > 1 for items in parents.values())} shared · {len(unused)} stored but unused"
    )
    if unused:
        stats += ": " + ", ".join(unused)
    return finish_graph("Grok dependencies — dependency → composite", nodes, edges, stats)


def parser_graph(registry) -> dict:
    bundle_usage = defaultdict(set)
    for bundle in registry.bundles.values():
        for node in bundle.nodes:
            bundle_usage[node.revision_id].add(bundle.bundle_id)
    parents = defaultdict(set)
    edges = []
    seen = set()
    for edge_list in registry.edges.values():
        for edge in edge_list:
            key = (edge.parent.revision_id, edge.child.revision_id, edge.source)
            if key in seen:
                continue
            seen.add(key)
            parents[edge.child.revision_id].add(edge.parent.revision_id)
            edges.append({"source": key[0], "target": key[1], "label": edge.source})

    def depth(revision_id: str, visiting: set[str] | None = None) -> int:
        if not parents[revision_id]:
            return 0
        visiting = set() if visiting is None else visiting
        if revision_id in visiting:
            return 0
        visiting.add(revision_id)
        return 1 + max(depth(item, visiting.copy()) for item in parents[revision_id])

    colors = {
        "envelope": ("#ede9fe", "#7c3aed"),
        "payload": ("#ffedd5", "#ea580c"),
        "message": ("#dcfce7", "#16a34a"),
    }
    nodes = []
    for revision_id, revision in registry.revisions.items():
        fill, stroke = colors.get(revision.node.role, ("#e2e8f0", "#64748b"))
        bundles = sorted(bundle_usage[revision_id])
        details = (
            f"{revision.node.node_id}\nRole: {revision.node.role}\nFamily revision: {revision.revision}\n"
            f"ID: {revision_id}\n\nPattern:\n{revision.pattern or '<identity / compatibility>'}\n\n"
            f"Bundles:\n" + ("\n".join(bundles) or "<none>") + "\n\nEvidence:\n" + "\n".join(revision.evidence[:4])
        )
        nodes.append({
            "id": revision_id,
            "label": revision.node.node_id,
            "subtitle": f"{revision.node.role} · {len(bundles)} bundle{'s' if len(bundles) != 1 else ''} · {revision_id[:8]}",
            "depth": depth(revision_id),
            "fill": fill,
            "stroke": stroke,
            "stroke_width": 2.6 if len(bundles) > 1 else 1.6,
            "kind": "parser",
            "details": details,
        })
    stats = (
        f"{len(nodes)} parser revisions · {len(edges)} composition edges · {len(registry.bundles)} bundles · "
        f"{sum(len(items) > 1 for items in bundle_usage.values())} nodes reused across bundles"
    )
    return finish_graph("Parser composition — envelope → payload → message", nodes, edges, stats)


def replay_usage(path: Path, total: int) -> dict[tuple[str, int], int]:
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    covered = [event for event in events if event.get("status") == "covered"][-total:]
    usage = defaultdict(int)
    for event in covered:
        for match in event.get("matches", [])[:1]:
            usage[(match["family_id"], match["revision"])] += 1
    return usage


def family_graph(registry, usage: dict[tuple[str, int], int]) -> dict:
    grouped = defaultdict(list)
    for bundle in registry.bundles.values():
        grouped[bundle.semantic_family].append(bundle)
    nodes = []
    edges = []
    for family_id in sorted(grouped):
        bundles = sorted(grouped[family_id], key=lambda item: item.revision)
        root_id = f"family:{family_id}"
        root_usage = sum(usage[(family_id, bundle.revision)] for bundle in bundles)
        nodes.append({
            "id": root_id,
            "label": family_id,
            "subtitle": f"{len(bundles)} revisions · {root_usage} replay lines",
            "depth": 0,
            "fill": "#dbeafe",
            "stroke": "#2563eb",
            "stroke_width": 1.8,
            "kind": "family",
            "details": f"{family_id}\n{len(bundles)} revisions\n{root_usage} lines in the no-model replay",
        })
        previous = root_id
        for bundle in bundles:
            node_id = f"bundle:{bundle.bundle_id}"
            count = usage[(family_id, bundle.revision)]
            family = storage.get_family(family_id, bundle.revision)["family"]
            fields = ", ".join(field["name"] for field in family["record_schema"])
            details = (
                f"{bundle.bundle_id}\nStatus: {bundle.status}\nReplay lines: {count}\n\n"
                f"Record fields:\n{fields}\n\nEvidence:\n" + "\n".join(bundle.evidence[:4])
            )
            nodes.append({
                "id": node_id,
                "label": f"@{bundle.revision}",
                "subtitle": f"{count} replay lines · {bundle.status}",
                "depth": bundle.revision,
                "fill": "#dcfce7" if count else "#f1f5f9",
                "stroke": "#16a34a" if count else "#94a3b8",
                "stroke_width": 1.6,
                "kind": "family",
                "details": details,
            })
            edges.append({"source": previous, "target": node_id, "label": ""})
            previous = node_id
    stats = f"{len(grouped)} Families · {len(registry.bundles)} revisions · green = selected in the no-model replay"
    return finish_graph("Family revision history — not a dependency DAG", nodes, edges, stats)


def build_registry_graphs(config: dict, temporary_database: Path) -> dict:
    os.environ["RESEARCH_DB"] = str(temporary_database)
    registry, issues = dag_adapter.build_dag_registry()
    if issues:
        raise RuntimeError(f"DAG adapter issues for {temporary_database}: {issues}")
    usage = replay_usage(ROOT / config["progress"], config["lines"])
    return {
        "parser": parser_graph(registry),
        "grok": grok_graph(registry, storage.list_grok()),
        "families": family_graph(registry, usage),
    }


HTML = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>R043 — DAG визуализации</title>
<style>
:root{font-family:Segoe UI,Arial,sans-serif;color:#172033;background:#f4f7fb}*{box-sizing:border-box}body{margin:0}header{padding:22px 28px 14px;background:#fff;border-bottom:1px solid #dce3ed}h1{font-size:23px;margin:0 0 8px}header p{margin:0;color:#526075;max-width:1050px;line-height:1.45}.toolbar{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:14px 28px;background:#fff;border-bottom:1px solid #dce3ed}select,button{font:inherit;padding:8px 12px;border:1px solid #cbd5e1;border-radius:8px;background:#fff;color:#172033}button{cursor:pointer}.tabs{display:flex;gap:6px}.tabs button.active{background:#172033;color:#fff;border-color:#172033}.spacer{flex:1}.stats{padding:10px 28px;font-size:13px;color:#526075;background:#eef3f9}.workspace{display:grid;grid-template-columns:minmax(0,1fr) 350px;height:calc(100vh - 215px);min-height:480px}#canvas{overflow:hidden;background:#fff;margin:14px 0 14px 14px;border:1px solid #dce3ed;border-radius:12px;touch-action:none}#canvas svg{width:100%;height:100%;display:block;user-select:none}aside{margin:14px;border:1px solid #dce3ed;border-radius:12px;background:#fff;padding:18px;overflow:auto}aside h2{font-size:16px;margin:0 0 12px}#details{white-space:pre-wrap;word-break:break-word;font:12px/1.5 Consolas,monospace;color:#334155}.hint{font-size:12px;color:#64748b;margin-bottom:14px}.node:hover rect{filter:brightness(.96)}.node.selected rect{stroke:#dc2626!important;stroke-width:3px!important}@media(max-width:900px){.workspace{grid-template-columns:1fr;height:auto}#canvas{height:65vh;margin:10px}aside{margin:10px;max-height:300px}.toolbar{padding:10px}.stats{padding:10px}}
</style>
</head>
<body>
<header><h1>R043 — деревья Grok и parser DAG</h1><p>Графы построены из сохранённых Registries. Grok: dependency → composite. Parser: envelope → payload → message. Families: история revisions, не dependency DAG. Клик по узлу показывает определение, evidence и связи.</p></header>
<div class="toolbar"><label for="registry">Registry</label><select id="registry"></select><div class="tabs" id="tabs"></div><div class="spacer"></div><button id="zoom-out">−</button><button id="zoom-in">+</button><button id="fit">Fit</button><button id="export">Export SVG</button></div>
<div class="stats" id="stats"></div>
<main class="workspace"><div id="canvas"></div><aside><h2 id="detail-title">Узел не выбран</h2><div class="hint">Колёсико — масштаб, перетаскивание — панорама. Оранжевая рамка у Grok означает повторное использование.</div><div id="details">Выберите узел на графе.</div></aside></main>
<script>
const DATA = __DATA__;
const GRAPH_NAMES = {parser:'Parser DAG',grok:'Grok DAG',families:'Families / revisions'};
const registrySelect = document.getElementById('registry');
const tabs = document.getElementById('tabs');
const canvas = document.getElementById('canvas');
let registryId = 'cisco';
let graphId = 'grok';
let scale = 1, translateX = 0, translateY = 0, viewport = null;
for (const [id,item] of Object.entries(DATA)) {
  const option = document.createElement('option'); option.value=id; option.textContent=item.label; registrySelect.appendChild(option);
}
registrySelect.value = registryId;
for (const [id,label] of Object.entries(GRAPH_NAMES)) {
  const button=document.createElement('button'); button.textContent=label; button.dataset.graph=id; button.onclick=()=>{graphId=id;render()}; tabs.appendChild(button);
}
function applyTransform(){if(viewport)viewport.setAttribute('transform',`translate(${translateX} ${translateY}) scale(${scale})`)}
function fit(){
  const svg=canvas.querySelector('svg'); if(!svg)return;
  const box=svg.viewBox.baseVal, rect=canvas.getBoundingClientRect();
  scale=Math.min(rect.width/box.width,rect.height/box.height,.95);
  translateX=(rect.width-box.width*scale)/2; translateY=(rect.height-box.height*scale)/2; applyTransform();
}
function fitWidth(){
  const svg=canvas.querySelector('svg'); if(!svg)return;
  const box=svg.viewBox.baseVal, rect=canvas.getBoundingClientRect();
  scale=Math.min(rect.width/box.width,1);
  translateX=(rect.width-box.width*scale)/2; translateY=16; applyTransform();
}
function render(){
  const graph=DATA[registryId].graphs[graphId];
  document.getElementById('stats').textContent=graph.stats;
  canvas.innerHTML=graph.svg; viewport=canvas.querySelector('.viewport');
  for(const button of tabs.children)button.classList.toggle('active',button.dataset.graph===graphId);
  for(const node of canvas.querySelectorAll('.node')){
    node.addEventListener('click',()=>{
      for(const other of canvas.querySelectorAll('.node'))other.classList.remove('selected'); node.classList.add('selected');
      const item=graph.nodes.find(item=>item.id===node.dataset.nodeId);
      document.getElementById('detail-title').textContent=item.label;
      document.getElementById('details').textContent=item.details;
    });
  }
  fitWidth();
}
registrySelect.onchange=()=>{registryId=registrySelect.value;render()};
document.getElementById('fit').onclick=fit;
document.getElementById('zoom-in').onclick=()=>{scale=Math.min(scale*1.2,12);applyTransform()};
document.getElementById('zoom-out').onclick=()=>{scale=Math.max(scale/1.2,.03);applyTransform()};
canvas.addEventListener('wheel',event=>{event.preventDefault();scale=Math.max(.03,Math.min(12,scale*(event.deltaY<0?1.1:.9)));applyTransform()},{passive:false});
let drag=null;
canvas.addEventListener('pointerdown',event=>{if(event.target.closest('.node'))return;drag={x:event.clientX,y:event.clientY,tx:translateX,ty:translateY};canvas.setPointerCapture(event.pointerId)});
canvas.addEventListener('pointermove',event=>{if(!drag)return;translateX=drag.tx+event.clientX-drag.x;translateY=drag.ty+event.clientY-drag.y;applyTransform()});
canvas.addEventListener('pointerup',()=>{drag=null});
document.getElementById('export').onclick=()=>{
  const clone=canvas.querySelector('svg').cloneNode(true); clone.querySelector('.viewport').removeAttribute('transform');
  clone.setAttribute('width',clone.viewBox.baseVal.width);clone.setAttribute('height',clone.viewBox.baseVal.height);
  const blob=new Blob(['<?xml version="1.0" encoding="UTF-8"?>'+new XMLSerializer().serializeToString(clone)],{type:'image/svg+xml'});
  const link=document.createElement('a');link.href=URL.createObjectURL(blob);link.download=`${registryId}-${graphId}.svg`;link.click();URL.revokeObjectURL(link.href);
};
render();
</script>
</body>
</html>
"""


def write_html(payload: dict, path: Path) -> None:
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(HTML.replace("__DATA__", serialized), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate standalone HTML/SVG views of saved Grok and parser DAGs.")
    parser.add_argument("--registry", choices=["all", *REGISTRIES], default="all")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "research" / "visualizations")
    parser.add_argument("--html", type=Path, default=ROOT / "research" / "043-dag-visualizations.html")
    args = parser.parse_args()
    selected = REGISTRIES if args.registry == "all" else {args.registry: REGISTRIES[args.registry]}
    payload = {}
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dag-visualizations-") as temporary:
        for registry_id, config in selected.items():
            source = ROOT / config["database"]
            copy = Path(temporary) / source.name
            shutil.copy2(source, copy)
            graphs = build_registry_graphs(config, copy)
            payload[registry_id] = {"label": config["label"], "graphs": graphs}
            for graph_id, graph in graphs.items():
                destination = args.output_dir / f"{registry_id}-{graph_id}.svg"
                destination.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + graph["svg"] + "\n", encoding="utf-8")
                print(f"WROTE {destination.relative_to(ROOT)} — {graph['stats']}")
    write_html(payload, args.html)
    print(f"WROTE {args.html.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
