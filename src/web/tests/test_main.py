import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from web.server.main import create_app
from web.server.registry import RegistryService
from parser_agent.domain import Literal, ParserDefinition


class FakeService:
    snapshot = SimpleNamespace(version=14)

    def overview(self):
        return {"release": 14, "summary": {"covered": 1763, "total": 1763, "model_calls": 0}}

    def events(self, **kwargs):
        return {"total": 1, "offset": 0, "limit": 50, "items": [{"line": 1, "title": "ASA event"}]}

    def event(self, line):
        if line != 1:
            return None
        return {"line": 1, "title": "ASA event", "residual": ""}

    def parsers(self):
        return {"items": [{"parser_id": "cisco.asa.event", "count": 1}]}

    def components(self, kind="", query=""):
        return {"total": 1, "items": [{"kind": "atom", "name": "IPV4"}]}

    def quality(self):
        return {"totals": {"events": 1763, "issues": 0}, "parsers": []}

    def parser_detail(self, parser_id):
        return {"parser_id": parser_id, "components": [], "output_contract": {"parser_id": parser_id, "schema_version": "contract-1", "outcomes": ["parsed", "rejected"], "fields": []}}

    def drafts(self):
        return {"items": []}

    def draft(self, draft_id):
        return None

    def diff(self, draft_id):
        return {"ok": True, "draft_id": draft_id, "counts": {"added": 1}, "entries": []}

    def tree(self):
        return {"families": [{"kind": "family", "name": "custom", "children": [{"kind": "parser", "name": "custom.event", "children": []}]}], "components": [{"kind": "composite", "name": "ROOT", "children": [{"kind": "atom", "name": "WORD", "children": []}]}]}

    def connection_info(self):
        return {"current": "postgresql+psycopg://parser:***@localhost/registry", "databases": ["postgresql+psycopg://parser:secret@localhost/registry"]}

    def connect(self, database_url):
        if not database_url.startswith("postgresql+psycopg://"):
            raise ValueError("PARSER_DATABASE_URL must use postgresql+psycopg")
        return self.connection_info()

    def execute(self, raw):
        return {"status": "parsed", "dispatch_status": "covered", "ok": True, "raw": raw, "error": None, "result": {"parser_id": "custom.event", "captures": {"message": raw}, "residual": ""}}

    def advisor_chat(self, message, raw, work):
        return {"ok": True, "text": "Используйте существующие компоненты"}

    def preview(self, definitions, raw, parser_id=None, component_name=None):
        return {"state_hash": "work-1", "result": {"ok": True, "captures": {"value": raw}, "residual": ""}}

    def normalization_preview(self, definitions, raw, parser_id, context):
        return {
            "ok": True,
            "state_hash": "normalization-1",
            "parser_id": parser_id,
            "raw": raw,
            "captures": {"username": "ekoz", "src_ip": "192.168.1.2", "src_port": "8080"},
            "normalized": {"username": "ekoz", "outcome": "success"},
            "lineage": [{"field": "outcome", "value": "success", "source_kind": "constant", "rule": "accepted_outcome", "evidence": [raw]}],
            "unused_captures": {},
            "errors": [],
            "fields": {"outcome": {"description": "Authentication result", "type": "string", "source": "success", "kind": "constant"}},
        }

    def normalization_suggest(self, message, raw, parser_id, work, context):
        return {"ok": True, "text": "Предложен reuse", "work": work, "changes": [], "model_metrics": {"model_calls": 1, "total_tokens": 10}}

    def fields(self, query="", mode="hybrid"):
        return {"mode": mode, "items": [{"name": "outcome", "type": "string", "description": "Authentication result", "aliases": [], "examples": ["success"], "value_set": "auth_outcome", "parser_ids": ["solaris.sshd.accepted_publickey", "solaris.sshd.failed_password"]}]}

    def next_components(self, definitions, raw, parser_id=None, component_name=None):
        return {"input": raw, "matched_current": "", "residual": raw, "complete": True, "done": False, "items": [{"name": "SP", "kind": "literal", "matched": " "}]}

    def dream_report(self, trigger="manual"):
        return {"release": 14, "trigger": trigger, "read_only": True, "can_apply": False, "summary": {"candidates": 1}, "candidates": [{"candidate_id": "DREAM-001", "kind": "duplicate_components"}]}

    def dream_replay(self):
        return {"ok": True, "issues": [], "evidence": 1763, "read_only": True, "changed": False}

    def dream_apply(self):
        return {"read_only": False, "can_apply": True, "application": {"ok": True}}

    def search_components(self, query, mode="hybrid"):
        return {"mode": mode, "items": [{"name": "WORD", "kind": "atom", "score": 1.0}]}

    def probe_components(self, raw):
        return {"items": [{"name": "WORD_EVENT", "matched": raw, "span": [0, len(raw)]}], "complete": True, "errors": []}

    def analyze(self, raw, codec=None, path="/message", include_advisor=False):
        result = {"status": "unknown", "input": raw, "families": [], "parsers": [], "components": [], "recommendation": "Новая ветка"}
        if include_advisor:
            result["advisor"] = "Заключение"
        return result

    def releases(self):
        return {"items": [{"version": 14, "active": True}]}

    def release(self, version):
        return {"version": version, "active": True, "snapshot": {"parsers": []}}

    def release_diff(self, version):
        return {"ok": True, "draft_id": f"release:{version}", "counts": {"added": 1}, "entries": [{"kind": "parser", "name": "custom.event", "status": "added", "before": None, "after": {}}]}

    def export_pack_yaml(self, parser_id=None, family=None):
        if parser_id == "missing.event" or family == "missing":
            return None
        mode = "parser" if parser_id else "family"
        selected = parser_id or family
        return f"pack_format: parser-pack-v1\nselection:\n  mode: {mode}\n  {mode}: {selected}\n"

    def research(self):
        return {"items": [{"id": 1, "decision": "new_branch", "essence": "Event"}]}

    def research_detail(self, research_id):
        return {"id": research_id, "response": {"decision": "new_branch"}, "report": {"essence": "Event"}}

    def feedback(self, agent=None, target_agent="", status=None, category="", query="", own_only=False):
        return {"items": [{"id": 1, "agent": agent or "parser", "status": "resolved", "blocking": False}], "total": 1, "categories": ["example"]}

    def resolve_feedback(self, feedback_id, resolution):
        return {"ok": True, "id": feedback_id}


