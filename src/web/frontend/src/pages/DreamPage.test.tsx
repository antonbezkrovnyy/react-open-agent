import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import DreamPage from "./DreamPage";

const analysis = {
  release: 14,
  trigger: "manual",
  read_only: true,
  can_apply: false,
  summary: {
    candidates: 0,
    duplicate_components: 0,
    unused_components: 0,
    missing_descriptions: 0,
    field_type_conflicts: 0,
    localization: 0,
    english_descriptions: 0,
  },
  candidates: [],
  note: "Read-only анализ",
};

const applied = {
  ...analysis,
  read_only: false,
  can_apply: true,
  application: {
    ok: true,
    recovery: {
      observations: 2,
      covered_without_model: 2,
      researched: [],
      failures: [],
      model_calls: 0,
      total_tokens: 0,
    },
    feedback: {
      ok: true,
      inbox: 0,
      extraction: { ok: true, items: [] },
      deferred: [],
    },
    compaction: {
      ok: true,
      status: "unchanged",
      version: 14,
      compaction: {
        before: { literals: 1, atoms: 1, composites: 1, parsers: 1 },
        after: { literals: 1, atoms: 1, composites: 1, parsers: 1 },
      },
    },
    localization: {
      ok: true,
      status: "unchanged",
      version: 14,
      translated: [],
      model_calls: 0,
      total_tokens: 0,
    },
    draft_cleanup: {
      ok: true,
      deleted: [{ draft_id: "d1", release: 14 }],
      skipped: [],
    },
    verification: { ok: true, covered: 2, unresolved: [] },
  },
};

function stubDreamFetch() {
  const fetchMock = vi.fn().mockImplementation(async (path: string) => ({
    ok: true,
    status: 200,
    json: async () => path === "/api/dream/apply" ? applied : analysis,
    text: async () => "",
  }));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("DreamPage apply", () => {
  it("asks for confirmation, applies Dream and shows the result", async () => {
    const fetchMock = stubDreamFetch();
    const confirmMock = vi.fn(() => true);
    vi.stubGlobal("confirm", confirmMock);
    const onApplied = vi.fn();
    render(<DreamPage onApplied={onApplied} />);

    const button = await screen.findByRole("button", { name: "Запустить Dream" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);

    expect(confirmMock).toHaveBeenCalledOnce();
    await screen.findByText("Dream passed");
    expect(fetchMock).toHaveBeenCalledWith("/api/dream/apply", expect.objectContaining({ method: "POST" }));
    expect(onApplied).toHaveBeenCalledOnce();
    expect(screen.getByText("Удалено drafts")).toBeInTheDocument();
    expect(screen.getByText("Проверено RAW")).toBeInTheDocument();
  });

  it("does not call apply when confirmation is cancelled", async () => {
    const fetchMock = stubDreamFetch();
    vi.stubGlobal("confirm", vi.fn(() => false));
    render(<DreamPage />);

    const button = await screen.findByRole("button", { name: "Запустить Dream" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);

    expect(fetchMock).not.toHaveBeenCalledWith("/api/dream/apply", expect.objectContaining({ method: "POST" }));
  });
});
