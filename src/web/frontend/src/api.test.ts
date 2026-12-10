import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { get, useApi } from "./api";
import { setLiveInterval } from "./live";

function stubFetch(init: { ok?: boolean; status?: number; json?: () => Promise<unknown>; text?: () => Promise<string> } = {}) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: init.ok ?? true,
    status: init.status ?? 200,
    json: init.json ?? (async () => ({})),
    text: init.text ?? (async () => ""),
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

describe("get", () => {
  it("returns parsed JSON", async () => {
    stubFetch({ json: async () => ({ ok: true }) });
    await expect(get("/api/x")).resolves.toEqual({ ok: true });
  });

  it("returns undefined for 204", async () => {
    stubFetch({ status: 204 });
    await expect(get("/api/x")).resolves.toBeUndefined();
  });

  it("uses the JSON detail as the error message", async () => {
    stubFetch({ ok: false, status: 400, text: async () => JSON.stringify({ detail: "bad input" }) });
    await expect(get("/api/x")).rejects.toThrow("bad input");
  });

  it("falls back to the response text", async () => {
    stubFetch({ ok: false, status: 500, text: async () => "boom" });
    await expect(get("/api/x")).rejects.toThrow("boom");
  });

  it("falls back to the HTTP status for an empty body", async () => {
    stubFetch({ ok: false, status: 503 });
    await expect(get("/api/x")).rejects.toThrow("HTTP 503");
  });

  it("sets Content-Type only when there is a body", async () => {
    const fetchMock = stubFetch();
    await get("/api/x", { method: "POST", body: "{}" });
    expect(fetchMock.mock.calls[0][1].headers).toEqual({ "Content-Type": "application/json" });
    await get("/api/x");
    expect(fetchMock.mock.calls[1][1].headers).toEqual({});
  });
});

describe("useApi", () => {
  it("loads data and reloads", async () => {
    const fetchMock = stubFetch({ json: async () => ({ value: 1 }) });
    const { result } = renderHook(() => useApi<{ value: number }>("/api/x"));
    expect(result.current.loading).toBe(true);
    await waitFor(() => expect(result.current.data).toEqual({ value: 1 }));
    expect(result.current.loading).toBe(false);
    act(() => result.current.reload());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });

  it("exposes request errors", async () => {
    stubFetch({ ok: false, status: 500, text: async () => "boom" });
    const { result } = renderHook(() => useApi("/api/x"));
    await waitFor(() => expect(result.current.error).toBe("boom"));
    expect(result.current.loading).toBe(false);
  });

  it("polls when live refresh is enabled", async () => {
    vi.useFakeTimers();
    try {
      const fetchMock = stubFetch();
      renderHook(() => useApi("/api/x"));
      await act(async () => { await Promise.resolve(); });
      expect(fetchMock).toHaveBeenCalledTimes(1);
      act(() => setLiveInterval(15000));
      await act(async () => { vi.advanceTimersByTime(15000); await Promise.resolve(); });
      expect(fetchMock).toHaveBeenCalledTimes(2);
    } finally {
      setLiveInterval(0);
      vi.useRealTimers();
    }
  });

  it("aborts the in-flight request on unmount", async () => {
    const fetchMock = stubFetch();
    const { unmount } = renderHook(() => useApi("/api/x"));
    const signal = fetchMock.mock.calls[0][1].signal as AbortSignal;
    expect(signal.aborted).toBe(false);
    unmount();
    expect(signal.aborted).toBe(true);
  });
});
