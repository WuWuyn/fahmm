import workletUrl from "./live-audio.worklet.js?url&no-inline";
import { responseJson, type Segment } from "./api";

const headers = { "X-Fahmm-Request": "1" };

export async function openLiveRecording(stream: MediaStream, onRows: (rows: Segment[]) => void, onError: (message: string) => void) {
  const context = new AudioContext({ sampleRate: 16000 });
  const controller = new AbortController();
  let run = "";
  let node: AudioWorkletNode | undefined;
  let pending = Promise.resolve();
  let queued = 0;
  let sequence = 0;
  let failed = false;
  let acknowledge: (() => void) | undefined;
  const base = () => "/api/live/" + run;

  function closeAudio() {
    node?.disconnect();
    node?.port.close();
    if (context.state !== "closed") void context.close().catch(() => {});
  }
  function discard() {
    const id = run;
    run = "";
    if (id) void fetch("/api/live/" + id, { method: "DELETE", headers, credentials: "same-origin" }).catch(() => {});
  }
  function abort() {
    failed = true;
    controller.abort();
    acknowledge?.();
    closeAudio();
    discard();
  }
  function fail(error: unknown) {
    if (failed) return;
    abort();
    onError(error instanceof Error ? error.message : "Phiên âm trực tiếp bị gián đoạn.");
  }
  async function send(buffer: ArrayBuffer, seq: number) {
    for (let attempt = 0; ; attempt++) {
      let response: Response;
      try {
        response = await fetch(base() + "/chunks/" + seq, {
          method: "POST", body: buffer, headers: { ...headers, "Content-Type": "application/octet-stream" },
          credentials: "same-origin", signal: controller.signal,
        });
      } catch (error) {
        if (controller.signal.aborted || attempt >= 2) throw error;
        await new Promise(resolve => setTimeout(resolve, 500));
        continue;
      }
      if (response.status === 429 && attempt < 15) {
        await new Promise(resolve => setTimeout(resolve, 1000));
        continue;
      }
      const { segments } = await responseJson<{ segments: Segment[] }>(response);
      if (!failed && segments.length) onRows(segments);
      return;
    }
  }
  try {
    if (!context.audioWorklet || context.sampleRate !== 16000) throw new Error("Trình duyệt chưa hỗ trợ phiên âm trực tiếp.");
    await context.audioWorklet.addModule(workletUrl);
    const source = context.createMediaStreamSource(stream);
    node = new AudioWorkletNode(context, "fahmm-live-pcm", { channelCount: 1, channelCountMode: "explicit" });
    source.connect(node);
    // The processor only emits messages. Its audio output remains silent.
    node.connect(context.destination);
    await context.resume();
    const response = await fetch("/api/live", { method: "POST", headers, credentials: "same-origin" });
    run = (await responseJson<{ runId: string }>(response)).runId;
    node.port.onmessage = ({ data }) => {
      if (data === "finished") { acknowledge?.(); return; }
      if (failed) return;
      if (++queued > 20) { fail(new Error("Phiên âm trực tiếp không theo kịp bản ghi.")); return; }
      const seq = sequence++;
      pending = pending.then(() => failed ? undefined : send(data, seq)).catch(fail).finally(() => { queued--; });
    };
  } catch (error) {
    abort();
    throw error;
  }
  return {
    pause: (paused: boolean) => node?.port.postMessage(paused ? "pause" : "start"),
    abort,
    async finish(): Promise<string | undefined> {
      if (failed) return;
      try {
        await new Promise<void>((resolve, reject) => {
          const timer = setTimeout(() => reject(new Error("Chưa nhận được đoạn âm thanh cuối.")), 4000);
          acknowledge = () => { clearTimeout(timer); resolve(); };
          node!.port.postMessage("finish");
        });
        closeAudio();
        await pending;
        if (failed) return;
        const response = await fetch(base() + "/finish", { method: "POST", headers: { ...headers, "Content-Type": "application/json" },
          credentials: "same-origin", signal: controller.signal, body: JSON.stringify({ chunks: sequence }) });
        const { jobId } = await responseJson<{ jobId: string }>(response);
        run = "";
        return jobId;
      } catch (error) { fail(error); }
    },
  };
}
export type LiveRecording = Awaited<ReturnType<typeof openLiveRecording>>;