class FakeNormalizationService:
    def requirements(self, status="", parser_id=""):
        return {"items": [{"requirement_id": "req1", "parser_id": parser_id or "test.auth", "field": "count", "status": "evidence_validated", "revision": 1}], "total": 1}

    def create_requirement(self, payload):
        return {"ok": True, "requirement": {"requirement_id": "req1", **payload, "status": "evidence_validated", "revision": 1}}

    def requirement(self, requirement_id):
        return {"requirement_id": requirement_id, "status": "evidence_validated", "revision": 1}

    def requirement_action(self, requirement_id, action, note=""):
        return {"ok": True, "requirement": {"requirement_id": requirement_id, "status": action, "revision": 2}}

    def overview(self):
        return {"release": 0, "parser_release": 51, "normalization_fields": 8, "normalization_profiles": 2, "drafts_count": 0}

    def parser_detail(self, parser_id):
        return {
            "ok": True,
            "parser": {"parser_id": parser_id, "evidence": [{"raw": "accepted raw", "expected": {}}]},
            "parser_release": 51,
            "normalization_release": 0,
            "normalization": {"normalization_fields": [], "lookups": [], "transforms": [], "normalization_profiles": []},
            "output_contract": {"schema_version": "contract-1", "evidence": 1, "outcomes": ["parsed", "rejected"], "fields": []},
        }

    def preview(self, definitions, raw, parser_id, context):
        result = FakeService().normalization_preview(definitions, raw, parser_id, context)
        result["component_count"] = len(definitions.get("normalization_components", []))
        return result

    def suggest(self, message, raw, parser_id, work, context):
        return FakeService().normalization_suggest(message, raw, parser_id, work, context)

    def fields(self, query="", mode="hybrid"):
        return FakeService().fields(query, mode)

    def components(self, query="", mode="hybrid"):
        return {"mode": mode, "provider_mode": "lexical", "items": [{
            "name": "network_source",
            "description": "Network source",
            "inputs": [{"name": "ip", "type": "ip", "description": "Source IP"}],
            "rules": [{"field": "source_ip"}],
            "component_hash": "abc123",
            "parser_ids": ["test.auth"],
        }]}

    def dream_report(self):
        return {"release": 0, "parser_release": 51, "read_only": True, "can_apply": False, "summary": {"candidates": 1, "duplicates": 0, "unused": 0, "stale_profiles": 0, "missing_evidence": 1, "english_descriptions": 0}, "candidates": [{"candidate_id": "NDREAM-001", "kind": "missing_evidence", "title": "Evidence gap", "entities": ["test.auth:outcome"], "reason": "Missing", "action": "Add Evidence", "parser_ids": ["test.auth"], "references": {}}]}

    def dream_suggest(self, candidate_id):
        return {"ok": True, "text": f"Предложение для {candidate_id}"}

    def dream_replay(self):
        return {"ok": True, "issues": [], "evidence": 64, "normalization_evidence": 6, "read_only": True, "changed": False}

    def dream_send_to_parser(self, candidate_id):
        if candidate_id == "NDREAM-EXTRACT":
            return {"ok": True, "feedback_id": 42, "target_agent": "parser", "candidate_id": candidate_id, "parser_id": "test.auth"}
        return {"ok": False, "error": "not_parser_responsibility", "candidate_id": candidate_id}

    def save(self, work):
        return {"ok": True, "draft_id": "n1", "base_release": 0, "parser_release": 51}

    def drafts(self):
        return {"items": []}

    def draft(self, draft_id):
        return None

    def diff(self, draft_id):
        return {"ok": True, "draft_id": draft_id, "counts": {"added": 1}, "entries": []}

    def validate(self, draft_id):
        return {"ok": True, "issues": [], "evidence": 0, "normalization_evidence": 1}

    def publish(self, draft_id):
        return {"ok": True, "draft_id": draft_id, "version": 1, "status": "published"}

    def refresh(self):
        pass

    def entities(self, kind, query="", mode="hybrid"):
        return {"ok": True, "items": [{"id": "outcome", "name": "outcome", "kind": kind, "parser_ids": ["test.auth"]}], "provider_mode": mode}

    def entity(self, kind, entity_id):
        return {"ok": True, "kind": kind, "id": entity_id, "entity": {"name": entity_id}, "parser_ids": ["test.auth"]}

    def evidence_list(self, parser_id="", limit=100):
        return {"ok": True, "items": [{"evidence_id": "e1", "parser_id": parser_id or "test.auth", "raw": "raw"}], "total": 1}

    def evidence(self, evidence_id):
        return {"evidence_id": evidence_id, "parser_id": "test.auth", "raw": "raw"}

    def normalize_evidence(self, evidence_id):
        return {"ok": True, "evidence_id": evidence_id, "normalized": {"outcome": "success"}, "lineage": []}

    def research(self, parser_id="", status="", limit=100):
        return {"ok": True, "items": [{"research_id": 7, "parser_id": parser_id or "test.auth", "status": status or "completed"}], "total": 1}

    def research_detail(self, research_id):
        return {"research_id": research_id, "response": {"text": "verified"}, "response_ru": {"text": "проверено"}}

    def feedback(self, status="open", category="", query="", target_agent="", own_only=False):
        return {"ok": True, "items": [{"id": 3, "agent": "normalization", "status": status or "open", "target_agent": target_agent}], "total": 1, "categories": ["missing_context"]}

    def resolve_feedback(self, feedback_id, resolution):
        return {"ok": True, "id": feedback_id, "status": "resolved"}

    def dream_apply(self):
        return {"release": 1, "application": {"ok": True, "publication": {"ok": True, "version": 1, "status": "published"}}}

    def releases(self):
        return {"items": [{"version": 1, "active": True, "parser_release": 51, "created_at": "2026-12-10T00:00:00+00:00"}]}

    def release(self, version):
        return {"version": version, "active": True, "snapshot": {"version": version, "normalization_fields": [], "normalization_profiles": []}}

    def release_diff(self, version):
        return {"ok": True, "draft_id": f"normalization-release:{version}", "counts": {"added": 1}, "entries": []}


