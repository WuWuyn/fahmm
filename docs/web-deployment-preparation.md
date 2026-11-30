# Chuẩn bị đưa fahmm lên web

Tài liệu này ghi lại những điểm cần quyết định trước khi triển khai phiên bản web của fahmm. Hiện tại đây là kế hoạch kỹ thuật, chưa phải xác nhận rằng ứng dụng web hoặc hạ tầng đã được hoàn thành.

Mục tiêu đã xác định: chạy xử lý âm thanh và AI trên VPS cho nhiều người dùng, dự kiến **trên 10 người xử lý đồng thời**. Theo thông tin người dùng cung cấp ngày 30/11/2026, VPS báo Linux kernel 5.15, 20 vCPU, 49 GiB RAM (khoảng 37 GiB khả dụng lúc kiểm tra), 164 GiB trống trên ổ hệ thống và không có swap. `nvidia-smi` không có sẵn; chưa thể kết luận chắc chắn máy có hay không có GPU. Chưa đo hiệu năng trên VPS nên chưa thể xác nhận đáp ứng tải này.

Quyết định của người dùng: **không có tài khoản đăng nhập**, dữ liệu cuộc họp là tạm thời; có nút xuất và cảnh báo khi đóng hoặc rời trang mà kết quả chưa được xuất. Mất dữ liệu do buộc đóng hoặc sự cố đột ngột là giới hạn được chấp nhận. Chi tiết thời hạn hết phiên và giới hạn bộ nhớ vẫn cần cấu hình và công bố rõ trong sản phẩm.

## Kiến trúc dự kiến

Trình duyệt phục vụ giao diện và ghi âm khi được cấp quyền. Một ứng dụng web tạo phiên ẩn danh, kiểm tra quyền theo phiên, nhận tệp và theo dõi trạng thái. Các tác vụ dài được đưa vào hàng đợi có giới hạn; worker xử lý phiên âm và AI theo số lượng tài nguyên cho phép. Âm thanh, transcript và kết quả chỉ được giữ tạm thời theo phiên, có giới hạn dung lượng và thời gian sống. Reverse proxy cung cấp HTTPS và chuyển yêu cầu đến ứng dụng.

Tái sử dụng giao diện React và các chức năng Python hiện có khi phù hợp, nhưng **không đưa thẳng giao thức sidecar hiện tại ra Internet**: giao thức đó được thiết kế cho một phiên desktop tin cậy, có thao tác dựa trên đường dẫn tệp và trạng thái dùng chung. API web cần xác thực, kiểm tra quyền ở máy chủ và cung cấp các thao tác tải lên/tải xuống phù hợp.

Hàng đợi có thể nhận yêu cầu từ trên 10 người, nhưng số tác vụ chạy thực sự cùng lúc phụ thuộc tài nguyên VPS; cần báo rõ trạng thái chờ thay vì hứa mọi tác vụ đều xử lý đồng thời. Không chia sẻ trạng thái báo cáo, thông tin phiên hoặc cuộc họp giữa các phiên.

VPS này đang được dùng một phần tài nguyên và không có swap, vì vậy không nên phân bổ toàn bộ 20 vCPU và 49 GiB RAM cho worker. Giới hạn ban đầu cần thận trọng, sau đó đo CPU, RAM, thời gian chờ và ảnh hưởng lên các dịch vụ đang chạy trước khi tăng tải. Không cài driver NVIDIA chỉ vì thiếu `nvidia-smi`.

Mã `src/fahmm/web/jobs.py` cung cấp nền hàng đợi SQLite cho một máy, cách ly tra cứu theo mã chủ sở hữu và giới hạn các lượt nhận việc. Hàng đợi đã được nối thử với API local, phiên ẩn danh, worker, giao diện và adapter Whisper/Ollama. Luồng tổng thể mới được kiểm thử với model giả lập; model thật chưa được kiểm thử trong lượt này. Đây **chưa** phải dịch vụ sẵn sàng triển khai. Dữ liệu công việc trong SQLite chỉ chứa mã tham chiếu, không chứa nội dung âm thanh hoặc transcript. Backend thử nghiệm có hết hạn phiên và dọn dẹp khi không còn tác vụ, nhưng SQLite và tệp xử lý hiện có thể lưu xuống đĩa, và việc dọn sau sự cố chưa hoàn thiện.

