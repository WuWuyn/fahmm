import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  AudioLines, Check, ChevronRight, CircleHelp, Clock3, CloudUpload, Download,
  FileAudio, FileText, FolderOpen, Headphones, Info, Layers3, LockKeyhole,
  Mic, MoreHorizontal, Pause, Play, RotateCcw, Sparkles, Square, Trash2, X,
} from "lucide-react";
import { cancelJob, connectSession, downloadJobDocument, startMinutes, startReport, startTranscription, waitForJob, type Segment } from "./api";
import { MinutesMarkdown } from "../features/minutes/MinutesMarkdown";
import { openLiveRecording, type LiveRecording } from "./liveRecording";
import "./style.css";

type Page = "meeting" | "report" | "models";
type RecordingSource = "microphone" | "system" | "both";
type Model = { name: string; label: string; size: string; description: string; note: string };

const models: Model[] = [
  { name: "Lite", label: "Qwen3.5 2B", size: "1,9 GB", description: "Nhanh và gọn nhẹ", note: "Phù hợp xem trước và tóm tắt sơ bộ." },
  { name: "Standard", label: "Qwen3 4B Instruct", size: "2,5 GB", description: "Cân bằng cho công việc", note: "Lựa chọn đề xuất cho biên bản và báo cáo." },
  { name: "Pro", label: "Qwen3.5 4B", size: "3,3 GB", description: "Dành cho thử nghiệm", note: "Cần kiểm thử thêm với các bài toán phức tạp." },
];

const sampleText = `BIÊN BẢN HỌP MẪU\n\nChủ đề: Trao đổi kế hoạch triển khai\n\n1. Nội dung chính\n• Các thành viên thống nhất rà soát yêu cầu trước khi triển khai.\n• Nhóm sẽ cập nhật tiến độ trong buổi họp tiếp theo.\n\n2. Công việc tiếp theo\n• Tổng hợp các đầu việc cần thực hiện.\n• Xác nhận người phụ trách và thời hạn.\n\nĐây là nội dung minh họa, không được tạo từ tệp âm thanh.`;

export function App() {
  const [meetings, setMeetings] = useState([1]);
  const [selected, setSelected] = useState(1);
  const [backendReady, setBackendReady] = useState(false);
  const [activity, setActivity] = useState<Record<number, { busy: boolean; recording: boolean }>>({});
  useEffect(() => { let active = true; void connectSession().then(ready => { if (active) setBackendReady(ready); }); return () => { active = false; }; }, []);
  const updateActivity = useCallback((id: number, busy: boolean, recording: boolean) => {
    setActivity(current => current[id]?.busy === busy && current[id]?.recording === recording ? current : { ...current, [id]: { busy, recording } });
  }, []);
  function addMeeting() {
    if (meetings.length >= 4) return;
    const id = meetings.length + 1;
    setMeetings(current => [...current, id]);
    setSelected(id);
  }
  return <>
    <nav className="meeting-switcher" aria-label="Các cuộc họp trong phiên">
      <span>Cuộc họp</span>
      {meetings.map(id => <button type="button" key={id} className={selected === id ? "selected" : ""} aria-current={selected === id ? "page" : undefined} onClick={() => setSelected(id)}>Cuộc họp {id}{activity[id]?.busy ? " · Đang xử lý" : activity[id]?.recording ? " · Đang ghi" : ""}</button>)}
      <button type="button" onClick={addMeeting} disabled={meetings.length >= 4}>+ Thêm cuộc họp ({meetings.length}/4)</button>
    </nav>
    {meetings.map(id => <div key={id} hidden={selected !== id}><MeetingWorkspace id={id} backendReady={backendReady} otherBusy={Object.entries(activity).some(([other, state]) => Number(other) !== id && state.busy)} onActivity={updateActivity} /></div>)}
  </>;
}