class WebUITest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(FakeService(), FakeNormalizationService()))

    def test_health_and_overview(self):
        self.assertEqual(self.client.get("/api/health").json(), {"ok": True, "release": 14})
        overview = self.client.get("/api/overview").json()
        self.assertEqual(overview["summary"]["covered"], 1763)
        self.assertEqual(overview["summary"]["model_calls"], 0)

    def test_events_and_event_detail(self):
        events = self.client.get("/api/events?limit=1").json()
        self.assertEqual(events["total"], 1)
        self.assertEqual(events["items"][0]["title"], "ASA event")
        self.assertEqual(self.client.get("/api/events/1").json()["residual"], "")
        self.assertEqual(self.client.get("/api/events/999").status_code, 404)

    def test_parsers_components_and_quality(self):
        self.assertEqual(self.client.get("/api/parsers").json()["items"][0]["count"], 1)
        self.assertEqual(self.client.get("/api/components?kind=atom&query=IPV4").json()["total"], 1)
        contract = self.client.get("/api/parsers/cisco.asa.event/contract").json()
        self.assertEqual(contract["schema_version"], "contract-1")
        self.assertEqual(contract["outcomes"], ["parsed", "rejected"])
        self.assertEqual(self.client.get("/api/quality").json()["totals"]["issues"], 0)

    def test_draft_lifecycle_routes(self):
        with patch("web.server.main.registry_tools.save_draft") as save:
            save.invoke.return_value = {"ok": True, "draft_id": "d1", "base_release": 14}
            created = self.client.post("/api/drafts", json={"atoms": [], "composites": [], "parsers": []})
            self.assertEqual(created.json()["draft_id"], "d1")
            updated = self.client.put("/api/drafts/d1", json={"atoms": [], "composites": [], "parsers": []})
            self.assertEqual(updated.json()["draft_id"], "d1")
            self.client.post("/api/drafts", json={"parsers": [{
                "parser_id": "test.codec", "family": "test", "layers": [],
                "required_fields": ["attempts"], "record_schema": [],
                "evidence": [{"raw": '{"attempts":2}', "expected": {"attempts": 2}}],
                "negative_evidence": ["bad"], "title": "UI title", "count": 0, "example": "UI example",
            }]})
            sent = save.invoke.call_args.args[0]
            self.assertEqual(sent["parsers"][0]["evidence"][0]["expected"]["attempts"], 2)
            self.assertNotIn("title", sent["parsers"][0])
            self.assertNotIn("count", sent["parsers"][0])
            self.assertNotIn("example", sent["parsers"][0])
        self.assertEqual(self.client.get("/api/drafts").json()["items"], [])
        self.assertEqual(self.client.get("/api/drafts/d1/diff").json()["counts"]["added"], 1)

    def test_draft_validation_errors_are_client_errors(self):
        with patch("web.server.main.registry_tools.save_draft") as save:
            save.invoke.side_effect = ValueError("invalid draft")
            created = self.client.post("/api/drafts", json={"parsers": []})
            updated = self.client.put("/api/drafts/d1", json={"parsers": []})
        self.assertEqual(created.status_code, 400)
        self.assertEqual(created.json()["detail"], "invalid draft")
        self.assertEqual(updated.status_code, 400)
        self.assertEqual(updated.json()["detail"], "invalid draft")
        with patch("web.server.main.registry_tools.save_draft") as save:
            try:
                ParserDefinition.model_validate({"parser_id": "bad", "family": "bad", "required_fields": []})
            except ValueError as error:
                save.invoke.side_effect = error
            response = self.client.post("/api/drafts", json={"parsers": []})
        self.assertEqual(response.status_code, 400)
        self.assertIn("required_fields: Нужен хотя бы один элемент", response.json()["detail"])
        self.assertIn("parser_id: Неверный формат", response.json()["detail"])

    def test_tree_endpoint(self):
        tree = self.client.get("/api/tree").json()
        self.assertEqual(tree["families"][0]["name"], "custom")
        self.assertEqual(tree["components"][0]["children"][0]["name"], "WORD")

    def test_connections_and_execute(self):
        self.assertIn("***", self.client.get("/api/connections").json()["current"])
        connected = self.client.post("/api/connections", json={"database_url": "postgresql+psycopg://parser:secret@localhost/registry"})
        self.assertEqual(connected.status_code, 200)
        self.assertEqual(self.client.post("/api/connections", json={"database_url": "sqlite:///registry"}).status_code, 400)
        executed = self.client.post("/api/execute", json={"raw": "test event"}).json()
        self.assertEqual(executed["status"], "parsed")
        self.assertEqual(executed["dispatch_status"], "covered")
        self.assertEqual(executed["raw"], "test event")
        self.assertIsNone(executed["error"])
        self.assertEqual(executed["result"]["captures"]["message"], "test event")

    def test_yaml_export_endpoint(self):
        response = self.client.get("/api/exports/parser-pack.yaml?parser_id=custom.event")
        self.assertEqual(response.status_code, 200)
        self.assertIn("application/yaml", response.headers["content-type"])
        self.assertIn("custom.event.yaml", response.headers["content-disposition"])
        self.assertIn("mode: parser", response.text)
        family = self.client.get("/api/exports/parser-pack.yaml?family=custom")
        self.assertEqual(family.status_code, 200)
        self.assertIn("mode: family", family.text)
        self.assertEqual(self.client.get("/api/exports/parser-pack.yaml?parser_id=missing.event").status_code, 404)
        self.assertEqual(self.client.get("/api/exports/parser-pack.yaml").status_code, 400)
        self.assertEqual(self.client.get("/api/exports/parser-pack.yaml?parser_id=custom.event&family=custom").status_code, 400)

    def test_workbench_routes(self):
        preview = self.client.post("/api/workbench/preview", json={"raw": "hello", "component_name": "WORD", "atoms": [], "composites": [], "parsers": []}).json()
        self.assertEqual(preview["result"]["captures"]["value"], "hello")
        next_items = self.client.post("/api/workbench/next", json={"raw": " hello", "atoms": [], "composites": [], "parsers": []}).json()
        self.assertEqual(next_items["items"][0]["name"], "SP")
        dream = self.client.get("/api/dream/report").json()
        self.assertTrue(dream["read_only"])
        self.assertFalse(dream["can_apply"])
        self.assertEqual(dream["candidates"][0]["candidate_id"], "DREAM-001")
        replay = self.client.post("/api/dream/replay").json()
        self.assertTrue(replay["ok"])
        self.assertFalse(replay["changed"])
        applied = self.client.post("/api/dream/apply").json()
        self.assertTrue(applied["application"]["ok"])
        self.assertFalse(applied["read_only"])
        self.assertEqual(self.client.post("/api/workbench/search", json={"query": "word", "mode": "hybrid"}).json()["items"][0]["name"], "WORD")
        self.assertTrue(self.client.post("/api/workbench/probe", json={"raw": "hello"}).json()["complete"])
        analysis = self.client.post("/api/workbench/analyze", json={"raw": "hello"}).json()
        self.assertEqual(analysis["status"], "unknown")
        self.assertNotIn("advisor", analysis)
        with_advisor = self.client.post("/api/workbench/analyze", json={"raw": "hello", "include_advisor": True}).json()
        self.assertEqual(with_advisor["advisor"], "Заключение")
        advisor = self.client.post("/api/advisor/chat", json={"message": "Что переиспользовать?", "raw": "hello", "work": {}}).json()
        self.assertEqual(advisor["text"], "Используйте существующие компоненты")

    def test_normalization_and_field_registry_routes(self):
        overview = self.client.get("/api/normalization/overview").json()
        self.assertEqual(overview["parser_release"], 51)
        self.assertEqual(overview["normalization_fields"], 8)
        preview = self.client.post("/api/normalization/preview", json={
            "raw": "accepted raw",
            "parser_id": "solaris.sshd.accepted_publickey",
            "parsers": [],
            "context": {"reference_time": "2026-12-04T12:00:00+03:00", "timezone": "Europe/Moscow"},
        }).json()
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["normalized"]["outcome"], "success")
        self.assertEqual(preview["lineage"][0]["source_kind"], "constant")
        suggested = self.client.post("/api/normalization/suggest", json={
            "message": "Предложи маппинг",
            "raw": "accepted raw",
            "parser_id": "solaris.sshd.accepted_publickey",
            "work": {"normalization_profiles": []},
            "context": {},
        }).json()
        self.assertTrue(suggested["ok"])
        self.assertEqual(suggested["model_metrics"]["total_tokens"], 10)
        fields = self.client.get("/api/normalization/fields?query=outcome&mode=exact").json()
        self.assertEqual(fields["items"][0]["name"], "outcome")
        self.assertEqual(len(fields["items"][0]["parser_ids"]), 2)
        components = self.client.get("/api/normalization/components?query=network&mode=hybrid").json()
        self.assertEqual(components["items"][0]["name"], "network_source")
        self.assertEqual(components["items"][0]["parser_ids"], ["test.auth"])
        source = self.client.get("/api/normalization/parsers/solaris.sshd.accepted_publickey").json()
        self.assertEqual(source["parser_release"], 51)
        self.assertNotIn("layers", source["normalization"])
        created = self.client.post("/api/normalization/drafts", json={"normalization_profiles": []}).json()
        self.assertEqual(created["draft_id"], "n1")
        self.assertEqual(self.client.get("/api/normalization/drafts/n1/diff").json()["counts"]["added"], 1)
        self.assertTrue(self.client.post("/api/normalization/drafts/n1/validate").json()["ok"])
        published = self.client.post("/api/normalization/drafts/n1/publish").json()
        self.assertEqual(published["version"], 1)
        dream = self.client.get("/api/normalization/dream/report").json()
        self.assertEqual(dream["candidates"][0]["candidate_id"], "NDREAM-001")
        dream_replay = self.client.post("/api/normalization/dream/replay").json()
        self.assertTrue(dream_replay["ok"])
        self.assertFalse(dream_replay["changed"])
        proposal = self.client.post("/api/normalization/dream/suggest", json={"candidate_id": "NDREAM-001"}).json()
        self.assertIn("NDREAM-001", proposal["text"])
        sent = self.client.post("/api/normalization/dream/send-to-parser", json={"candidate_id": "NDREAM-001"}).json()
        self.assertEqual(sent["error"], "not_parser_responsibility")
        typed_sent = self.client.post("/api/normalization/dream/send-to-parser", json={"candidate_id": "NDREAM-EXTRACT"}).json()
        self.assertEqual(typed_sent["feedback_id"], 42)
        created_requirement = self.client.post("/api/normalization/requirements", json={
            "parser_id": "test.auth", "field": "count", "expected_contract": {"type": "integer", "nullable": False},
            "evidence": {"sample_rows": ["denied 22"], "coverage": 1.0},
            "golden_tests": [{"raw": "denied 22", "expected": {"count": "22"}}],
            "impact": {"blocked_records": 1, "family_volume": 1, "consumer": "detection.count_required", "priority": "normal"},
        }).json()
        self.assertEqual(created_requirement["requirement"]["status"], "evidence_validated")
        self.assertEqual(self.client.get("/api/normalization/requirements").json()["total"], 1)
        self.assertEqual(self.client.get("/api/normalization/requirements/req1").json()["revision"], 1)
        self.assertTrue(self.client.post("/api/normalization/requirements/req1/actions", json={"action": "accept"}).json()["ok"])
        missing_parser = self.client.post("/api/normalization/preview", json={"raw": "raw", "parser_id": ""})
        self.assertEqual(missing_parser.status_code, 400)

    def test_normalization_standalone_registry_routes(self):
        preview = self.client.post("/api/normalization/preview", json={
            "raw": "accepted raw",
            "parser_id": "test.auth",
            "normalization_components": [{"name": "shared", "inputs": [], "rules": []}],
        })
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()["component_count"], 1)
        self.assertEqual(self.client.get("/api/normalization/entities/field?query=outcome").json()["items"][0]["id"], "outcome")
        self.assertEqual(self.client.get("/api/normalization/entities/field/outcome").json()["id"], "outcome")
        self.assertEqual(self.client.get("/api/normalization/evidence?parser_id=test.auth").json()["total"], 1)
        self.assertEqual(self.client.get("/api/normalization/evidence/e1").json()["evidence_id"], "e1")
        self.assertTrue(self.client.post("/api/normalization/evidence/e1/normalize").json()["ok"])
        self.assertEqual(self.client.get("/api/normalization/research").json()["items"][0]["research_id"], 7)
        self.assertEqual(self.client.get("/api/normalization/research/7").json()["response_ru"]["text"], "проверено")
        feedback = self.client.get("/api/normalization/feedback?status=open&own_only=true").json()
        self.assertEqual(feedback["items"][0]["agent"], "normalization")
        self.assertTrue(self.client.post("/api/normalization/feedback/3/resolve", json={"resolution": "verified"}).json()["ok"])
        self.assertTrue(self.client.post("/api/normalization/dream/apply").json()["application"]["ok"])
        self.assertEqual(self.client.get("/api/normalization/releases").json()["items"][0]["version"], 1)
        self.assertEqual(self.client.get("/api/normalization/releases/1").json()["version"], 1)
        self.assertEqual(self.client.get("/api/normalization/releases/1/diff").json()["counts"]["added"], 1)

    def test_releases_research_and_feedback(self):
        self.assertEqual(self.client.get("/api/releases").json()["items"][0]["version"], 14)
        self.assertEqual(self.client.get("/api/releases/14").json()["version"], 14)
        self.assertEqual(self.client.get("/api/releases/14/diff").json()["entries"][0]["name"], "custom.event")
        self.assertEqual(self.client.get("/api/research").json()["items"][0]["id"], 1)
        self.assertEqual(self.client.get("/api/research/1").json()["report"]["essence"], "Event")
        self.assertEqual(self.client.get("/api/feedback").json()["items"][0]["status"], "resolved")


