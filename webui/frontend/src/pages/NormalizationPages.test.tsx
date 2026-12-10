import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import NormalizationOverviewPage from "./NormalizationOverviewPage";
import NormalizationRegistryPage from "./NormalizationRegistryPage";
import NormalizationWorkspacePage from "./NormalizationWorkspacePage";
import type { NormalizationOverview } from "../types";

const overview: NormalizationOverview = {
  release: 5,
  parser_release: 51,
  normalization_fields: 44,
  normalization_components: 7,
  normalization_profiles: 8,
  value_sets: 3,
  lookups: 6,
  transforms: 2,
  evidence: 21,
  research: 43,
  open_feedback: 2,
  research_queue: 0,
  drafts_count: 1,
};

function apiResponse(data: unknown) {
  return { ok: true, status: 200, json: async () => data, text: async () => JSON.stringify(data) };
}

afterEach(() => vi.unstubAllGlobals());

describe("Normalization overview", () => {
  it("uses the existing Parser overview navigation pattern", async () => {
    const navigate = vi.fn();
    vi.stubGlobal("fetch", vi.fn(async () => apiResponse({ items: [] })));
    render(<NormalizationOverviewPage overview={overview} navigate={navigate} />);
    fireEvent.click(screen.getByRole("button", { name: /Поля: 44/ }));
    expect(navigate).toHaveBeenCalledWith("normalization-registry");
    expect(screen.getByText("Normalizer Registry")).toBeInTheDocument();
  });
});

describe("Normalization registry", () => {
  it("searches definitions and loads the full typed entity", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const path = String(input);
      if (path.includes("/entities/field/outcome")) return apiResponse({ ok: true, id: "outcome", entity: { name: "outcome", type: "string" } });
      return apiResponse({ ok: true, provider_mode: "lexical", items: [{ id: "outcome", name: "outcome", kind: "field", type: "string", description: "Authentication result", parser_ids: ["test.auth"], score: 1 }] });
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<NormalizationRegistryPage />);
    fireEvent.click(await screen.findByText("outcome"));
    expect(await screen.findByText(/"type": "string"/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/api/normalization/entities/field/outcome", expect.anything());
  });
});

describe("Normalization workspace", () => {
  it("keeps normalization_components in the preview contract", async () => {
    const component = { name: "shared", description: "Shared rules", inputs: [], rules: [], component_hash: "abc" };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      const path = String(input);
      if (path === "/api/parsers") return apiResponse({ items: [{ parser_id: "test.auth" }] });
      if (path === "/api/normalization/drafts") return apiResponse({ items: [] });
      if (path.includes("/api/normalization/parsers/test.auth")) return apiResponse({
        ok: true,
        parser: { parser_id: "test.auth", evidence: [{ raw: "Accepted 22 host1", expected: {} }], example: "Accepted 22 host1", record_schema: [{ name: "hash1", source: "$.hash1", type: "hex", description: "First hash code of the pair" }] },
        parser_release: 51,
        normalization_release: 5,
        output_contract: { schema_version: "schema-1", fields: [] },
        normalization: { normalization_fields: [], value_sets: [], lookups: [], transforms: [], normalization_components: [component], normalization_profiles: [] },
      });
      if (path === "/api/normalization/preview") return apiResponse({ ok: true, state_hash: "hash", parser_id: "test.auth", raw: "raw", captures: { month: "Aug" }, normalized: { event_timestamp: "2026-08-02T10:31:10+03:00" }, lineage: [{ field: "event_timestamp", value: "2026-08-02T10:31:10+03:00", source_kind: "computed", source_values: { "$.month": "Aug" }, rule: "timestamp_rule", input_type: "json", output_type: "timestamp" }], unused_captures: { hash1: "0x0" }, errors: [], fields: { event_timestamp: { description: "Event time", type: "timestamp", source: null, kind: "computed" } } });
      return apiResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);
    render(<NormalizationWorkspacePage parserId="test.auth" />);
    fireEvent.click(await screen.findByRole("button", { name: "Evidence 1" }));
    fireEvent.click(screen.getByRole("button", { name: "Preview normalization" }));
    await waitFor(() => {
      const previewCall = fetchMock.mock.calls.find(([path]) => String(path) === "/api/normalization/preview");
      expect(previewCall).toBeDefined();
      const body = JSON.parse(String(previewCall?.[1]?.body)) as { normalization_components: unknown[] };
      expect(body.normalization_components).toEqual([component]);
    });
    expect(await screen.findByText("Event time")).toBeInTheDocument();
    expect(screen.getByText("Aug")).toBeInTheDocument();
    expect(screen.queryByText("timestamp_rule")).not.toBeInTheDocument();
    fireEvent.click(screen.getByText("event_timestamp"));
    expect(await screen.findByText("timestamp_rule")).toBeInTheDocument();
    expect(screen.getByText("Исходный тип")).toBeInTheDocument();
    expect(screen.getByText("Конечный тип")).toBeInTheDocument();
    expect(screen.getByText("First hash code of the pair")).toBeInTheDocument();
    expect(screen.getByText(/В активном NormalizationProfile нет правила нормализации/)).toBeInTheDocument();
  });
});
