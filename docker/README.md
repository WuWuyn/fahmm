# fahmm web: bản xem trước bằng Docker

Cấu hình này chỉ đóng gói **giao diện xem trước**. Mã nguồn có lựa chọn ghi microphone, âm thanh máy tính hoặc cả hai, cùng điều khiển tạm dừng/tiếp tục, phát lại và tải bản ghi. Image đã build trước đó cần build lại để nhận thay đổi. Chưa có API web, phiên âm, tạo biên bản bằng AI, báo cáo hoặc lưu trữ dữ liệu trên máy chủ. Không dùng image này làm dịch vụ thực tế.

Từ thư mục gốc của repository, trên máy đã chạy Docker Engine và cài Docker Compose:

```sh
docker compose -f compose.web-preview.yaml up --build -d
docker compose -f compose.web-preview.yaml ps
```

Mở `http://127.0.0.1:1426/` trên chính máy đang chạy Docker. Cổng được giới hạn trên localhost, không tự mở ra Internet.
Trình duyệt hỏi quyền microphone và/hoặc chia sẻ màn hình khi bắt đầu ghi. Với âm thanh máy tính, chọn màn hình hoặc thẻ và bật chia sẻ âm thanh trong hộp thoại; khả năng hỗ trợ phụ thuộc trình duyệt và hệ điều hành. Ứng dụng chỉ ghi âm thanh, không ghi video. Ghi âm yêu cầu ngữ cảnh bảo mật: `localhost` hoặc HTTPS; không dùng địa chỉ HTTP công khai để thử ghi âm.

Nếu Docker chạy trên VPS, thay `ten-dang-nhap` và `dia-chi-vps` bằng thông tin SSH của bạn, rồi tạo SSH tunnel từ PowerShell trên máy cá nhân (giữ cửa sổ SSH đang mở):

```powershell
ssh -L 1426:127.0.0.1:1426 ten-dang-nhap@dia-chi-vps
```

Sau khi đăng nhập, mở `http://127.0.0.1:1426/` trên máy cá nhân. Không gửi mật khẩu hoặc khóa SSH qua chat.

Để dừng riêng bản xem trước này khi không dùng:

```sh
docker compose -f compose.web-preview.yaml stop
```

Lệnh trên dừng container của project xem trước, không xóa dữ liệu hoặc dừng các dịch vụ Docker khác. Việc triển khai web thật cần thêm backend, cách ly phiên, hàng đợi, model và kiểm thử theo `docs/web-deployment-preparation.md`.

## Cấu hình backend thử nghiệm

`compose.web-experimental.yaml` là cấu hình phát triển **riêng**, chưa phải bản phát hành. Nó gồm giao diện, một tiến trình API/worker và Ollama, chỉ bind giao diện tới `127.0.0.1:1446`; không mở cổng Ollama ra ngoài. Dữ liệu phiên và hàng đợi nằm trên tmpfs và sẽ mất khi container bị dừng hoặc khởi động lại. Thư mục model Whisper gắn chỉ đọc; model Qwen lưu trong Docker volume riêng.

Trước khi chạy cần có thư mục model faster-whisper đầy đủ trên máy chạy Docker, bảo đảm UID `10001` có quyền đọc, và đủ RAM cho cả backend, Ollama lẫn các dịch vụ khác. Chỉ dùng dữ liệu giả lập; chưa có kiểm thử model thật, giới hạn giải mã âm thanh hoặc xử lý tài liệu độc hại đầy đủ. Cấu hình phụ thuộc Python chưa được khóa hoàn chỉnh. **Không công khai hoặc dùng dữ liệu thật với cấu hình này.**

Ví dụ trên Linux, sau khi thay đường dẫn model bằng thư mục thật:

```sh
export FAHMM_WHISPER_DIR=/duong/dan/model-whisper
docker compose -f compose.web-experimental.yaml up -d --build
docker compose -f compose.web-experimental.yaml exec ollama ollama pull qwen3:4b-instruct-2507-q4_K_M
```

Sau đó mở `http://127.0.0.1:1446/` trên máy chạy Docker hoặc qua SSH tunnel. Việc tải Qwen cần mạng và dung lượng riêng; model Whisper không được tự tải. Lệnh `stop` chỉ dừng các container thuộc cấu hình này:

```sh
docker compose -f compose.web-experimental.yaml stop
```

Không dùng `down -v` nếu muốn giữ Docker volume model.
