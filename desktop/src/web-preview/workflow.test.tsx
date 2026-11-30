// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./main";
import { connectSession, downloadJobDocument, startMinutes, startReport, startTranscription, waitForJob } from "./api";

vi.mock("./api", () => ({
  connectSession: vi.fn(async () => true),
  startMinutes: vi.fn(),
  startTranscription: vi.fn(),
  startReport: vi.fn(),
  waitForJob: vi.fn(),
  cancelJob: vi.fn(),
  endSession: vi.fn(),
  downloadJobDocument: vi.fn(),
}));

afterEach(() => { cleanup(); vi.clearAllMocks(); vi.restoreAllMocks(); vi.unstubAllGlobals(); });

it("connects selected audio to a transcript and then to a cited AI draft", async () => {
  vi.mocked(connectSession).mockResolvedValue(true);
  vi.mocked(startTranscription).mockResolvedValue("transcript-job");
  vi.mocked(startMinutes).mockResolvedValue("minutes-job");
  vi.mocked(waitForJob)
    .mockResolvedValueOnce({ segments: [{ id: 0, start: 5, end: 8, text: "Chốt nội dung triển khai." }] })
    .mockResolvedValueOnce({ draft: "# MEETING MINUTES\n\n## Công việc\n\n| Công việc | Người phụ trách | Thời hạn |\n| --- | --- | --- |\n| Tổng hợp | Lan | Thứ Sáu |" });
  const user = userEvent.setup();
  const view = render(<App />);
  expect(await screen.findByText(/Đã kết nối backend thử nghiệm/)).toBeTruthy();
  const input = view.container.querySelector('input[type="file"]') as HTMLInputElement;
  const audio = new File(["synthetic"], "meeting.wav", { type: "audio/wav" });
  await user.upload(input, audio);
  await user.click(screen.getByRole("button", { name: "Bắt đầu phiên âm" }));
  expect(await screen.findByDisplayValue("Chốt nội dung triển khai.")).toBeTruthy();
  expect(startTranscription).toHaveBeenCalledWith(audio, "meeting.wav");
  await user.clear(screen.getByRole("textbox", { name: "Đoạn phiên âm 0" }));
  await user.type(screen.getByRole("textbox", { name: "Đoạn phiên âm 0" }), "Đã sửa sau khi nghe lại.");
  await user.click(screen.getByRole("button", { name: "Tạo biên bản" }));
  expect(await screen.findByDisplayValue(/MEETING MINUTES/)).toBeTruthy();
  expect(screen.getByRole("table")).toBeTruthy();
  expect(screen.getByRole("cell", { name: "Lan" })).toBeTruthy();
  expect(startMinutes).toHaveBeenCalledWith("transcript-job", [{ id: 0, start: 5, end: 8, text: "Đã sửa sau khi nghe lại." }]);
  expect(screen.getByText("Bản nháp AI · cần kiểm tra")).toBeTruthy();
  const minutesEditor = screen.getByRole("textbox", { name: "Chỉnh sửa biên bản" });
  await user.clear(minutesEditor);
  await user.type(minutesEditor, "Biên bản đã viết lại");
  expect(screen.getByDisplayValue("Biên bản đã viết lại")).toBeTruthy();
});

it("shows a resource error without inventing a transcript", async () => {
  vi.mocked(connectSession).mockResolvedValue(true);
  vi.mocked(startTranscription).mockResolvedValue("transcript-job");
  vi.mocked(waitForJob).mockRejectedValueOnce(new Error("Không đủ RAM trống để bắt đầu xử lý."));
  const user = userEvent.setup();
  const view = render(<App />);
  await screen.findByText(/Đã kết nối backend thử nghiệm/);
  const input = view.container.querySelector('input[type="file"]') as HTMLInputElement;
  await user.upload(input, new File(["synthetic"], "meeting.wav", { type: "audio/wav" }));
  await user.click(screen.getByRole("button", { name: "Bắt đầu phiên âm" }));
  expect(await screen.findByText("Không đủ RAM trống để bắt đầu xử lý.")).toBeTruthy();
  expect(screen.getByText("Chưa có nội dung")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Tạo biên bản" })).toBeNull();
});

it("submits selected documents to the report API and displays source warnings", async () => {
  vi.mocked(connectSession).mockResolvedValue(true);
  vi.mocked(startReport).mockResolvedValue("report-job");
  vi.mocked(waitForJob).mockResolvedValueOnce({ report: "# Báo cáo thử\nCó nguồn.", factCount: 1, warningCount: 2 });
  const user = userEvent.setup();
  const view = render(<App />);
  await screen.findByText(/Đã kết nối backend thử nghiệm/);
  await user.click(screen.getByRole("button", { name: "Tổng hợp báo cáo" }));
  const input = view.container.querySelector('input[type="file"][multiple]') as HTMLInputElement;
  const document = new File(["Dữ liệu mẫu"], "report.txt", { type: "text/plain" });
  await user.upload(input, document);
  await user.click(screen.getByRole("button", { name: "Tạo báo cáo" }));
  expect(await screen.findByDisplayValue(/Báo cáo thử/)).toBeTruthy();
  expect(screen.getByText("1 dữ kiện có nguồn · 2 cảnh báo")).toBeTruthy();
  expect(startReport).toHaveBeenCalledWith([document], "", []);
});

it("exports the edited report to Word and keeps Excel identified as original facts", async () => {
  vi.mocked(connectSession).mockResolvedValue(true);
  vi.mocked(startReport).mockResolvedValue("report-job");
  vi.mocked(waitForJob).mockResolvedValueOnce({ report: "# Báo cáo gốc", factCount: 1, warningCount: 0 });
  vi.mocked(downloadJobDocument).mockResolvedValueOnce(new Blob(["word"]));
  vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:document"), revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  const user = userEvent.setup();
  const view = render(<App />);
  await screen.findByText(/Đã kết nối backend thử nghiệm/);
  await user.click(screen.getByRole("button", { name: "Tổng hợp báo cáo" }));
  const input = view.container.querySelector('input[type="file"][multiple]') as HTMLInputElement;
  await user.upload(input, new File(["sample"], "report.txt", { type: "text/plain" }));
  await user.click(screen.getByRole("button", { name: "Tạo báo cáo" }));
  const editor = await screen.findByDisplayValue("# Báo cáo gốc");
  await user.clear(editor);
  await user.type(editor, "Nội dung đã chỉnh sửa");
  expect(screen.getByRole("button", { name: "Excel dữ kiện gốc" })).toBeTruthy();
  expect((screen.getByRole("button", { name: "Word" }) as HTMLButtonElement).disabled).toBe(false);
  await user.click(screen.getByRole("button", { name: "Word" }));
  expect(downloadJobDocument).toHaveBeenCalledWith("report-job", "docx", "Nội dung đã chỉnh sửa");
  expect(await screen.findByText(/Đã bắt đầu tải tệp Word/)).toBeTruthy();
});
