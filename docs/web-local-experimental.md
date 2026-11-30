# Thử kết nối web trên máy phát triển

Đây là bản **thử nghiệm cục bộ**, chưa phải bản triển khai VPS. Chỉ dùng dữ liệu giả lập: bản này có thể ghi âm thanh, transcript và biên bản tạm trên ổ đĩa của máy phát triển; nếu chương trình hoặc máy dừng bất thường, tệp tạm có thể còn lại. Chưa bảo đảm lưu chỉ trong RAM.

Luồng đã được nối: giao diện → API phiên ẩn danh → hàng đợi một tác vụ → Whisper → chỉnh sửa phiên âm → Qwen → bản nháp có mốc nguồn → xuất TXT hoặc Word. Báo cáo thử nghiệm nhận tối đa 10 tài liệu PDF, DOCX, XLSX, TXT hoặc Markdown và/hoặc phiên âm hiện tại, rồi dùng pipeline trích xuất nguồn của fahmm để tạo bản nháp. Báo cáo có thể xuất TXT, Word hoặc Excel; Word dùng văn bản đã chỉnh sửa, còn Excel chứa dữ kiện trích xuất gốc và **không** tự cập nhật theo các chỉnh sửa văn bản báo cáo. Hai luồng mới được kiểm thử bằng model giả lập, chưa được xác nhận với model thật trong lần này. Biên bản hiện là tóm tắt theo từng phần, **chưa tương đương đầy đủ biên bản có cấu trúc của desktop**. Ghi âm máy tính trên web dùng hộp thoại chia sẻ màn hình và cần chọn chia sẻ âm thanh; khả năng hỗ trợ tùy trình duyệt và hệ điều hành, mới kiểm thử bằng thiết bị giả lập. Có thể gửi yêu cầu hủy, nhưng một lệnh model đang chạy có thể phải hoàn tất hoặc hết thời gian chờ trước khi tác vụ thực sự dừng.

Phiên mặc định hết hạn sau **2 giờ không hoạt động**; bộ dọn dẹp chạy định kỳ và không xóa phiên khi tác vụ đang chờ hoặc đang chạy. Người dùng cũng có thể kết thúc phiên khi không còn tác vụ. Các giới hạn thử nghiệm gồm một tác vụ đang chạy toàn hệ thống, tối đa 20 tác vụ chờ, tối đa một tác vụ đang chờ/chạy mỗi phiên, 20 tác vụ trong lịch sử mỗi phiên và hạn mức dữ liệu tải lên. Dung lượng dành trước tính gấp đôi kích thước yêu cầu để dự trù bản sao tạm trong quá trình tải.

API chỉ được khởi chạy trên `127.0.0.1:1427`. Không mở cổng đó ra Internet, không dùng Flask development server hoặc cấu hình này làm dịch vụ công khai. Bản Docker tại cổng `1426` vẫn chỉ là giao diện tĩnh, chưa chứa API hoặc model.

## Chuẩn bị

1. Cài phụ thuộc Python của dự án bằng quy trình `uv sync --locked`, rồi cài thêm phụ thuộc thử nghiệm web trong `requirements-web-preview.txt` vào môi trường phát triển. Tệp phụ thuộc web chưa phải bản khóa đầy đủ để phát hành.
2. Cần một thư mục model faster-whisper hợp lệ đã được tải sẵn và Ollama đang chạy trên máy. Model Qwen mặc định: `qwen3:4b-instruct-2507-q4_K_M`. Nếu máy dùng một tên model khác trỏ đến cùng model, truyền tên đó bằng `--model`.
3. Máy cần ít nhất **5 GiB RAM khả dụng** để bắt đầu một tác vụ; đây chỉ là kiểm tra trước khi chạy, không bảo đảm ngăn được mọi trường hợp thiếu RAM trong lúc xử lý. Với cấu hình container thử nghiệm, backend còn đối chiếu giới hạn cgroup và từ chối chạy nếu cấu hình yêu cầu cgroup nhưng không đọc được giới hạn. Không chạy các model nặng khác cùng lúc.

Ví dụ PowerShell, thay đường dẫn model bằng đường dẫn thực tế và chạy từ thư mục gốc repository:

```powershell
uv sync --locked
uv pip install --python .venv/Scripts/python.exe -r requirements-web-preview.txt
& .venv/Scripts/python.exe scripts/run_web_experimental.py --whisper-dir 'DUONG_DAN_MODEL_WHISPER' --model 'qwen3:4b-instruct'
```

Trong cửa sổ PowerShell thứ hai:

```powershell
cd desktop
npm ci
npm run dev:web-experimental
```

Mở `http://127.0.0.1:1428/web-preview.html`. Trình duyệt phải hiển thị trạng thái đã kết nối backend thử nghiệm; trạng thái này không khẳng định các model đã sẵn sàng. Chọn một tệp âm thanh giả lập, bấm **Bắt đầu phiên âm**, rồi **Tạo biên bản**; hoặc sang **Tổng hợp báo cáo** để thử tài liệu. Dữ liệu được xử lý bởi backend trên cùng máy; khi RAM không đủ, tác vụ sẽ từ chối bắt đầu.

Để dừng, nhấn `Ctrl+C` trong mỗi cửa sổ đã khởi chạy. Không xóa dữ liệu hoặc dừng các container và dịch vụ khác.

## Trước khi triển khai

Cần hoàn thiện dọn tệp sau sự cố hoặc khởi động lại, kiểm tra tài liệu độc hại và tệp nén bất thường, ràng buộc thời lượng và nội dung audio trước khi giải mã, theo dõi RAM trong lúc xử lý, kiểm thử cách ly và tải đồng thời, bổ sung các chức năng còn thiếu, sau đó kiểm thử Docker chứa API và model. Cơ chế phiên/dọn dẹp hiện chỉ phối hợp trong một tiến trình web; không nhân nhiều worker HTTP hoặc worker bên ngoài. Có cấu hình `compose.web-experimental.yaml` để chuẩn bị, nhưng image backend và toàn bộ stack đó **chưa được build hoặc kiểm thử** trong lượt này. Cấu hình chi tiết được theo dõi trong `docs/web-deployment-preparation.md`.
