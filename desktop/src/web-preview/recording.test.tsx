// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./main";
import { openLiveRecording } from "./liveRecording";

vi.mock("./liveRecording", () => ({ openLiveRecording: vi.fn() }));

afterEach(() => { cleanup(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

function setupSystemCapture(hasAudio = true) {
  const listeners: Record<string, () => void> = {};
  const video = { kind: "video", stop: vi.fn(), addEventListener: vi.fn((type: string, callback: () => void) => { listeners[type] = callback; }) };
  const sound = { kind: "audio", stop: vi.fn(), addEventListener: vi.fn() };
  const mic = { kind: "audio", stop: vi.fn(), addEventListener: vi.fn() };
  class FakeStream {
    tracks: typeof sound[];
    constructor(tracks: typeof sound[]) { this.tracks = tracks; }
    getTracks() { return this.tracks; }
    getAudioTracks() { return this.tracks.filter(track => track.kind === "audio"); }
    getVideoTracks() { return this.tracks.filter(track => track.kind === "video"); }
  }
  const display = new FakeStream(hasAudio ? [video, sound] : [video]);
  const microphone = new FakeStream([mic]);
  const output = new FakeStream([{ kind: "audio", stop: vi.fn(), addEventListener: vi.fn() }]);
  const getDisplayMedia = vi.fn().mockResolvedValue(display);
  const getUserMedia = vi.fn().mockResolvedValue(microphone);
  const connect = vi.fn();
  const close = vi.fn().mockResolvedValue(undefined);
  const sources: FakeStream[] = [];
  class FakeAudioContext {
    state = "running";
    createMediaStreamDestination() { return { stream: output }; }
    createMediaStreamSource(source: FakeStream) { sources.push(source); return { connect }; }
    resume() { return Promise.resolve(); }
    close() { return close(); }
  }
  let recorded: FakeStream | undefined;
  class FakeRecorder {
    state = "inactive"; mimeType = "audio/webm";
    ondataavailable?: (event: { data: Blob }) => void;
    onstop?: () => void;
    constructor(source: FakeStream) { recorded = source; }
    pause() { this.state = "paused"; }
    resume() { this.state = "recording"; }
    start() { this.state = "recording"; }
    stop() { this.state = "inactive"; this.ondataavailable?.({ data: new Blob(["audio"]) }); this.onstop?.(); }
  }
  vi.stubGlobal("navigator", { mediaDevices: { getDisplayMedia, getUserMedia } });
  vi.stubGlobal("MediaStream", FakeStream);
  vi.stubGlobal("AudioContext", FakeAudioContext);
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:recording"), revokeObjectURL: vi.fn() });
  return { video, sound, mic, display, microphone, output, getDisplayMedia, getUserMedia, sources, connect, close, listeners, recorded: () => recorded };
}

it("shows speakers while recording, pauses the feed, then uses the live result for minutes", async () => {
  setupSystemCapture();
  vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ mode: "local-experimental", ready: true, apiVersion: 3 }) })));
  const feed = { pause: vi.fn(), abort: vi.fn(), finish: vi.fn(async () => "completed-live-job") };
  vi.mocked(openLiveRecording).mockResolvedValue(feed);
  const user = userEvent.setup();
  render(<App />);
  const checkbox = await screen.findByRole("checkbox", { name: "Phiên âm trực tiếp và phân biệt người nói" });
  await waitFor(() => expect((checkbox as HTMLInputElement).disabled).toBe(false));
  await user.click(checkbox);
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  await screen.findByRole("button", { name: "Dừng" });
  const onRows = vi.mocked(openLiveRecording).mock.lastCall![1];
  act(() => onRows(["A", "B", "A"].map((speaker, id) => ({ id: id+1, start: id, end: id+1, text: "Lời thoại", speaker }))));
  expect(screen.getAllByText("Người A")).toHaveLength(2);
  expect(screen.getByText("Người B")).toBeTruthy();
  expect((screen.getByRole("button", { name: "Tạo biên bản" }) as HTMLButtonElement).disabled).toBe(true);
  await user.click(screen.getByRole("button", { name: "Tạm dừng" }));
  expect(feed.pause).toHaveBeenLastCalledWith(true);
  await user.click(screen.getByRole("button", { name: "Tiếp tục" }));
  expect(feed.pause).toHaveBeenLastCalledWith(false);
  await user.click(screen.getByRole("button", { name: "Dừng" }));
  await waitFor(() => expect((screen.getByRole("button", { name: "Tạo biên bản" }) as HTMLButtonElement).disabled).toBe(false));
  expect(feed.finish).toHaveBeenCalledOnce();
  expect(screen.getByLabelText("Nghe bản ghi")).toBeTruthy();
});

