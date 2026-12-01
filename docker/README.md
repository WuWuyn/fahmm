# fahmm web: bản xem trước bằng Docker

## Cập nhật từ hai image đã đóng sẵn

Từ PowerShell trong thư mục chứa `fahmm-web-speakers.tar` và `compose.web-experimental.yaml`, sao chép hai tệp lên VPS (thay `VPS` bằng địa chỉ SSH).

```powershell
scp .\fahmm-web-speakers.tar .\compose.web-experimental.yaml root@VPS:/root/fahmm-web-trial-20261130/
```

Xuất các cuộc họp đang mở trước khi thay backend vì dữ liệu phiên ở tmpfs. Trong cửa sổ SSH, nạp image rồi dùng cùng tên dự án Compose để giữ volume Ollama và thống kê.

```sh
cd /root/fahmm-web-trial-20261130/app
export FAHMM_WHISPER_DIR=/root/fahmm-web-trial-20261130/whisper
if [ -r /root/fahmm-web-admin.key ]; then export FAHMM_ADMIN_TOKEN="$(cat /root/fahmm-web-admin.key)"; fi
docker image load -i ../fahmm-web-speakers.tar
docker compose --project-directory "$PWD" -p fahmm-web-experimental -f ../compose.web-experimental.yaml up -d --no-build --no-deps backend frontend
curl --fail http://127.0.0.1:1446/api/session
```

## Phiên âm trực tiếp theo người nói

Trên web, chọn **Phiên âm trực tiếp và phân biệt người nói** trước khi bắt đầu ghi. Trình duyệt gửi âm thanh mono 16 kHz theo từng đoạn 4–10 giây qua cùng đường dẫn `/api/` của nginx. Khi dừng ghi, đoạn cuối được gửi ngay. Tốc độ hiển thị còn phụ thuộc vào thời gian Whisper xử lý và hàng đợi. Microphone và âm thanh máy tính cần HTTPS hoặc localhost.

Whisper trên máy chủ dùng bản Large v3 Turbo đã cấu hình trong Compose. Mô hình CAM++ kèm trong image và sidecar Windows phân biệt giọng theo từng cuộc họp. Nhãn A/B có thể sai khi nói chồng hoặc đoạn quá ngắn. Hồ sơ giọng tạm của web được xóa khi hoàn thành hoặc khi phiên được dọn. Trên Windows, hồ sơ nằm trong checkpoint của cuộc họp để tiếp tục sau khi tạm dừng.

Để cập nhật một bản đang chạy, xuất dữ liệu cần giữ rồi dùng cùng biến môi trường Whisper và quản trị như lần triển khai trước. Chạy `docker compose -f compose.web-experimental.yaml up -d --build --no-deps backend frontend` trong thư mục mã mới. Kiểm tra bằng hai giọng trên một nguồn âm, theo thứ tự A, B rồi A. Sau khi dừng, dùng trực tiếp bản phiên âm để xuất hoặc tạo biên bản.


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

## Trang quản trị thử nghiệm

Trang quản trị chạy ở cổng localhost `1447` trên máy chủ và yêu cầu khóa riêng tối thiểu 32 byte. Tính năng đếm **phiên ẩn danh mới** và các tác vụ được chấp nhận, không đếm người duy nhất hay số lượt tải lại trang. Phiên chưa hết hạn không đồng nghĩa với số người trực tuyến. Số liệu theo ngày UTC, bắt đầu được thu thập sau khi phiên bản này chạy; dữ liệu tổng hợp được giữ tối đa 90 ngày trong volume `fahmm-stats`, độc lập với dữ liệu họp tạm. Quá trình dọn thống kê chạy định kỳ khi backend hoạt động. Số liệu chỉ mang tính vận hành, có thể thiếu một sự kiện nếu máy chủ dừng ngay sau khi nhận yêu cầu. Hủy trong hàng đợi không được tính vào số hoàn tất/lỗi.

Chuẩn bị khóa tại VPS, giữ riêng tệp này và không gửi khóa vào chat. Tạo khóa mới **chỉ một lần**, không ghi đè tệp đã có:

```sh
umask 077
test ! -e /root/fahmm-web-admin.key && openssl rand -hex 32 > /root/fahmm-web-admin.key
export FAHMM_ADMIN_TOKEN="$(cat /root/fahmm-web-admin.key)"
export FAHMM_WHISPER_DIR=/root/fahmm-web-trial-20261130/whisper
docker compose -f compose.web-experimental.yaml up -d --build
```

Mỗi khi chạy lại Compose cần đặt cả hai biến môi trường như trên. Không dùng `docker compose config` để chia sẻ cấu hình khi khóa đang ở môi trường vì lệnh có thể hiện khóa. Trên Windows tạo tunnel riêng `ssh -N -L 1447:127.0.0.1:1447 root@<vps>` rồi mở `http://127.0.0.1:1447/`. Lấy khóa từ tệp trên VPS bằng cách xem trực tiếp trong phiên SSH riêng. Không công khai cổng quản trị ra Internet; backend và trang quản trị này vẫn là cấu hình thử nghiệm, chưa được đánh giá để phát hành.