function MeetingWorkspace({ id, backendReady, otherBusy, onActivity }: { id: number; backendReady: boolean; otherBusy: boolean; onActivity: (id: number, busy: boolean, recording: boolean) => void }) {
  const instanceId = useId();
  const [page, setPage] = useState<Page>("meeting");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [draft, setDraft] = useState("");
  const [dirty, setDirty] = useState(false);
  const [exported, setExported] = useState(false);
  const [notice, setNotice] = useState("");
  const [recordState, setRecordState] = useState<"idle" | "requesting" | "recording" | "paused" | "stopping">("idle");
  const [recordingSource, setRecordingSource] = useState<RecordingSource>("microphone");
  const [recordingUrl, setRecordingUrl] = useState("");
  const [recordingBlob, setRecordingBlob] = useState<Blob | null>(null);
  const [recordingExtension, setRecordingExtension] = useState("webm");
  const [recordingExported, setRecordingExported] = useState(false);
  const [busy, setBusy] = useState(false);
  const [jobMessage, setJobMessage] = useState("");
  const [activeJob, setActiveJob] = useState("");
  const [cancelRequested, setCancelRequested] = useState(false);
  const [transcriptionJob, setTranscriptionJob] = useState("");
  const [audioRevision, setAudioRevision] = useState(0);
  const [transcribedAudioRevision, setTranscribedAudioRevision] = useState(-1);
  const [transcriptRevision, setTranscriptRevision] = useState(0);
  const [minutesTranscriptRevision, setMinutesTranscriptRevision] = useState(-1);
  const [segments, setSegments] = useState<Segment[]>([]);
  const [transcriptDirty, setTranscriptDirty] = useState(false);
  const [sampleDraft, setSampleDraft] = useState(false);
  const [minutesJob, setMinutesJob] = useState("");
  const [reportFiles, setReportFiles] = useState<File[]>([]);
  const [reportDraft, setReportDraft] = useState("");
  const [reportDirty, setReportDirty] = useState(false);
  const [reportCounts, setReportCounts] = useState<{ facts: number; warnings: number } | null>(null);
  const [reportJob, setReportJob] = useState("");
  const [exporting, setExporting] = useState(false);
  const [includeTranscript, setIncludeTranscript] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const reportInput = useRef<HTMLInputElement>(null);
  const recorder = useRef<MediaRecorder | null>(null);
  const streams = useRef<MediaStream[]>([]);
  const audioContext = useRef<AudioContext | null>(null);
  const recordingGeneration = useRef(0);
  const live = useRef<LiveRecording | null>(null);
  const [liveEnabled, setLiveEnabled] = useState(false);
  const [liveMessage, setLiveMessage] = useState("");

  useEffect(() => { onActivity(id, busy, recordState !== "idle"); }, [id, busy, recordState, onActivity]);

  useEffect(() => () => {
    recordingGeneration.current += 1;
    live.current?.abort();
    if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
    streams.current.forEach(item => item.getTracks().forEach(track => track.stop()));
    if (audioContext.current) void audioContext.current.close();
  }, []);
  useEffect(() => () => { if (recordingUrl) URL.revokeObjectURL(recordingUrl); }, [recordingUrl]);

  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (dirty || reportDirty || transcriptDirty || busy || exporting || recordState !== "idle" || (recordingUrl && !recordingExported)) { event.preventDefault(); event.returnValue = ""; }
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty, reportDirty, transcriptDirty, busy, exporting, recordState, recordingUrl, recordingExported]);

  async function startRecording() {
    if (recordState !== "idle" || busy) return;
    if (recordingUrl && !recordingExported && !window.confirm("Bản ghi chưa tải về. Bắt đầu ghi mới sẽ thay thế bản ghi này. Tiếp tục?")) return;
    if (liveEnabled && (dirty || transcriptDirty) && !window.confirm("Bắt đầu phiên âm trực tiếp sẽ thay bản nháp của cuộc họp này. Tiếp tục?")) return;
    setLiveMessage("");
    const needsSystem = recordingSource !== "microphone";
    const needsMic = recordingSource !== "system";
    if (!navigator.mediaDevices || typeof MediaRecorder === "undefined" ||
        (needsSystem && !navigator.mediaDevices.getDisplayMedia) || (needsMic && !navigator.mediaDevices.getUserMedia) ||
        (recordingSource === "both" && typeof AudioContext === "undefined")) {
      setNotice("Trình duyệt chưa hỗ trợ nguồn ghi này. Hãy thử Chrome hoặc Edge trên HTTPS hoặc localhost."); return;
    }
    const generation = ++recordingGeneration.current;
    setRecordState("requesting");
    const acquired: MediaStream[] = [];
    streams.current = acquired;
    let context: AudioContext | null = null;
    let sharingEnded = false;
    const cleanupCapture = () => {
      acquired.forEach(item => item.getTracks().forEach(track => track.stop()));
      if (context && context.state !== "closed") void context.close();
      if (audioContext.current === context) audioContext.current = null;
      if (streams.current === acquired) streams.current = [];
    };
    try {
      let display: MediaStream | null = null;
      let microphone: MediaStream | null = null;
      if (needsSystem) {
        display = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: true, systemAudio: "include" } as DisplayMediaStreamOptions & { systemAudio: "include" });
        acquired.push(display);
        if (generation !== recordingGeneration.current) { cleanupCapture(); return; }
        if (!display.getAudioTracks().length) throw new Error("Chưa có âm thanh máy tính. Hãy chọn màn hình hoặc thẻ và bật Chia sẻ âm thanh trong hộp thoại.");
        const onSharingEnded = () => {
          sharingEnded = true;
          if (generation === recordingGeneration.current && recorder.current && recorder.current.state !== "inactive") {
            setRecordState("stopping"); recorder.current.stop();
          }
        };
        display.getVideoTracks()[0]?.addEventListener("ended", onSharingEnded, { once: true });
        display.getAudioTracks()[0]?.addEventListener("ended", onSharingEnded, { once: true });
      }
      if (needsMic) {
        microphone = await navigator.mediaDevices.getUserMedia({ audio: true });
        acquired.push(microphone);
        if (generation !== recordingGeneration.current) { cleanupCapture(); return; }
      }
      if (sharingEnded) throw new Error("Chia sẻ màn hình đã kết thúc. Hãy bắt đầu ghi lại.");
      let capture: MediaStream;
      if (display && microphone) {
        context = new AudioContext(); audioContext.current = context;
        const destination = context.createMediaStreamDestination();
        context.createMediaStreamSource(display).connect(destination);
        context.createMediaStreamSource(microphone).connect(destination);
        await context.resume();
        if (generation !== recordingGeneration.current) { cleanupCapture(); return; }
        if (sharingEnded) throw new Error("Chia sẻ màn hình đã kết thúc.");
        capture = destination.stream;
        acquired.push(capture);
      } else if (display) capture = new MediaStream(display.getAudioTracks());
      else capture = microphone!;
      const current = new MediaRecorder(capture);
      const chunks: BlobPart[] = [];
      recorder.current = current;
      current.ondataavailable = event => { if (event.data.size > 0) chunks.push(event.data); };
      current.onerror = () => setNotice("Không thể tiếp tục ghi âm. Hãy kiểm tra nguồn âm thanh và thử lại.");
      current.onstop = async () => {
        if (generation !== recordingGeneration.current) { cleanupCapture(); return; }
        const session = live.current;
        const finishing = session?.finish();
        cleanupCapture();
        if (generation !== recordingGeneration.current) return;
        recorder.current = null; setRecordState(session ? "stopping" : "idle");
        if (!chunks.length) { session?.abort(); live.current = null; setRecordState("idle"); setNotice("Không nhận được âm thanh. Hãy kiểm tra nguồn âm thanh và thử lại."); return; }
        const blob = new Blob(chunks, { type: current.mimeType || "audio/webm" });
        setRecordingBlob(blob); setFile(null); setAudioRevision(current => current + 1); if (fileInput.current) fileInput.current.value = "";
        setRecordingExtension(blob.type.includes("mp4") ? "m4a" : blob.type.includes("ogg") ? "ogg" : "webm");
        setRecordingUrl(URL.createObjectURL(blob)); setRecordingExported(false);
        setNotice(sharingEnded ? "Đã dừng chia sẻ màn hình và lưu bản ghi trên trình duyệt. Hãy tải về nếu muốn giữ lại." : "Đã lưu bản ghi trên trình duyệt. Hãy tải về nếu muốn giữ lại.");
        if (finishing) {
          const jobId = await finishing;
          if (generation !== recordingGeneration.current) return;
          live.current = null;
          setRecordState("idle");
          if (jobId) {
            setTranscriptionJob(jobId); setTranscribedAudioRevision(audioRevision + 1);
            setLiveMessage("Đã phiên âm xong. Bạn có thể sửa lời thoại, xuất tệp hoặc tạo biên bản.");
          }
        }
      };
      if (liveEnabled && backendReady) {
        try {
          const session = await openLiveRecording(capture, rows => {
            if (generation !== recordingGeneration.current) return;
            setSegments(current => [...current, ...rows]);
            setTranscriptDirty(true);
            setTranscriptRevision(current => current + 1);
          }, message => {
            if (generation === recordingGeneration.current) setLiveMessage(message + " Bạn có thể phiên âm lại từ bản ghi đầy đủ.");
          });
          if (generation !== recordingGeneration.current || sharingEnded) {
            session.abort();
            cleanupCapture();
            if (generation === recordingGeneration.current) setRecordState("idle");
            return;
          }
          live.current = session;
          setSegments([]); setTranscriptionJob(""); setTranscriptDirty(false); setTranscribedAudioRevision(-1);
          setDraft(""); setDirty(false); setExported(false); setMinutesJob(""); setSampleDraft(false); setMinutesTranscriptRevision(-1);
          setLiveMessage("Đang nghe. Lời thoại sẽ xuất hiện theo từng lượt nói.");
        } catch (error) {
          if (generation === recordingGeneration.current) setLiveMessage((error instanceof Error ? error.message : "Chưa mở được phiên âm trực tiếp.") + " Bạn vẫn có thể ghi âm.");
        }
      }
      if (generation !== recordingGeneration.current || sharingEnded) {
        cleanupCapture(); if (generation === recordingGeneration.current) setRecordState("idle"); return;
      }
      current.start(1000); live.current?.pause(false); setRecordState("recording");
      setNotice(needsSystem ? "Đang ghi âm. Chỉ âm thanh được lưu; hãy giữ chia sẻ màn hình khi ghi." : "Đang ghi âm microphone trên trình duyệt.");
    } catch (error) {
      if (generation === recordingGeneration.current) { live.current?.abort(); live.current = null; }
      cleanupCapture();
      if (generation === recordingGeneration.current) {
        recorder.current = null; setRecordState("idle");
        setNotice(error instanceof Error && error.message.startsWith("Chưa có âm thanh") ? error.message : needsSystem ? "Không thể mở nguồn ghi. Hãy cấp quyền và chọn chia sẻ âm thanh rồi thử lại." : "Không thể mở microphone. Hãy cấp quyền trong trình duyệt và thử lại.");
      }
    }
  }

  function toggleRecording() {
    const current = recorder.current;
    if (!current) return;
    if (current.state === "recording") { current.pause(); live.current?.pause(true); setRecordState("paused"); }
    else if (current.state === "paused") { current.resume(); live.current?.pause(false); setRecordState("recording"); }
  }

  function stopRecording() {
    const current = recorder.current;
    if (current && current.state !== "inactive") { setRecordState("stopping"); current.stop(); }
  }

  function downloadRecording() {
    if (!recordingUrl) return;
    const anchor = document.createElement("a");
    anchor.href = recordingUrl; anchor.download = `fahmm-ban-ghi.${recordingExtension}`; anchor.click();
    setRecordingExported(true); setNotice("Đã bắt đầu tải bản ghi. Hãy kiểm tra thư mục tải xuống của bạn.");
  }

  function acceptFile(candidate: File | undefined) {
    if (!candidate || busy || recordState !== "idle") return;
    if (!/\.(wav|mp3|m4a|flac)$/i.test(candidate.name)) {
      setNotice("Tệp chưa được hỗ trợ. Hãy chọn WAV, MP3, M4A hoặc FLAC.");
      return;
    }
    setFile(candidate);
    setAudioRevision(current => current + 1);
    setNotice("Đã chọn tệp trên trình duyệt; tệp chỉ được gửi khi bạn bắt đầu phiên âm.");
  }

  async function transcribe() {
    if (!backendReady || busy || otherBusy || exporting || (!file && !recordingBlob)) return;
    if ((dirty || transcriptDirty) && !window.confirm("Nội dung hiện tại chưa được xuất. Bắt đầu phiên âm mới?")) return;
    setBusy(true); setJobMessage("Đang gửi âm thanh…"); setNotice("");
    const processedAudioRevision = audioRevision;
    try {
      const source = file || recordingBlob!;
      const id = await startTranscription(source, file?.name || `fahmm-recording.${recordingExtension}`);
      setActiveJob(id);
      const result = await waitForJob(id, setJobMessage);
      if (!Array.isArray(result.segments) || !result.segments.length) throw new Error("Không có nội dung phiên âm.");
      setSegments(result.segments); setTranscriptionJob(id); setTranscriptDirty(true);
      setTranscribedAudioRevision(processedAudioRevision); setTranscriptRevision(current => current + 1); setMinutesTranscriptRevision(-1);
      setDraft(""); setDirty(false); setExported(false); setSampleDraft(false); setMinutesJob("");
      setNotice("Đã phiên âm. Hãy nghe lại và kiểm tra trước khi tạo biên bản.");
    } catch (error) { setNotice(error instanceof Error ? error.message : "Không thể phiên âm."); }
    finally { setBusy(false); setJobMessage(""); setActiveJob(""); setCancelRequested(false); }
  }

  async function generateMinutes() {
    if (!backendReady || busy || otherBusy || exporting || !transcriptionJob) return;
    if (dirty && !window.confirm("Biên bản hiện tại chưa xuất. Tạo bản mới?")) return;
    setBusy(true); setJobMessage("Đang đưa tác vụ vào hàng đợi…"); setNotice("");
    const processedTranscriptRevision = transcriptRevision;
    try {
      const id = await startMinutes(transcriptionJob, segments);
      setActiveJob(id);
      const result = await waitForJob(id, setJobMessage);
      if (typeof result.draft !== "string" || !result.draft.trim()) throw new Error("Không có kết quả biên bản.");
      setDraft(result.draft); setMinutesJob(id); setSampleDraft(false); setDirty(true); setExported(false);
      setMinutesTranscriptRevision(processedTranscriptRevision);
      setNotice("Đã tạo bản nháp. Hãy đối chiếu nội dung với bản phiên âm trước khi xuất.");
    } catch (error) { setNotice(error instanceof Error ? error.message : "Không thể tạo biên bản."); }
    finally { setBusy(false); setJobMessage(""); setActiveJob(""); setCancelRequested(false); }
  }

  async function cancelCurrentJob() {
    if (!activeJob || cancelRequested) return;
    setCancelRequested(true);
    try { await cancelJob(activeJob); setJobMessage("Đã gửi yêu cầu dừng; đang chờ tác vụ kết thúc an toàn…"); }
    catch (error) { setCancelRequested(false); setNotice(error instanceof Error ? error.message : "Không thể dừng tác vụ."); }
  }

  function selectReportFiles(files: FileList | null) {
    if (!files || busy) return;
    const next = Array.from(files);
    if (next.length > 10 || next.some(file => !/\.(pdf|docx|xlsx|txt|md)$/i.test(file.name))) {
      setNotice("Chọn tối đa 10 tệp PDF, DOCX, XLSX, TXT hoặc Markdown.");
      return;
    }
    setReportFiles(next);
    setNotice("Đã chọn tài liệu. Tệp chỉ được gửi khi bạn bắt đầu tạo báo cáo.");
  }

  async function generateReport() {
    if (!backendReady || busy || otherBusy || exporting || (!reportFiles.length && !(includeTranscript && transcriptionJob))) return;
    if (reportDirty && !window.confirm("Báo cáo hiện tại chưa xuất. Tạo báo cáo mới?")) return;
    setBusy(true); setJobMessage("Đang gửi tài liệu…"); setNotice("");
    try {
      const useTranscript = includeTranscript && transcriptionJob ? transcriptionJob : "";
      const id = await startReport(reportFiles, useTranscript, useTranscript ? segments : []);
      setActiveJob(id);
      const result = await waitForJob(id, setJobMessage);
      if (typeof result.report !== "string" || !result.report.trim()) throw new Error("Không có kết quả báo cáo.");
      setReportDraft(result.report); setReportJob(id); setReportCounts({ facts: result.factCount ?? 0, warnings: result.warningCount ?? 0 }); setReportDirty(true);
      setNotice("Đã tạo báo cáo nháp. Hãy kiểm tra dữ kiện, trích dẫn và cảnh báo trước khi xuất.");
    } catch (error) { setNotice(error instanceof Error ? error.message : "Không thể tạo báo cáo."); }
    finally { setBusy(false); setJobMessage(""); setActiveJob(""); setCancelRequested(false); }
  }

  function exportReport() {
    if (!reportDraft.trim()) return;
    const url = URL.createObjectURL(new Blob([reportDraft], { type: "text/plain;charset=utf-8" }));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = "fahmm-bao-cao.txt"; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000); setReportDirty(false);
    setNotice("Đã bắt đầu tải báo cáo. Hãy kiểm tra thư mục tải xuống.");
  }

  async function exportDocument(kind: "minutes" | "report", format: "docx" | "xlsx") {
    const job = kind === "minutes" ? minutesJob : reportJob;
    if (!job || exporting) return;
    setExporting(true);
    try {
      const text = format === "docx" ? (kind === "minutes" ? draft : reportDraft) : undefined;
      const blob = await downloadJobDocument(job, format, text);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url; anchor.download = `fahmm-${kind === "minutes" ? "bien-ban" : format === "xlsx" ? "du-kien-goc" : "bao-cao"}.${format}`; anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      if (format === "docx") { if (kind === "minutes") { setDirty(false); setExported(true); } else setReportDirty(false); }
      setNotice(format === "xlsx" ? "Đã bắt đầu tải Excel dữ kiện gốc; nội dung bạn chỉnh trong báo cáo không được đưa vào Excel." : "Đã bắt đầu tải tệp Word. Hãy kiểm tra thư mục tải xuống.");
    } catch (error) { setNotice(error instanceof Error ? error.message : "Không thể xuất tệp."); }
    finally { setExporting(false); }
  }

  function exportTranscript() {
    if (!segments.length) return;
    const text = segments.map(s => `[${Math.floor(s.start / 60).toString().padStart(2, "0")}:${Math.floor(s.start % 60).toString().padStart(2, "0")}] ${s.speaker === undefined ? "" : (s.speaker ? "Người " + s.speaker : "Chưa rõ người nói") + ": "}${s.text}`).join("\n");
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
    const anchor = document.createElement("a"); anchor.href = url; anchor.download = "fahmm-phien-am.txt"; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000); setTranscriptDirty(false);
    setNotice("Đã bắt đầu tải bản phiên âm. Hãy kiểm tra thư mục tải xuống.");
  }

  function loadSample() {
    if (dirty && !window.confirm("Nội dung hiện tại chưa được xuất. Thay bằng nội dung mẫu?")) return;
    setDraft(sampleText); setMinutesJob(""); setSampleDraft(true); setDirty(true); setExported(false);
    setNotice("Đang xem nội dung mẫu, không phải kết quả AI.");
  }

  function exportDraft() {
    if (!draft.trim()) return;
    const url = URL.createObjectURL(new Blob([draft], { type: "text/plain;charset=utf-8" }));
    const anchor = document.createElement("a");
    anchor.href = url; anchor.download = sampleDraft ? "fahmm-bien-ban-mau.txt" : "fahmm-bien-ban.txt"; anchor.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setDirty(false); setExported(true);
    setNotice("Đã bắt đầu tải tệp. Hãy kiểm tra thư mục tải xuống của bạn.");
  }

  async function clearSession() {
    if (busy || exporting) return;
    if ((dirty || reportDirty || transcriptDirty || recordState !== "idle" || (recordingUrl && !recordingExported)) && !window.confirm("Nội dung hoặc bản ghi của cuộc họp này chưa được xuất. Bạn có chắc muốn làm trống cuộc họp?")) return;
    recordingGeneration.current += 1;
    if (recorder.current && recorder.current.state !== "inactive") recorder.current.stop();
    streams.current.forEach(item => item.getTracks().forEach(track => track.stop()));
    live.current?.abort(); live.current = null; setLiveMessage("");
    streams.current = []; if (audioContext.current && audioContext.current.state !== "closed") void audioContext.current.close(); audioContext.current = null;
    recorder.current = null; setRecordState("idle"); setRecordingUrl(""); setRecordingBlob(null); setRecordingExported(false); setSegments([]); setTranscriptionJob(""); setTranscriptDirty(false); setSampleDraft(false);
    setReportFiles([]); setReportDraft(""); setReportJob(""); setReportDirty(false); setReportCounts(null); setIncludeTranscript(false); setMinutesJob("");
    setDraft(""); setFile(null); setDirty(false); setExported(false);
    setAudioRevision(0); setTranscribedAudioRevision(-1); setTranscriptRevision(0); setMinutesTranscriptRevision(-1);
    setNotice("Đã làm trống cuộc họp này. Dữ liệu tạm trên máy chủ được dọn khi phiên hết hạn.");
    if (fileInput.current) fileInput.current.value = "";
    if (reportInput.current) reportInput.current.value = "";
  }

  const navigation: { id: Page; label: string; icon: typeof FileText }[] = [
    { id: "meeting", label: "Biên bản cuộc họp", icon: AudioLines },
    { id: "report", label: "Tổng hợp báo cáo", icon: FileText },
    { id: "models", label: "Mô hình AI", icon: Layers3 },
  ];

  const audioReady = Boolean(file || recordingBlob);
  const transcriptReady = audioReady && Boolean(transcriptionJob) && transcribedAudioRevision === audioRevision;
  const minutesReady = transcriptReady && Boolean(minutesJob) && !sampleDraft && minutesTranscriptRevision === transcriptRevision;
  const completedSteps = [audioReady, transcriptReady, minutesReady, minutesReady && exported];
  const currentStep = completedSteps.findIndex(done => !done);
  const stepLabels = ["Thêm âm thanh", "Phiên âm", "Tạo biên bản", "Xem lại & xuất"];

  return <div className="shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><AudioLines size={23} /></div><div><strong>fahmm<span>.</span></strong><small>MEETING WORKSPACE</small></div></div>
      <div className="side-label">KHÔNG GIAN LÀM VIỆC</div>
      <nav aria-label="Điều hướng chính">{navigation.map(({ id, label, icon: Icon }) => <button key={id} className={`nav-item ${page === id ? "active" : ""}`} onClick={() => setPage(id)} aria-current={page === id ? "page" : undefined}><Icon size={19} /><span>{label}</span>{page === id && <ChevronRight size={15} className="nav-arrow" />}</button>)}</nav>
      <div className="sidebar-bottom"><div className="sidebar-note"><div className="side-note-icon"><LockKeyhole size={18} /></div><div><strong>Không cần đăng nhập</strong><p>{backendReady ? "Dữ liệu thử có thể lưu tạm trên ổ máy này." : "Thông tin dự kiến được giữ tạm trong phiên."}</p></div></div><div className="sidebar-version">fahmm web <span>Bản xem trước</span></div></div>
    </aside>
    <main className="main">
      <header className="topbar"><div className="breadcrumb">Không gian làm việc <ChevronRight size={14} /> <strong>{navigation.find(item => item.id === page)?.label}</strong></div><div className="top-right"><span className="preview-badge"><span /> Bản xem trước giao diện</span><button className="icon-button" aria-label="Thông tin bản xem trước" onClick={() => setNotice("Giao diện chạy trên máy bạn. Chưa kết nối phiên âm, AI hoặc lưu trữ trên máy chủ.")}><CircleHelp size={19} /></button></div></header>
      <div className="preview-banner"><Info size={17} /><p><strong>{backendReady ? "Đã kết nối backend thử nghiệm trên máy." : "Bạn đang xem bản giao diện."}</strong> {backendReady ? "Chỉ dùng dữ liệu thử; model chưa được kiểm tra sẵn sàng." : "Phiên âm và tạo nội dung AI chưa được kết nối."}</p><button onClick={() => setNotice(backendReady ? "Âm thanh sẽ được gửi tới backend thử nghiệm cục bộ để xử lý. Dữ liệu thử có thể lưu trên đĩa của máy này." : "Bạn có thể chọn tệp, xem biên bản mẫu, sửa nội dung và thử xuất tệp TXT.")}>Xem cách thử</button></div>
      {otherBusy && <div className="notice" role="status"><Info size={16} /><span>Một cuộc họp khác đang xử lý. Bạn vẫn có thể ghi âm; hãy chờ xử lý xong trước khi gửi tác vụ mới.</span></div>}
      {notice && <div className="notice" role="status"><Info size={16} /><span>{notice}</span><button aria-label="Đóng thông báo" onClick={() => setNotice("")}><X size={16} /></button></div>}
      {page === "meeting" && <div className="page">
        <div className="page-title"><div><h1>Biên bản cuộc họp</h1><p>Biến cuộc trò chuyện thành những việc rõ ràng, dễ theo dõi.</p></div><button className="outline-button new-session" disabled={busy || exporting} onClick={() => void clearSession()}><RotateCcw size={16} /> Làm trống cuộc họp</button></div>
        <div className="steps" role="list" aria-label="Các bước tạo biên bản">{stepLabels.map((label, index) => {
          const state = completedSteps[index] ? "complete" : index === currentStep ? "current" : "pending";
          return <div className="step-group" key={label} role="listitem" aria-label={`${label}: ${state === "complete" ? "Đã hoàn thành" : state === "current" ? "Bước hiện tại" : "Chưa thực hiện"}`} aria-current={state === "current" ? "step" : undefined} data-state={state}>
            {index > 0 && <div className={`step-line ${completedSteps[index - 1] ? "complete" : ""}`} aria-hidden="true" />}
            <div className={`step ${state}`}><span aria-hidden="true">{state === "complete" ? <Check size={16} strokeWidth={3} /> : index + 1}</span><strong>{label}</strong></div>
          </div>;
        })}</div>
        <div className="work-grid"><div className="left-column">
          <section className="panel source-panel"><div className="section-head"><div><h2>Âm thanh cuộc họp</h2><p>Chọn bản ghi có sẵn hoặc bắt đầu ghi âm.</p></div><MoreHorizontal size={20} aria-hidden="true" /></div>
            <div className={`upload-zone ${dragging ? "dragging" : ""}`} onDragOver={event => { event.preventDefault(); setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={event => { event.preventDefault(); setDragging(false); acceptFile(event.dataTransfer.files[0]); }}>
              <div className="upload-icon"><CloudUpload size={25} /></div><strong>Kéo thả tệp âm thanh vào đây</strong><p>hoặc chọn tệp từ thiết bị của bạn</p><button className="outline-button" disabled={busy || recordState !== "idle"} onClick={() => fileInput.current?.click()}><FolderOpen size={16} /> Chọn tệp âm thanh</button><span>WAV, MP3, M4A hoặc FLAC</span><input ref={fileInput} hidden disabled={busy || recordState !== "idle"} type="file" accept=".wav,.mp3,.m4a,.flac" onChange={event => acceptFile(event.target.files?.[0])} />
            </div>
            {file && <div className="chosen-file"><FileAudio size={18} /><div><strong>{file.name}</strong><span>{(file.size / 1024 / 1024).toFixed(1)} MB · Chỉ chọn trên trình duyệt</span></div><button disabled={busy || recordState !== "idle"} aria-label="Bỏ tệp đã chọn" onClick={() => { setFile(null); setAudioRevision(current => current + 1); if (fileInput.current) fileInput.current.value = ""; }}><Trash2 size={16} /></button></div>}
            <div className="or-divider"><span /> hoặc <span /></div><div className="record-options"><label htmlFor={`${instanceId}-record-source`}>Nguồn ghi âm</label><select id={`${instanceId}-record-source`} value={recordingSource} disabled={busy || recordState !== "idle"} onChange={event => setRecordingSource(event.target.value as RecordingSource)}><option value="microphone">Microphone</option><option value="system">Âm thanh máy tính</option><option value="both">Microphone và âm thanh máy tính</option></select>{recordingSource !== "microphone" && <p>Chọn màn hình hoặc thẻ trong hộp thoại và bật <strong>Chia sẻ âm thanh</strong>. Trình duyệt cần chia sẻ màn hình để lấy âm thanh; ứng dụng chỉ lưu âm thanh.</p>}</div>
            <label className="report-check"><input type="checkbox" checked={liveEnabled} disabled={!backendReady || busy || recordState !== "idle"} onChange={event => setLiveEnabled(event.target.checked)} /> Phiên âm trực tiếp và phân biệt người nói</label>
            {liveEnabled && <p className="report-hint">Khi ghi, từng đoạn âm thanh sẽ được gửi đến máy chủ để phân biệt giọng trong cuộc họp này.</p>}
            <div className="record-row"><div className="record-icon"><Mic size={19} /></div><div><strong>Ghi âm cuộc họp</strong><p>{recordState === "recording" ? "Đang ghi âm trên trình duyệt." : recordState === "paused" ? "Đang tạm dừng." : "Chọn nguồn rồi bắt đầu ghi."}</p></div>
              {recordState === "idle" || recordState === "requesting" ? <button className="record-button" disabled={busy || recordState === "requesting"} onClick={() => void startRecording()}><span /> {recordState === "requesting" ? "Đang mở nguồn ghi…" : "Bắt đầu ghi"}</button> : <div className="record-controls"><button className="outline-button" disabled={recordState === "stopping"} onClick={toggleRecording}>{recordState === "paused" ? <Play size={15} /> : <Pause size={15} />}{recordState === "paused" ? "Tiếp tục" : "Tạm dừng"}</button><button className="outline-button" disabled={recordState === "stopping"} onClick={stopRecording}><Square size={15} />{recordState === "stopping" ? "Đang lưu…" : "Dừng"}</button></div>}
            </div>
            {recordingUrl && <div className="recorded-audio"><audio controls src={recordingUrl} aria-label="Nghe bản ghi" /><button className="outline-button" onClick={downloadRecording}><Download size={15} /> Tải bản ghi</button></div>}
          </section>
          <section className="panel transcript-panel"><div className="section-head"><div><h2>Bản phiên âm</h2><p>Nội dung cuộc họp sẽ xuất hiện tại đây.</p></div><span className="subtle-pill">{segments.length ? `${segments.length} đoạn` : "Chưa có nội dung"}</span></div>
            {liveMessage && <p className="job-message" role="status">{liveMessage}</p>}
            {segments.length ? <div className="transcript-list">{segments.map(row => <div key={row.id}><time>{Math.floor(row.start / 60).toString().padStart(2, "0")}:{Math.floor(row.start % 60).toString().padStart(2, "0")}</time><div>{row.speaker !== undefined && <strong className="speaker-label">{row.speaker ? "Người " + row.speaker : "Chưa rõ người nói"}</strong>}<textarea aria-label={`Đoạn phiên âm ${row.id}`} disabled={busy} value={row.text} onChange={event => { const value = event.target.value; setSegments(current => current.map(item => item.id === row.id ? { ...item, text: value } : item)); setTranscriptDirty(true); setTranscriptRevision(current => current + 1); if (draft && !sampleDraft) setNotice("Phiên âm đã thay đổi. Hãy tạo lại biên bản để dùng nội dung mới."); }} /></div></div>)}</div> : <div className="transcript-empty"><div className="empty-line"><AudioLines size={21} /></div><div><strong>Sẵn sàng cho cuộc họp của bạn</strong><p>{backendReady ? "Chọn âm thanh rồi bắt đầu phiên âm." : "Thêm âm thanh để bắt đầu khi tính năng được kết nối."}</p></div></div>}
            {jobMessage && <p className="job-message" role="status">{jobMessage}</p>}
            <div className="transcript-actions"><button className="primary-button" disabled={!backendReady || busy || otherBusy || exporting || (!file && !recordingBlob) || recordState !== "idle"} onClick={() => void transcribe()}><Sparkles size={16} /> Bắt đầu phiên âm</button>{segments.length > 0 && <><button className="outline-button" disabled={busy} onClick={exportTranscript}><Download size={15} /> Xuất phiên âm</button><button className="outline-button" disabled={!transcriptionJob || busy || otherBusy || exporting || segments.some(row => !row.text.trim())} onClick={() => void generateMinutes()}><Sparkles size={15} /> Tạo biên bản</button></>}{busy && activeJob && <button className="outline-button" disabled={cancelRequested} onClick={() => void cancelCurrentJob()}><Square size={15} />{cancelRequested ? "Đang dừng…" : "Dừng tác vụ"}</button>}</div></section>
        </div><div className="right-column">
          <section className="panel ai-panel"><div className="section-head compact"><div><h2>Mô hình xử lý</h2><p>Thiết lập dự kiến cho bản web</p></div><div className="ai-icon"><Sparkles size={18} /></div></div><div className="model-choice"><div><strong>Standard <span>Đề xuất</span></strong><p>Qwen3 4B Instruct</p></div><Check size={17} /></div><p className="model-help">Cân bằng giữa tốc độ và chất lượng cho biên bản, báo cáo.</p><button className="text-button" onClick={() => setPage("models")}>Xem thông tin mô hình <ChevronRight size={15} /></button></section>
          <section className="panel privacy-panel"><div className="privacy-heading"><div className="privacy-icon"><LockKeyhole size={18} /></div><h2>Một phiên, không tài khoản</h2></div><p>{backendReady ? "Bản thử có thể lưu tệp tạm trên ổ máy. Chỉ dùng dữ liệu thử nghiệm." : "Bản web dự kiến chỉ giữ dữ liệu tạm trong phiên. Hãy xuất kết quả trước khi rời trang."}</p><div className="privacy-footer"><Clock3 size={15} /> Thời hạn lưu sẽ được thông báo rõ</div></section>
          <section className="help-panel"><Headphones size={19} /><div><strong>Mới bắt đầu?</strong><p>Chọn một bản ghi để bắt đầu. Hãy xem lại nội dung trước khi xuất.</p></div></section>
        </div></div>
        <section className="panel output-panel"><div className="section-head output-heading"><div><h2>Biên bản & kết quả</h2><p>Xem lại nội dung và xuất về máy khi hoàn tất.</p></div><div className="output-actions"><button className="outline-button" disabled={busy || exporting} onClick={loadSample}><Play size={15} /> Xem bản mẫu</button><button className="outline-button" disabled={!minutesJob || !draft.trim() || busy || exporting} onClick={() => void exportDocument("minutes", "docx")}><Download size={15} /> Xuất Word</button><button className="primary-button" disabled={!draft.trim() || exporting} onClick={exportDraft}><Download size={16} /> Xuất tệp TXT</button></div></div>
          {(draft || minutesJob || sampleDraft) ? <><div className="draft-state"><span className="sample-pill">{sampleDraft ? "Nội dung minh họa" : "Bản nháp AI · cần kiểm tra"}</span><span>{dirty ? "Chưa xuất" : exported ? "Đã bắt đầu xuất" : ""}</span></div><div className="minutes-preview" aria-label="Xem trước biên bản"><MinutesMarkdown source={draft} /></div><label className="minutes-edit-label" htmlFor={`${instanceId}-draft`}>Chỉnh sửa nội dung (Markdown)</label><textarea id={`${instanceId}-draft`} aria-label="Chỉnh sửa biên bản" disabled={busy || exporting} value={draft} onChange={event => { setDraft(event.target.value); setDirty(true); setExported(false); }} /></> : <div className="output-empty"><FileText size={22} /><div><strong>Biên bản sẽ xuất hiện ở đây</strong><p>Trong bản xem trước, bạn có thể mở nội dung mẫu để thử sửa và xuất tệp.</p></div></div>}
        </section>
      </div>}
      {page === "report" && <div className="page secondary-page"><div className="page-title"><div><h1>Tổng hợp báo cáo</h1><p>Tập hợp tài liệu và nội dung cuộc họp vào một báo cáo.</p></div></div>
        <div className="report-workspace"><section className="panel report-source"><div className="section-head"><div><h2>Nguồn tài liệu</h2><p>PDF, DOCX, XLSX, TXT hoặc Markdown; tối đa 10 tệp. PDF dạng ảnh cần OCR trước.</p></div></div>
          <button className="outline-button" disabled={busy} onClick={() => reportInput.current?.click()}><CloudUpload size={16} /> Chọn tài liệu</button>
          <input ref={reportInput} hidden type="file" multiple accept=".pdf,.docx,.xlsx,.txt,.md" disabled={busy} onChange={event => selectReportFiles(event.target.files)} />
          {reportFiles.length > 0 ? <ul className="report-files">{reportFiles.map((item, index) => <li key={`${item.name}-${index}`}><FileText size={16} /><span>{item.name}</span></li>)}</ul> : <p className="report-hint">Chưa chọn tài liệu nào.</p>}
          {transcriptionJob && <label className="report-check"><input type="checkbox" checked={includeTranscript} disabled={busy} onChange={event => setIncludeTranscript(event.target.checked)} /> Thêm bản phiên âm hiện tại, gồm các chỉnh sửa</label>}
          {jobMessage && <p className="job-message" role="status">{jobMessage}</p>}
          <div className="transcript-actions"><button className="primary-button" disabled={!backendReady || busy || otherBusy || exporting || (!reportFiles.length && !(includeTranscript && transcriptionJob)) || (includeTranscript && segments.some(row => !row.text.trim()))} onClick={() => void generateReport()}><Sparkles size={16} /> Tạo báo cáo</button>{busy && activeJob && <button className="outline-button" disabled={cancelRequested} onClick={() => void cancelCurrentJob()}><Square size={15} />{cancelRequested ? "Đang dừng…" : "Dừng tác vụ"}</button>}</div>
        </section><section className="panel report-result"><div className="section-head output-heading"><div><h2>Báo cáo & nguồn</h2><p>Hãy đối chiếu dữ kiện và trích dẫn trước khi sử dụng.</p></div><div className="output-actions"><button className="outline-button" disabled={!reportJob || !reportDraft.trim() || busy || exporting} onClick={() => void exportDocument("report", "docx")}><Download size={15} /> Word</button><button className="outline-button" disabled={!reportJob || busy || exporting} onClick={() => void exportDocument("report", "xlsx")}><Download size={15} /> Excel dữ kiện gốc</button><button className="outline-button" disabled={!reportDraft.trim()} onClick={exportReport}><Download size={16} /> TXT</button></div></div>
          {(reportDraft || reportJob) ? <><div className="draft-state"><span className="sample-pill">Bản nháp AI · cần kiểm tra</span><span>{reportDirty ? "Chưa xuất" : "Đã bắt đầu xuất"}</span></div>{reportCounts && <p className="report-hint">{reportCounts.facts} dữ kiện có nguồn · {reportCounts.warnings} cảnh báo</p>}<label className="sr-only" htmlFor={`${instanceId}-report-draft`}>Chỉnh sửa báo cáo</label><textarea id={`${instanceId}-report-draft`} disabled={busy || exporting} value={reportDraft} onChange={event => { setReportDraft(event.target.value); setReportDirty(true); }} /></> : <div className="output-empty"><FileText size={22} /><div><strong>Chưa có báo cáo</strong><p>Kết quả và các cảnh báo sẽ hiển thị sau khi xử lý.</p></div></div>}
        </section></div><div className="explain-line"><LockKeyhole size={17} /><span>Không cần tài khoản. Tệp chỉ được gửi đi khi bắt đầu xử lý.</span></div></div>}
      {page === "models" && <div className="page secondary-page"><div className="page-title"><div><h1>Mô hình AI</h1><p>Thông tin ba mô hình đã được thử nghiệm cho báo cáo.</p></div></div><div className="models-list">{models.map(model => <article className={`model-row ${model.name === "Standard" ? "recommended" : ""}`} key={model.name}><div className="model-row-icon"><Layers3 size={21} /></div><div className="model-main"><div><h2>{model.name}</h2>{model.name === "Standard" && <span className="recommend-badge">Đề xuất cho web</span>}</div><p>{model.label} · {model.size}</p></div><div className="model-description"><strong>{model.description}</strong><p>{model.note}</p></div><span className="model-status">{model.name === "Standard" ? "Dự kiến sử dụng" : "Tham khảo"}</span></article>)}</div><p className="models-disclaimer">Dung lượng chỉ là kích thước tải ước tính. Tốc độ và mức dùng RAM cần được kiểm tra trên VPS thực tế. Model phiên âm được sử dụng riêng.</p></div>}
      <footer><span>fahmm · Không gian làm việc cho cuộc họp</span><span>Giao diện xem trước · Dữ liệu mẫu</span></footer>
    </main>
  </div>;
}
