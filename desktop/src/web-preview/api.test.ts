import { afterEach, expect, it, vi } from "vitest";
import { connectSession, startMinutes, startReport } from "./api";

afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("connects when the proxy starts before Whisper verification has finished", async () => {
  vi.useFakeTimers();
  try {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: false, status: 502 })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => ({ ready: true, mode: "local-experimental", apiVersion: 3 }) });
    vi.stubGlobal("fetch", fetchMock);
    const connection = connectSession();
    await vi.advanceTimersByTimeAsync(1000);
    expect(await connection).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  } finally { vi.useRealTimers(); }
});

it("rejects old or incompatible local backends during the session handshake", async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ready: true, mode: "local-experimental", apiVersion: 2 }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ ready: true, mode: "local-experimental", apiVersion: 3 }) });
  vi.stubGlobal("fetch", fetchMock);
  expect(await connectSession()).toBe(false);
  expect(await connectSession()).toBe(true);
});

it("sends only transcript ids and edited text when creating minutes", async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ jobId: "job" }) });
  vi.stubGlobal("fetch", fetchMock);
  await startMinutes("transcript", [{ id: 7, start: 4, end: 9, text: "Đã sửa" }]);
  const body = JSON.parse(fetchMock.mock.calls[0][1].body);
  expect(body).toEqual({ transcriptionJobId: "transcript", edits: [{ id: 7, text: "Đã sửa" }] });
});

it("includes document files and transcript edits in a report request", async () => {
  const fetchMock = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ jobId: "job" }) });
  vi.stubGlobal("fetch", fetchMock);
  const file = new File(["sample"], "sample.txt", { type: "text/plain" });
  await startReport([file], "transcript", [{ id: 4, start: 5, end: 9, text: "Nguồn" }]);
  const form = fetchMock.mock.calls[0][1].body as FormData;
  expect((form.get("documents") as File).name).toBe("sample.txt");
  expect(form.get("transcriptionJobId")).toBe("transcript");
  expect(JSON.parse(form.get("transcriptEdits") as string)).toEqual([{ id: 4, text: "Nguồn" }]);
});