Việc khôi phục trạng thái chạy dở chỉ an toàn sau khi xác nhận các worker cũ thực sự đã dừng; công việc bị gián đoạn không tự chạy lại. SQLite này chỉ dành cho một máy chủ và không thay thế thiết kế hàng đợi phân tán nếu cần mở rộng sang nhiều máy. Nếu đặt toàn bộ dữ liệu tạm trong RAM và máy khởi động lại, không có bảo đảm khôi phục.

## Phiên ẩn danh, lưu tạm và xuất

- Sinh khóa phiên ngẫu nhiên có độ khó đoán cao; chỉ phiên đó được truy cập tệp, kết quả và tác vụ tương ứng. Dùng HTTPS, cookie `HttpOnly`, `Secure`, `SameSite` phù hợp, bảo vệ CSRF và kiểm tra quyền phía máy chủ. Không đưa khóa phiên vào URL hoặc log. Đây là quyền truy cập tạm, không tạo tài khoản đăng nhập.
- Nội dung có thể nằm trong bộ nhớ trình duyệt và vùng lưu tạm trên máy chủ; nếu dùng `tmpfs`, giới hạn dung lượng tổng và theo phiên để không làm cạn RAM của VPS. Xóa sau khi phiên hết hạn hoặc người dùng chủ động kết thúc; có bộ dọn dẹp cho các phiên bị đóng bất thường. Cần kiểm tra thực tế các thư viện xử lý có ghi tệp tạm hoặc log ra đĩa hay không trước khi tuyên bố dữ liệu chỉ nằm trong RAM.
- Có nút xuất kết quả; đánh dấu phiên đã có thay đổi hoặc kết quả mới chưa xuất, và cảnh báo trong ứng dụng trước khi rời quy trình. Khi đóng hoặc tải lại trang, dùng cảnh báo chuẩn của trình duyệt khi được hỗ trợ. Trình duyệt quyết định nội dung cảnh báo, và cảnh báo không bảo đảm xuất hiện khi ứng dụng bị cưỡng chế đóng hoặc sự cố đột ngột.
- Việc bắt đầu tải tệp không chứng minh người dùng đã lưu tệp thành công. Giao diện chỉ nên báo đã bắt đầu xuất, không khẳng định tệp đã được lưu nếu trình duyệt không cung cấp xác nhận đáng tin cậy. Sau khi có kết quả mới hoặc chỉnh sửa, cần cảnh báo xuất lại.
- Phiên ẩn danh có thể mất quyền truy cập nếu trình duyệt bị đóng, xóa cookie hoặc hết hạn. Thông báo thời hạn dữ liệu tạm và nhắc người dùng xuất trước khi hết hạn.

## Model đề xuất

Ưu tiên thử `qwen3:4b-instruct-2507-q4_K_M` (Standard) làm model chính cho biên bản và báo cáo vì đây là lựa chọn được ưu tiên theo bảng so sánh hiện có. Ollama công bố kích thước tải khoảng 2,5 GB. Tải một lần lên ổ VPS, không tải lại cho mỗi người dùng. Dung lượng RAM khi chạy lớn hơn kích thước tệp và phụ thuộc cấu hình context, số tác vụ và hệ thống; phải đo thực tế trên VPS.

Model Qwen dùng để tạo nội dung, không thay thế model Whisper để phiên âm. Model phiên âm cần được tải và dự trù dung lượng, RAM/CPU riêng. Chưa có cơ sở khẳng định Standard có thể phục vụ hơn 10 tác vụ cùng lúc trên VPS này.

## Điểm cần chuyển đổi từ desktop

