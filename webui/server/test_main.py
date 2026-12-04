import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from webui.server.main import create_app
from webui.server.registry import RegistryService
from registry_schemas import Literal, ParserDefinition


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
        return {"parser_id": parser_id, "components": []}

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
        return {"status": "covered", "result": {"parser_id": "custom.event", "captures": {"message": raw}, "residual": ""}}

    def advisor_chat(self, message, raw, work):
        return {"ok": True, "text": "Используйте существующие компоненты"}

    def preview(self, definitions, raw, parser_id=None, component_name=None):
        return {"state_hash": "work-1", "result": {"ok": True, "captures": {"value": raw}, "residual": ""}}

    def next_components(self, definitions, raw, parser_id=None, component_name=None):
        return {"input": raw, "matched_current": "", "residual": raw, "complete": True, "done": False, "items": [{"name": "SP", "kind": "literal", "matched": " "}]}

    def dream_report(self):
        return {"release": 14, "read_only": True, "can_apply": False, "summary": {"candidates": 1}, "candidates": [{"candidate_id": "DREAM-001", "kind": "duplicate_components"}]}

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

    def feedback(self):
        return {"items": [{"id": 1, "status": "resolved", "blocking": False}]}


class WebUITest(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(create_app(FakeService()))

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
        self.assertEqual(self.client.get("/api/quality").json()["totals"]["issues"], 0)

    def test_draft_lifecycle_routes(self):
        with patch("webui.server.main.registry_tools.save_draft") as save:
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
        with patch("webui.server.main.registry_tools.save_draft") as save:
            save.invoke.side_effect = ValueError("invalid draft")
            created = self.client.post("/api/drafts", json={"parsers": []})
            updated = self.client.put("/api/drafts/d1", json={"parsers": []})
        self.assertEqual(created.status_code, 400)
        self.assertEqual(created.json()["detail"], "invalid draft")
        self.assertEqual(updated.status_code, 400)
        self.assertEqual(updated.json()["detail"], "invalid draft")
        with patch("webui.server.main.registry_tools.save_draft") as save:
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
        self.assertEqual(executed["status"], "covered")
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
        self.assertEqual(self.client.post("/api/workbench/search", json={"query": "word", "mode": "hybrid"}).json()["items"][0]["name"], "WORD")
        self.assertTrue(self.client.post("/api/workbench/probe", json={"raw": "hello"}).json()["complete"])
        analysis = self.client.post("/api/workbench/analyze", json={"raw": "hello"}).json()
        self.assertEqual(analysis["status"], "unknown")
        self.assertNotIn("advisor", analysis)
        with_advisor = self.client.post("/api/workbench/analyze", json={"raw": "hello", "include_advisor": True}).json()
        self.assertEqual(with_advisor["advisor"], "Заключение")
        advisor = self.client.post("/api/advisor/chat", json={"message": "Что переиспользовать?", "raw": "hello", "work": {}}).json()
        self.assertEqual(advisor["text"], "Используйте существующие компоненты")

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
        with patch("webui.server.registry.registry_storage.Session", return_value=db), patch("webui.server.registry.registry_storage.load_release", return_value=SimpleNamespace(parsers=[])) as load:
            result = service.drafts()
        self.assertEqual(load.call_count, 1)
        self.assertEqual(result["items"][0]["parser_ids"], ["test.codec"])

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


if __name__ == "__main__":
    unittest.main()