class RegistryServiceTest(unittest.TestCase):
    def test_refresh_clears_observations(self):
        service = RegistryService()
        service._observations = [{"raw": "stale"}]
        service.refresh()
        self.assertIsNone(service._observations)
        self.assertIsNone(service._snapshot)

    def test_drafts_reuse_base_release_snapshot(self):
        service = RegistryService()
        records = [SimpleNamespace(
            draft_id=f"d{index}", base_release=7, status="draft", updated_at="2026-01-01",
            payload={"parsers": [{"parser_id": "test.codec", "layers": []}]},
        ) for index in range(2)]
        db = MagicMock()
        db.__enter__.return_value = db
        db.scalars.return_value.all.return_value = records
        with (
            patch("web.server.registry.registry_storage.Session", return_value=db),
            patch("web.server.registry.registry_storage.engine", return_value=MagicMock()),
            patch("web.server.registry.registry_storage.load_release", return_value=SimpleNamespace(parsers=[])) as load,
        ):
            result = service.drafts()
        self.assertEqual(load.call_count, 1)
        self.assertEqual(result["items"][0]["parser_ids"], ["test.codec"])

    @patch("parser_agent.entrypoints.dream.apply_dream")
    def test_dream_apply_uses_parser_evidence_and_refreshes(self, apply):
        service = RegistryService()
        service._snapshot = SimpleNamespace(parsers=[
            SimpleNamespace(evidence=[SimpleNamespace(raw="raw-1"), SimpleNamespace(raw="raw-2")]),
        ])
        apply.return_value = {"application": {"ok": True}}

        result = service.dream_apply()

        self.assertEqual(result["application"]["ok"], True)
        request, raws = apply.call_args.args
        self.assertEqual(request.trigger, "automatic")
        self.assertEqual(request.requested_by, "webui")
        self.assertEqual(raws, ["raw-1", "raw-2"])
        self.assertIsNone(service._snapshot)
        self.assertTrue(service._dream_lock.acquire(blocking=False))
        service._dream_lock.release()

    def test_dream_apply_rejects_concurrent_run(self):
        service = RegistryService()
        service._dream_lock.acquire()
        try:
            result = service.dream_apply()
        finally:
            service._dream_lock.release()
        self.assertEqual(result["error"], "dream_already_running")

    def test_quality_ignores_negative_evidence(self):
        service = RegistryService()
        service._snapshot = SimpleNamespace(
            literals=[],
            atoms=[],
            composites=[],
            parsers=[SimpleNamespace(
                parser_id="custom.event",
                family="custom",
                description="",
                required_fields=[],
                record_schema=[],
                evidence=[],
                negative_evidence=["not a match"],
            )],
        )
        quality = service.quality()
        self.assertEqual(quality["totals"]["events"], 0)
        self.assertEqual(quality["totals"]["issues"], 0)
        self.assertEqual(quality["issues"], [])

    def test_event_item_has_generic_evidence_contract(self):
        service = RegistryService()
        service._snapshot = SimpleNamespace(parsers=[SimpleNamespace(parser_id="custom.event", description="Пример")])
        item = service.event_item({
            "line": 1,
            "raw": "raw",
            "parser_id": "custom.event",
            "captures": {"action": "allow", "host": "example"},
            "status": "positive",
        })
        self.assertEqual(set(item), {"line", "raw", "parser_id", "title", "status"})

    def test_literal_values_are_positive_examples(self):
        service = RegistryService()
        service._snapshot = SimpleNamespace(
            literals=[Literal(name="MONTH", values=["Feb"], description="Month", negative_examples=["Foo"])],
            atoms=[],
            composites=[],
            parsers=[],
        )
        component = service.components()["items"][0]
        self.assertEqual(component["positive_examples"], ["Feb"])
        self.assertEqual(component["values"], ["Feb"])