- Giao diện desktop `desktop/src` gọi bridge Tauri. Giao diện web thử nghiệm riêng đã có adapter/API local, nhưng build Docker hiện tại vẫn chỉ phục vụ bản xem trước tĩnh và chưa đóng gói API hoặc model.
- Giao thức bridge có các lệnh dùng đường dẫn tệp trên máy và trạng thái phục vụ desktop. Các lệnh này không được phép trở thành API công khai nhận đường dẫn do trình duyệt tùy ý cung cấp.
- Ghi âm hiện dùng Windows WASAPI. VPS không thể truy cập trực tiếp microphone và loa trên máy người dùng; trình duyệt cần xin quyền và gửi bản ghi theo quy trình riêng.
- Khóa nhà cung cấp tùy chọn hiện dùng Windows Credential Manager. Trên VPS cần giải pháp quản lý bí mật phù hợp với hệ điều hành và quyền truy cập của từng người dùng.
- Dịch vụ báo cáo kiểm tra Ollama cục bộ tại cổng `11435` và có mã tự khởi động dành cho Windows. Với môi trường khác cần cấu hình dịch vụ Ollama, kết nối và quản lý vòng đời phù hợp; không để cổng model truy cập công khai.
- Bộ xử lý hiện có các thành phần và trạng thái theo phiên desktop, không mặc định cung cấp hàng đợi bền vững hay cách ly nhiều người dùng. Trạng thái tác vụ và quyền sở hữu phải được thiết kế và kiểm thử lại.

## Kiểm tra cấu hình VPS

Sau khi đăng nhập SSH vào VPS Linux, có thể chạy các lệnh sau và gửi lại kết quả, **không gửi mật khẩu hoặc khóa SSH**:

```sh
uname -sr
nproc
free -h
df -h /
command -v nvidia-smi >/dev/null && nvidia-smi
```

Nếu lệnh cuối không in gì, có thể máy không có công cụ NVIDIA hoặc không có GPU NVIDIA; điều đó chưa khẳng định chắc chắn mọi loại GPU đều vắng mặt. Nếu dùng Windows Server, cung cấp phiên bản Windows và số CPU, RAM, ổ đĩa, GPU từ Task Manager hoặc thông số của nhà cung cấp.

Ngoài cấu hình, cần xác định tên miền, số người đang hoạt động đồng thời, thời lượng âm thanh điển hình, mức chờ chấp nhận được, thời gian giữ dữ liệu và nguồn kinh phí hạ tầng.

## Tính năng cần giữ

| Tính năng desktop hiện có | Việc cần làm cho web |
| --- | --- |
| Nhập âm thanh WAV, MP3, M4A, FLAC; kéo thả | Tạo cơ chế tải tệp lên, giới hạn kích thước, kiểm tra định dạng và theo dõi tiến độ. Trình duyệt không cung cấp đường dẫn tệp tùy ý cho máy chủ. |
| Ghi âm hệ thống và microphone, tạm dừng, tiếp tục, phục hồi; phiên âm trực tiếp thử nghiệm | Viết bộ ghi âm cho trình duyệt và kiểm thử riêng quyền microphone, chia sẻ âm thanh và khôi phục. Khả năng thu âm thanh hệ thống tùy trình duyệt và hệ điều hành, không mặc định giống WASAPI trên Windows. |
| Phiên âm Whisper, xem và chỉnh sửa transcript | Chạy tác vụ phiên âm ở worker có đủ CPU/GPU, giữ trạng thái và cho phép theo dõi, hủy và xử lý lỗi. |
| Tạo, sửa và xuất biên bản; dẫn nguồn | Chuyển luồng xử lý sang backend và kiểm tra lại các phiên bản, trích dẫn, tệp xuất và quyền truy cập. |
| Báo cáo từ tài liệu và transcript; ba model hiện có | Thử một model chính trên VPS; giữ khả năng thay cấu hình model phía quản trị, kiểm thử nhập tài liệu, xử lý tác vụ dài và tải kết quả. |
| Cuộc họp, phát âm thanh và tìm đến mốc thời gian | Giữ tạm tệp và metadata theo phiên, hỗ trợ phát và tua có kiểm tra quyền theo phiên; dữ liệu không được xem là thư viện lâu dài. |
| Cài đặt, ngôn ngữ, chế độ riêng tư | Lưu lựa chọn phù hợp trong phiên; giữ cơ chế duyệt trước và xác nhận từng lần gửi nội dung cho nhà cung cấp ngoài. |