it("records system audio without recording the selected video and stops when sharing ends", async () => {
  const fake = setupSystemCapture();
  const user = userEvent.setup();
  render(<App />);
  await user.selectOptions(screen.getByLabelText("Nguồn ghi âm"), "system");
  expect(screen.getByText(/ứng dụng chỉ lưu âm thanh/)).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  expect(fake.getDisplayMedia).toHaveBeenCalledWith(expect.objectContaining({ video: true, audio: true, systemAudio: "include" }));
  expect(fake.getUserMedia).not.toHaveBeenCalled();
  expect(fake.recorded()?.getTracks()).toEqual([fake.sound]);
  await act(async () => fake.listeners.ended());
  expect(fake.video.stop).toHaveBeenCalled();
  expect(fake.sound.stop).toHaveBeenCalled();
  expect(await screen.findByLabelText("Nghe bản ghi")).toBeTruthy();
  expect(screen.getByText(/Đã dừng chia sẻ màn hình/)).toBeTruthy();
});

it("mixes microphone and computer audio and releases both sources", async () => {
  const fake = setupSystemCapture();
  const user = userEvent.setup();
  render(<App />);
  await user.selectOptions(screen.getByLabelText("Nguồn ghi âm"), "both");
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  await screen.findByRole("button", { name: "Dừng" });
  expect(fake.sources).toEqual([fake.display, fake.microphone]);
  expect(fake.recorded()).toBe(fake.output);
  expect(fake.connect).toHaveBeenCalledTimes(2);
  await user.click(screen.getByRole("button", { name: "Dừng" }));
  expect(fake.video.stop).toHaveBeenCalled();
  expect(fake.sound.stop).toHaveBeenCalled();
  expect(fake.mic.stop).toHaveBeenCalled();
  expect(fake.close).toHaveBeenCalledOnce();
});

it("explains when the selected screen was shared without audio", async () => {
  const fake = setupSystemCapture(false);
  const user = userEvent.setup();
  render(<App />);
  await user.selectOptions(screen.getByLabelText("Nguồn ghi âm"), "system");
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  expect(await screen.findByText(/Chưa có âm thanh máy tính/)).toBeTruthy();
  expect(fake.video.stop).toHaveBeenCalled();
  expect(fake.recorded()).toBeUndefined();
});

it("records, pauses, resumes and stops the microphone, keeping an unload warning until export", async () => {
  const stopTrack = vi.fn();
  const capture = { getTracks: () => [{ stop: stopTrack }] };
  const getUserMedia = vi.fn().mockResolvedValue(capture);
  class FakeRecorder {
    state = "inactive";
    mimeType = "audio/webm";
    ondataavailable?: (event: { data: Blob }) => void;
    onstop?: () => void;
    onerror?: () => void;
    start() { this.state = "recording"; }
    pause() { this.state = "paused"; }
    resume() { this.state = "recording"; }
    stop() {
      this.state = "inactive";
      this.ondataavailable?.({ data: new Blob(["audio"], { type: this.mimeType }) });
      this.onstop?.();
    }
  }
  vi.stubGlobal("MediaRecorder", FakeRecorder);
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:recording"), revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  expect(getUserMedia).toHaveBeenCalledWith({ audio: true });
  await user.click(await screen.findByRole("button", { name: "Tạm dừng" }));
  await user.click(screen.getByRole("button", { name: "Tiếp tục" }));
  await user.click(screen.getByRole("button", { name: "Dừng" }));
  expect(stopTrack).toHaveBeenCalled();
  expect(await screen.findByLabelText("Nghe bản ghi")).toBeTruthy();
  expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(false);
  await user.click(screen.getByRole("button", { name: "Tải bản ghi" }));
  await waitFor(() => expect(window.dispatchEvent(new Event("beforeunload", { cancelable: true }))).toBe(true));
});

it("shows an actionable error if microphone access is denied", async () => {
  vi.stubGlobal("MediaRecorder", class {});
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia: vi.fn().mockRejectedValue(new Error("denied")) } });
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  expect(await screen.findByText(/Không thể mở microphone/)).toBeTruthy();
  expect(screen.getByRole("button", { name: "Bắt đầu ghi" })).toBeTruthy();
});

it("closes the microphone if the session is reset while permission is pending", async () => {
  const stopTrack = vi.fn();
  let resolveCapture: (value: unknown) => void = () => {};
  const getUserMedia = vi.fn(() => new Promise(resolve => { resolveCapture = resolve; }));
  vi.stubGlobal("MediaRecorder", class {});
  vi.stubGlobal("navigator", { mediaDevices: { getUserMedia } });
  vi.spyOn(window, "confirm").mockReturnValue(true);
  const user = userEvent.setup();
  render(<App />);
  await user.click(screen.getByRole("button", { name: "Bắt đầu ghi" }));
  await user.click(screen.getByRole("button", { name: "Làm trống cuộc họp" }));
  await act(async () => resolveCapture({ getTracks: () => [{ stop: stopTrack }] }));
  expect(stopTrack).toHaveBeenCalledOnce();
  expect(screen.getByRole("button", { name: "Bắt đầu ghi" })).toBeTruthy();
});
