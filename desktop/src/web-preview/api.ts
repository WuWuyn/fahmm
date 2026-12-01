export type Segment = { speaker?: string | null; id: number; start: number; end: number; text: string };
export type JobResult = { segments?: Segment[]; duration?: number; draft?: string; report?: string; factCount?: number; warningCount?: number };
type JobStatus = { state: string; result?: JobResult; error?: string };

export async function responseJson<T>(response: Response): Promise<T> {
  if (!response.ok) {
    if (response.status === 401) throw new Error("Phiên đã hết hạn. Hãy tạo phiên mới và tải lại dữ liệu.");
    const body = await response.json().catch(() => ({})) as { error?: string };
    throw new Error(body.error || "Không thể kết nối hoặc xử lý yêu cầu. Hãy thử lại.");
  }
  return await response.json() as T;
}

let sessionConnection: Promise<boolean> | null = null;
export function connectSession(): Promise<boolean> {
  if (!sessionConnection) {
    sessionConnection = (async () => {
      try {
        const open = () => fetch("/api/session", { credentials: "same-origin", cache: "no-store" });
        let response = await open();
        // nginx can be ready while the backend is still verifying Whisper's large weights.
        for (const delay of [1000, 2000, 4000, 8000, 15000]) {
          if (![502, 503, 504].includes(response.status)) break;
          await new Promise(resolve => setTimeout(resolve, delay));
          response = await open();
        }
        const result = await responseJson<{ ready?: boolean; mode?: string; apiVersion?: number }>(response);
        return result.ready === true && result.mode === "local-experimental" && result.apiVersion === 3;
      } catch { return false; }
    })().finally(() => { sessionConnection = null; });
  }
  return sessionConnection;
}

export async function startTranscription(audio: Blob, fileName: string): Promise<string> {
  const data = new FormData();
  data.append("audio", audio, fileName);
  const response = await fetch("/api/transcriptions", { method: "POST", body: data, credentials: "same-origin", headers: { "X-Fahmm-Request": "1" } });
  return (await responseJson<{ jobId: string }>(response)).jobId;
}

export async function startMinutes(transcriptionJobId: string, segments: Segment[]): Promise<string> {
  const edits = segments.map(({ id, text }) => ({ id, text }));
  const response = await fetch("/api/minutes", { method: "POST", credentials: "same-origin", headers: { "X-Fahmm-Request": "1", "Content-Type": "application/json" }, body: JSON.stringify({ transcriptionJobId, edits }) });
  return (await responseJson<{ jobId: string }>(response)).jobId;
}

export async function startReport(files: File[], transcriptionJobId: string, segments: Segment[]): Promise<string> {
  const data = new FormData();
  files.forEach(file => data.append("documents", file, file.name));
  if (transcriptionJobId) {
    data.append("transcriptionJobId", transcriptionJobId);
    data.append("transcriptEdits", JSON.stringify(segments.map(({ id, text }) => ({ id, text }))));
  }
  const response = await fetch("/api/reports", { method: "POST", body: data, credentials: "same-origin", headers: { "X-Fahmm-Request": "1" } });
  return (await responseJson<{ jobId: string }>(response)).jobId;
}

export async function cancelJob(jobId: string): Promise<void> {
  const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE", credentials: "same-origin", headers: { "X-Fahmm-Request": "1" } });
  await responseJson(response);
}

export async function endSession(): Promise<void> {
  const response = await fetch("/api/session", { method: "DELETE", credentials: "same-origin", headers: { "X-Fahmm-Request": "1" } });
  await responseJson(response);
}

export async function downloadJobDocument(jobId: string, format: "docx" | "xlsx", text?: string): Promise<Blob> {
  const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/export.${format}`, format === "docx" ? {
    method: "POST", credentials: "same-origin", headers: { "X-Fahmm-Request": "1", "Content-Type": "application/json" }, body: JSON.stringify({ text }),
  } : { credentials: "same-origin", cache: "no-store" });
  if (!response.ok) await responseJson(response);
  return await response.blob();
}

export async function waitForJob(jobId: string, onStatus: (status: string) => void): Promise<JobResult> {
  const deadline = Date.now() + 2 * 60 * 60 * 1000;
  while (Date.now() < deadline) {
    const response = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`, { credentials: "same-origin", cache: "no-store" });
    const job = await responseJson<JobStatus>(response);
    if (job.state === "completed" && job.result) return job.result;
    if (["failed", "cancelled", "interrupted"].includes(job.state)) throw new Error(job.error || "Tác vụ đã dừng. Hãy thử lại.");
    onStatus(job.state === "queued" ? "Đang chờ đến lượt xử lý…" : job.state === "cancelling" ? "Đang chờ tác vụ dừng an toàn…" : "Đang xử lý trên máy này…");
    await new Promise(resolve => window.setTimeout(resolve, 2000));
  }
  throw new Error("Đã hết thời gian chờ. Hãy kiểm tra backend trước khi thử lại.");
}