class NormalizationServiceTest(unittest.TestCase):
    def test_solaris_preview_fields_and_diff_use_real_registry_contract(self):
        from examples.solaris_normalization import ACCEPTED, build_solaris_normalization_snapshot, solaris_release
        from normalization_agent.services.workbench import diff_snapshots, normalization_work
        from web.server.normalization_service import NormalizationRegistryService

        snapshot = build_solaris_normalization_snapshot()
        service = RegistryService()
        service._snapshot = solaris_release()
        normalization_service = NormalizationRegistryService()
        normalization_service._parser_snapshot = solaris_release()
        normalization_service._snapshot = snapshot
        client = TestClient(create_app(service, normalization_service))
        profile = next(item for item in snapshot.normalization_profiles if item.parser_id == ACCEPTED)
        case = profile.evidence[0]
        work = normalization_work(snapshot, ACCEPTED)
        response = client.post("/api/normalization/preview", json={**work, "parsers": [], "raw": case.raw, "parser_id": ACCEPTED, "context": {}})
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertTrue(preview["ok"], preview["errors"])
        self.assertEqual(preview["normalized"], case.expected)
        self.assertEqual(preview["parser_release"], 51)
        self.assertEqual(len(preview["lineage"]), 8)
        fields = client.get("/api/normalization/fields").json()["items"]
        outcome = next(item for item in fields if item["name"] == "outcome")
        self.assertEqual(len(outcome["parser_ids"]), 2)

        from normalization_agent.domain.models.registry import NormalizationSnapshot
        diff = diff_snapshots(NormalizationSnapshot(), snapshot, "normalization-test")
        expected_entities = len(snapshot.normalization_fields) + len(snapshot.lookups) + len(snapshot.normalization_profiles)
        self.assertEqual(diff["counts"], {"added": expected_entities})
        self.assertFalse(any(entry["kind"] == "parser" for entry in diff["entries"]))
        self.assertEqual({entry["kind"] for entry in diff["entries"]}, {"normalization_field", "lookup", "normalization_profile"})


if __name__ == "__main__":
    unittest.main()
