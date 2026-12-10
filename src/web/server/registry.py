import json
import os
import re
from collections import Counter
from pathlib import Path
from threading import Lock

from parser_registry.services import runtime as registry_storage
from parser_registry.engine import conditions_match, field_type_error


ROOT = Path(__file__).resolve().parents[2]
def parser_title(parser_id: str, parser=None) -> str:
    if parser is not None and parser.description.strip() and re.search(r"[А-Яа-я]", parser.description):
        sentence = parser.description.strip().split(". ", 1)[0]
        return sentence if len(sentence) <= 140 else f"{sentence[:137]}…"
    return parser_id.replace("_", " ").replace(".", " · ")


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


class RegistryService:
    def __init__(self, progress_path: str | None = None, summary_path: str | None = None):
        self.progress_path = Path(progress_path or os.getenv(
            "PARSER_PROGRESS_PATH", str(ROOT / "research/quality-cold-replay-20261203.progress.jsonl"),
        ))
        self.summary_path = Path(summary_path or os.getenv(
            "PARSER_SUMMARY_PATH", str(ROOT / "research/quality-cold-replay-20261203.replay.summary.json"),
        ))
        self._snapshot = None
        self._observations = None
        self._summary = None
        self._dream_lock = Lock()

    @property
    def snapshot(self):
        if self._snapshot is None:
            self._snapshot = registry_storage.load_active()
        return self._snapshot

    @property
    def summary(self) -> dict:
        if self._summary is None:
            self._summary = load_json(self.summary_path, {})
        return self._summary

    def connection_info(self) -> dict:
        from sqlalchemy import text
        current = os.environ["PARSER_DATABASE_URL"]
        with registry_storage.engine().connect() as connection:
            databases = connection.execute(text(
                "SELECT datname FROM pg_database WHERE datname LIKE 'parser%' ORDER BY datname"
            )).scalars().all()
        return {
            "current": self.mask_connection(current),
            "databases": [f"postgresql+psycopg://parser:parser-local-only@127.0.0.1:55432/{name}" for name in databases],
        }

    @staticmethod
    def mask_connection(value: str) -> str:
        from urllib.parse import urlsplit, urlunsplit
        parsed = urlsplit(value)
        credentials = parsed.username or ""
        if parsed.password:
            credentials += ":***"
        host = parsed.hostname or ""
        if parsed.port:
            host += f":{parsed.port}"
        return urlunsplit((parsed.scheme, f"{credentials}@{host}", parsed.path, parsed.query, parsed.fragment))

    def connect(self, database_url: str) -> dict:
        if not database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        os.environ["PARSER_DATABASE_URL"] = database_url
        registry_storage.ensure_schema()
        self.refresh()
        return self.connection_info()

    @property
    def observations(self) -> list[dict]:
        if self._observations is None:
            rows = []
            line = 1
            for parser in self.snapshot.parsers:
                for case in parser.evidence:
                    rows.append({
                        "line": line,
                        "raw": case.raw,
                        "parser_id": parser.parser_id,
                        "captures": case.expected,
                        "residual": "",
                        "status": "positive",
                    })
                    line += 1
                for raw in parser.negative_evidence:
                    rows.append({
                        "line": line,
                        "raw": raw,
                        "parser_id": parser.parser_id,
                        "captures": {},
                        "residual": raw,
                        "status": "negative",
                    })
                    line += 1
            self._observations = rows
        return self._observations

    def parser(self, parser_id: str):
        return next((item for item in self.snapshot.parsers if item.parser_id == parser_id), None)

    def overview(self) -> dict:
        quality = self.quality()
        return {
            "release": self.snapshot.version,
            "summary": {
                "total": self.summary.get("total_lines", len(self.observations)),
                "covered": self.summary.get("covered_this_run", len(self.observations)),
                "model_calls": self.summary.get("model_calls", 0),
                "total_tokens": self.summary.get("total_tokens", 0),
                "duration_seconds": self.summary.get("duration_seconds"),
            },
            "families": len({parser.family for parser in self.snapshot.parsers}),
            "parsers": len(self.snapshot.parsers),
            "literals": len(self.snapshot.literals),
            "atoms": len(self.snapshot.atoms),
            "composites": len(self.snapshot.composites),
            "semantic_embeddings": registry_storage.semantic_count(),
            "quality": quality["totals"],
            "family_usage": quality["parsers"],
            "evidence_total": len(self.observations),
            "recent_releases": self.releases()["items"][:5],
            "recent_changes": self.release_diff(self.snapshot.version)["entries"][:10] if self.snapshot.version > 1 else [],
            "drafts_count": len(self.drafts()["items"]),
            "open_feedback": registry_storage.feedback_counts()["open_feedback"],
        }

    def event_item(self, row: dict) -> dict:
        return {
            "line": row["line"],
            "raw": row["raw"],
            "parser_id": row["parser_id"],
            "title": parser_title(row["parser_id"], self.parser(row["parser_id"])),
            "status": row.get("status"),
        }

    def events(self, offset: int = 0, limit: int = 50, query: str = "", parser_id: str = "", family: str = "", status: str = "") -> dict:
        rows = self.observations
        if status:
            rows = [row for row in rows if row["status"] == status]
        if parser_id:
            rows = [row for row in rows if row["parser_id"] == parser_id]
        if family:
            rows = [row for row in rows if self.parser(row["parser_id"]).family == family]
        normalized = query.strip().lower()
        if normalized:
            rows = [row for row in rows if normalized in json.dumps(row, ensure_ascii=False).lower()]
        total = len(rows)
        selected = rows[offset:offset + limit]
        return {
            "total": total,
            "offset": offset,
            "limit": limit,
            "items": [self.event_item(row) for row in selected],
        }

    def event(self, line: int) -> dict | None:
        row = next((item for item in self.observations if item["line"] == line), None)
        if row is None:
            return None
        parser = self.parser(row["parser_id"])
        return {
            **self.event_item(row),
            "raw": row["raw"],
            "captures": row.get("captures", {}),
            "residual": row.get("residual", ""),
            "parser": self.parser_item(parser),
        }

    def parser_item(self, parser) -> dict:
        count = sum(row["parser_id"] == parser.parser_id for row in self.observations)
        return {
            "parser_id": parser.parser_id,
            "title": parser_title(parser.parser_id, parser),
            "family": parser.family,
            "description": parser.description,
            "count": count,
            "required_fields": parser.required_fields,
            "record_schema": [field.model_dump(mode="json") for field in parser.record_schema],
            "layers": [layer.model_dump(mode="json") for layer in parser.layers],
            "applicability": [condition.model_dump(mode="json") for condition in parser.applicability],
            "example": parser.evidence[0].raw if parser.evidence else None,
            "evidence": [case.model_dump(mode="json") for case in parser.evidence],
            "negative_evidence": parser.negative_evidence,
        }

    def parsers(self) -> dict:
        return {"items": [self.parser_item(parser) for parser in self.snapshot.parsers]}

    def refresh(self):
        self._snapshot = None
        self._observations = None
        self._summary = None

    def drafts(self) -> dict:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            records = session.scalars(
                select(registry_storage.DraftRecord)
                .where(registry_storage.DraftRecord.status == "draft")
                .order_by(registry_storage.DraftRecord.updated_at.desc())
            ).all()
        items = []
        base_snapshots = {}
        for record in records:
            if record.base_release not in base_snapshots:
                base_snapshots[record.base_release] = registry_storage.load_release(record.base_release)
            base = base_snapshots[record.base_release]
            base_parsers = {parser.parser_id: parser.model_dump(mode="json") for parser in base.parsers} if base else {}
            parser_ids = [
                parser["parser_id"] for parser in record.payload.get("parsers", [])
                if base_parsers.get(parser["parser_id"]) != parser
            ]
            items.append({
                "draft_id": record.draft_id,
                "base_release": record.base_release,
                "status": record.status,
                "updated_at": record.updated_at,
                "parser_ids": parser_ids,
            })
        return {"items": items}

    def draft(self, draft_id: str) -> dict | None:
        return registry_storage.get_draft(draft_id)

    def parser_detail(self, parser_id: str) -> dict | None:
        parser = self.parser(parser_id)
        if parser is None:
            return None
        required = {layer.composite for layer in parser.layers if layer.composite}
        components = {item.name: item for item in self.snapshot.composites}
        expanded = set(required)
        pending = list(required)
        while pending:
            name = pending.pop()
            composite = components.get(name)
            if composite is None:
                continue
            for dependency in composite.dependencies:
                if dependency not in expanded:
                    expanded.add(dependency)
                    pending.append(dependency)
        component_items = self.components()["items"]
        from parser_registry.domain.contracts import parser_output_contract
        return {
            **self.parser_item(parser),
            "family_description": self.snapshot.family_descriptions.get(parser.family, ""),
            "components": [item for item in component_items if item["name"] in expanded],
            "output_contract": parser_output_contract(parser, self.snapshot.version).model_dump(mode="json"),
        }

    def diff(self, draft_id: str) -> dict:
        draft = self.draft(draft_id)
        if draft is None:
            return {"ok": False, "error": "draft_not_found", "draft_id": draft_id}
        return self.diff_snapshots(self.snapshot, draft["snapshot"], draft_id)

    @staticmethod
    def diff_snapshots(active, candidate, identifier: str) -> dict:
        entries = []
        groups = (
            ("literal", active.literals, candidate.literals),
            ("atom", active.atoms, candidate.atoms),
            ("composite", active.composites, candidate.composites),
            ("parser", active.parsers, candidate.parsers),
        )
        for kind, before_items, after_items in groups:
            before_map = {item.name if kind != "parser" else item.parser_id: item for item in before_items}
            after_map = {item.name if kind != "parser" else item.parser_id: item for item in after_items}
            for name in sorted(set(before_map) | set(after_map)):
                before = before_map.get(name)
                after = after_map.get(name)
                if before is None:
                    status = "added"
                elif after is None:
                    status = "removed"
                elif before.model_dump(mode="json") != after.model_dump(mode="json"):
                    status = "changed"
                else:
                    continue
                entries.append({
                    "kind": kind,
                    "name": name,
                    "status": status,
                    "before": before.model_dump(mode="json") if before else None,
                    "after": after.model_dump(mode="json") if after else None,
                })
        counts = Counter(entry["status"] for entry in entries)
        return {"ok": True, "draft_id": identifier, "counts": dict(counts), "entries": entries}

    def release_diff(self, version: int) -> dict:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            previous = session.scalar(select(registry_storage.ReleaseRecord).where(registry_storage.ReleaseRecord.version == version - 1))
            current = session.scalar(select(registry_storage.ReleaseRecord).where(registry_storage.ReleaseRecord.version == version))
        if current is None:
            return {"ok": False, "error": "release_not_found", "version": version}
        if previous is None:
            return {"ok": True, "draft_id": f"release:{version}", "counts": {}, "entries": []}
        from parser_registry.domain import RegistrySnapshot
        before = RegistrySnapshot.model_validate(previous.payload)
        after = RegistrySnapshot.model_validate(current.payload)
        return self.diff_snapshots(before, after, f"release:{version}")

    def execute(self, raw: str) -> dict:
        from parser_registry.engine import execute_observation
        return execute_observation(self.snapshot, raw)

    def preview(self, definitions: dict, raw: str, parser_id: str | None = None, component_name: str | None = None) -> dict:
        from parser_registry.services import workbench as registry_workbench
        return registry_workbench.preview(self.snapshot, definitions, raw, parser_id, component_name)

    def next_components(self, definitions: dict, raw: str, parser_id: str | None = None, component_name: str | None = None) -> dict:
        from parser_registry.services import workbench as registry_workbench
        return registry_workbench.next_components(self.snapshot, definitions, raw, parser_id, component_name)

    def dream_report(self, trigger: str = "manual") -> dict:
        from parser_registry.services.dream import DreamRequest
        return registry_storage.run_dream(DreamRequest(trigger=trigger, requested_by="webui"))

    def dream_replay(self) -> dict:
        from parser_registry.engine import validate_snapshot
        report = validate_snapshot(self.snapshot)
        return {**report, "read_only": True, "changed": False}

    def dream_apply(self) -> dict:
        if not self._dream_lock.acquire(blocking=False):
            return {"ok": False, "error": "dream_already_running", "read_only": False, "can_apply": True}
        try:
            from parser_registry.entrypoints.dream import apply_dream
            from parser_registry.services.dream import DreamRequest

            raws = [case.raw for parser in self.snapshot.parsers for case in parser.evidence]
            return apply_dream(
                DreamRequest(trigger="automatic", requested_by="webui"),
                raws,
            )
        finally:
            self._dream_lock.release()
            self.refresh()

    def search_components(self, query: str, mode: str = "hybrid") -> dict:
        from parser_registry.services import workbench as registry_workbench
        return registry_workbench.search_components(self.snapshot, query, mode)

    def probe_components(self, raw: str) -> dict:
        from parser_registry.services import workbench as registry_workbench
        return registry_workbench.probe_components(self.snapshot, raw)

    def analyze(self, raw: str, codec: str | None = None, path: str = "/message", include_advisor: bool = False) -> dict:
        from parser_registry.services import workbench as registry_workbench
        result = registry_workbench.analyze(self.snapshot, raw, codec, path)
        if result.get("input_error"):
            result["advisor_error"] = result["input_error"]
            return result
        if not include_advisor:
            return result
        advisor = self.advisor_chat(
            "Проанализируй RAW для построения parser. Укажи похожие Family/parsers, что можно переиспользовать и что нужно подтвердить документацией.",
            result["input"],
            {},
        )
        if advisor["ok"]:
            result["advisor"] = advisor["text"]
        else:
            result["advisor_error"] = advisor["error"]
        return result

    def advisor_chat(self, message: str, raw: str, work: dict) -> dict:
        from . import advisor
        try:
            return advisor.chat(message, raw, work)
        except Exception as error:
            return {"ok": False, "error": f"{type(error).__name__}: {error}"}

    def tree(self) -> dict:
        components = {
            item.name: item
            for item in [*self.snapshot.literals, *self.snapshot.atoms, *self.snapshot.composites]
        }

        def component_node(name: str, path: tuple[str, ...], expanded: set[str]):
            item = components[name]
            kind = "literal" if item in self.snapshot.literals else "atom" if item in self.snapshot.atoms else "composite"
            shared = name in path or name in expanded
            expanded.add(name)
            children = []
            if kind == "composite" and not shared:
                children = [component_node(dependency, (*path, name), expanded) for dependency in item.dependencies]
            return {
                "kind": kind,
                "name": name,
                "description": item.description,
                "syntax": getattr(item, "syntax", None),
                "shared": shared,
                "children": children,
            }

        families = []
        for family, description in self.snapshot.family_descriptions.items():
            parsers = []
            for parser in self.snapshot.parsers:
                if parser.family != family:
                    continue
                layers = []
                for layer in parser.layers:
                    children = []
                    if layer.composite:
                        children = [component_node(layer.composite, (parser.parser_id, layer.id), set())]
                    layers.append({
                        "kind": "layer",
                        "name": layer.id,
                        "description": f"{layer.kind} · {layer.mode}",
                        "source": layer.source.model_dump(mode="json") if hasattr(layer.source, "model_dump") else layer.source,
                        "children": children,
                    })
                parsers.append({
                    "kind": "parser",
                    "name": parser.parser_id,
                    "description": parser.description,
                    "count": sum(row["parser_id"] == parser.parser_id for row in self.observations),
                    "children": layers,
                })
            families.append({
                "kind": "family",
                "name": family,
                "description": description,
                "count": sum(parser["count"] for parser in parsers),
                "children": parsers,
            })
        composite_names = {item.name for item in self.snapshot.composites}
        nested = {
            dependency
            for item in self.snapshot.composites
            for dependency in item.dependencies
            if dependency in composite_names
        }
        roots = [item for item in self.snapshot.composites if item.name not in nested]
        if not roots:
            roots = list(self.snapshot.composites)
        return {
            "families": families,
            "components": [component_node(item.name, (), set()) for item in roots],
        }

    def releases(self) -> dict:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            records = session.scalars(select(registry_storage.ReleaseRecord).order_by(registry_storage.ReleaseRecord.version.desc())).all()
        return {"items": [{
            "version": record.version,
            "created_at": record.created_at,
            "active": record.version == self.snapshot.version,
            "parsers": len(record.payload.get("parsers", [])),
            "literals": len(record.payload.get("literals", [])),
            "atoms": len(record.payload.get("atoms", [])),
            "composites": len(record.payload.get("composites", [])),
        } for record in records]}

    def release(self, version: int) -> dict | None:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            record = session.scalar(select(registry_storage.ReleaseRecord).where(registry_storage.ReleaseRecord.version == version))
        if record is None:
            return None
        return {
            "version": record.version,
            "created_at": record.created_at,
            "active": record.version == self.snapshot.version,
            "snapshot": record.payload,
        }

    def export_pack_yaml(self, parser_id: str | None = None, family: str | None = None) -> str | None:
        from parser_registry.services.pack import export_pack
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            research_records = session.scalars(select(registry_storage.ResearchRecord).order_by(registry_storage.ResearchRecord.id)).all()
        return export_pack(self.snapshot, research_records, registry_storage.list_feedback(None), parser_id=parser_id, family=family)

    def research(self) -> dict:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            records = session.scalars(select(registry_storage.ResearchRecord).order_by(registry_storage.ResearchRecord.id.desc())).all()
        items = []
        for record in records:
            report = record.report_ru or record.report or {}
            response = record.response_ru or record.response
            items.append({
                "id": record.id,
                "created_at": record.created_at,
                "decision": response.get("decision"),
                "parser_id": response.get("parser_id"),
                "log_description": response.get("log_description"),
                "reason": response.get("reason"),
                "essence": report.get("essence"),
                "structure_count": len(report.get("structure", [])),
                "schema_count": len(report.get("record_schema", [])),
                "uncertainties": report.get("uncertainties", []),
            })
        return {"items": items}

    def research_detail(self, research_id: int) -> dict | None:
        from sqlalchemy import select
        with registry_storage.Session(registry_storage.engine()) as session:
            record = session.scalar(select(registry_storage.ResearchRecord).where(registry_storage.ResearchRecord.id == research_id))
        if record is None:
            return None
        return {
            "id": record.id,
            "created_at": record.created_at,
            "response": record.response_ru or record.response,
            "report": record.report_ru if record.report_ru is not None else record.report,
        }

    def feedback(self, agent: str | None = None, target_agent: str = "", status: str | None = None, category: str = "", query: str = "", own_only: bool = False) -> dict:
        items = registry_storage.list_feedback(status, agent=agent, target_agent=target_agent, category=category, query=query, inbox=not own_only)
        return {
            "items": items,
            "total": len(items),
            "categories": sorted({item["category"] for item in items}),
        }

    def resolve_feedback(self, feedback_id: int, resolution: str) -> dict:
        if not resolution.strip():
            return {"ok": False, "error": "resolution_required"}
        return registry_storage.resolve_feedback(feedback_id, resolution.strip())

    def components(self, kind: str = "", query: str = "") -> dict:
        items = []
        for component_kind, components in (
            ("literal", self.snapshot.literals),
            ("atom", self.snapshot.atoms),
            ("composite", self.snapshot.composites),
        ):
            for component in components:
                if kind and component_kind != kind:
                    continue
                text = json.dumps(component.model_dump(mode="json"), ensure_ascii=False).lower()
                if query.strip() and query.strip().lower() not in text:
                    continue
                items.append({
                    "kind": component_kind,
                    "name": component.name,
                    "description": component.description,
                    "syntax": getattr(component, "syntax", None),
                    "pattern": getattr(component, "pattern", None),
                    "values": getattr(component, "values", None),
                    "dependencies": getattr(component, "dependencies", {}),
                    "positive_examples": getattr(component, "positive_examples", getattr(component, "values", [])),
                    "negative_examples": component.negative_examples,
                })
        return {"total": len(items), "items": items}

    def quality(self) -> dict:
        totals = Counter(events=0)
        parser_rows = {}
        issues = []
        for row in self.observations:
            if row["status"] != "positive":
                continue
            parser = self.parser(row["parser_id"])
            captures = row.get("captures", {})
            totals["events"] += 1

            def add(kind: str, field: str | None = None):
                totals[kind] += 1
                issues.append({
                    "kind": kind,
                    "line": row["line"],
                    "parser_id": parser.parser_id,
                    "field": field,
                    "raw": row["raw"],
                })

            if row.get("residual"):
                add("residual")
            if not captures:
                add("empty_captures")
            for name, value in captures.items():
                if value is None or value == "":
                    add("empty_values", name)
                if isinstance(value, str) and value not in row["raw"]:
                    add("not_in_raw", name)
            for name in parser.required_fields:
                if name not in captures or captures[name] in (None, ""):
                    add("missing_required", name)
            schema = {field.name: field for field in parser.record_schema}
            for name in captures:
                if name not in schema:
                    add("undocumented", name)
            for field in parser.record_schema:
                if field.name not in captures:
                    if field.required_when and conditions_match(captures, field.required_when):
                        add("conditional_missing", field.name)
                    continue
                value = captures[field.name]
                if field.category == "static" and value != field.value:
                    add("static_mismatch", field.name)
                if field.allowed_when and not conditions_match(captures, field.allowed_when):
                    add("forbidden_field", field.name)
                if field_type_error(field, value):
                    add("type_errors", field.name)
            current = parser_rows.setdefault(parser.parser_id, {
                "parser_id": parser.parser_id,
                "title": parser_title(parser.parser_id, parser),
                "count": 0,
                "keysets": set(),
            })
            current["count"] += 1
            current["keysets"].add(tuple(sorted(captures)))
        totals["issues"] = sum(totals[name] for name in (
            "residual", "empty_captures", "empty_values", "not_in_raw", "missing_required",
            "undocumented", "conditional_missing", "static_mismatch", "forbidden_field", "type_errors",
        ))
        return {
            "totals": dict(totals),
            "issues": issues[:100],
            "by_kind": dict(Counter(issue["kind"] for issue in issues)),
            "parsers": [{
                **{key: value for key, value in item.items() if key != "keysets"},
                "keysets": len(item["keysets"]),
            } for item in parser_rows.values()],
        }