## Các quyết định quan trọng

1. **Dịch vụ triển khai:** xác định tên dịch vụ, khả năng chạy Python và các tiến trình dài, hỗ trợ GPU, dung lượng lưu trữ, giới hạn tải lên và thời gian chờ. Một dịch vụ chỉ phục vụ trang tĩnh không tự chạy được Whisper hoặc Ollama.
2. **Nơi xử lý dữ liệu:** nếu xử lý trên máy chủ, âm thanh và transcript phải được chuyển tới máy chủ đó. Đây là thay đổi so với mặc định xử lý cục bộ của ứng dụng Windows; cần thông báo rõ cho người dùng.
3. **Phiên và quyền:** không yêu cầu đăng nhập. Mỗi phiên phải có thông tin xác thực tạm khó đoán, và máy chủ phải kiểm tra quyền cho từng cuộc họp, tệp, báo cáo và tác vụ. Không dùng chung trạng thái giữa các phiên.
4. **Tác vụ dài:** tách xử lý phiên âm và AI khỏi yêu cầu web ngắn; dùng hàng đợi, giới hạn số tác vụ đồng thời, lưu tiến độ và xác định chính sách thử lại để không tạo kết quả trùng. Có cơ chế theo dõi, hủy và khôi phục khi worker dừng.
5. **Lưu trữ tạm:** chọn nơi lưu âm thanh/tài liệu và metadata theo phiên, thời hạn lưu, giới hạn dung lượng và chính sách xóa; chủ động thông báo khi dữ liệu không thể khôi phục. Không đưa tệp họp hoặc khóa truy cập vào Git.
6. **Chi phí và dung lượng:** tính theo số giờ âm thanh, số lượt tạo biên bản, thời gian CPU/GPU, dung lượng lưu trữ và lưu lượng. Benchmark cục bộ 70 phút dùng dữ liệu giọng tổng hợp; không thể lấy trực tiếp làm cam kết hiệu năng cho máy chủ hoặc nhiều người dùng đồng thời.
7. **An toàn trước khi công khai:** dùng HTTPS và kiểm tra quyền theo phiên phía máy chủ; giới hạn kích thước và tốc độ tải lên, loại tệp và số tác vụ; giữ bí mật ở môi trường chạy; tránh ghi âm thanh, transcript hoặc khóa vào log. Kiểm tra quyền xóa và tải xuống bằng một phiên khác.
8. **Theo dõi và vận hành:** có health check, log không chứa nội dung họp, số liệu hàng đợi/tỷ lệ lỗi/thời gian xử lý, cảnh báo và quy trình khôi phục hoặc quay lại phiên bản trước.

## Kiểm thử trước khi triển khai

- Chạy toàn bộ luồng: tải lên hoặc ghi âm → phiên âm → chỉnh sửa → tạo biên bản → tạo báo cáo → tải kết quả, có cả trường hợp lỗi và thử lại.
- Kiểm thử cách ly giữa hai phiên ẩn danh, giới hạn tải lên, tệp sai định dạng và xử lý khi worker hoặc mạng gián đoạn.
- Thử trên trình duyệt và thiết bị mục tiêu; kiểm tra microphone, chia sẻ âm thanh, tua bản ghi và quyền truy cập.
- Đo thời gian, RAM, CPU/GPU và tải đồng thời bằng âm thanh có thời lượng và số người nói đại diện; kiểm tra hết hạn phiên, dọn dẹp và cách ứng dụng xử lý khi dữ liệu không thể khôi phục.
- Kiểm tra giấy phép các model, thư viện và dịch vụ trước khi phát hành; bảo đảm phiên bản triển khai và cấu hình model được ghi nhận.
