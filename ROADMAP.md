# Development Roadmap

Phát triển theo từng giai đoạn. Không chuyển sang giai đoạn tiếp theo
nếu giai đoạn hiện tại chưa chạy ổn định.

## Giai đoạn 0 --- Kiểm tra môi trường

Mục tiêu:

-   Kiểm tra Windows, Python, pip và Ollama.
-   Xác định vị trí workspace trên ổ E.
-   Tạo virtual environment.
-   Tạo Git repository nếu người dùng muốn quản lý phiên bản.

Đầu ra:

-   Python chạy được trong venv.
-   Có file `requirements.txt` ban đầu.
-   Có `.gitignore`.
-   Không cài model lớn.

Kiểm thử: chạy một file Python đơn giản từ venv.

## Giai đoạn 1 --- Screen capture

Mục tiêu:

-   Chụp toàn màn hình.
-   Chọn vùng bằng giao diện selector.
-   Chụp một lần.
-   Chụp liên tục theo chu kỳ.
-   Pause/Resume/Stop.

Đầu ra: ảnh được lưu tạm hoặc hiển thị xem trước.

Kiểm thử: chụp nhiều độ phân giải, nhiều màn hình nếu có; xác nhận đúng
vùng và tọa độ.

## Giai đoạn 2 --- OCR

Mục tiêu:

-   Tích hợp OCR tiếng Anh.
-   Trả về text, vị trí và confidence.
-   Làm sạch và lọc dòng trùng.

Đầu ra: màn hình debug hiển thị ảnh và văn bản OCR.

Kiểm thử: dùng một bộ ảnh cố định có lời thoại game, đo độ chính xác và
thời gian.

## Giai đoạn 3 --- Benchmark và chọn MT

Mục tiêu:

-   Tìm model Anh → Việt phù hợp.
-   Đo RAM sau khi load model.
-   Đo thời gian khởi tạo và độ trễ mỗi câu.
-   Đánh giá chất lượng bằng cùng một bộ câu thoại.

Đầu ra: bảng so sánh và quyết định model.

Không tải nhiều model vào RAM cùng lúc. Thử từng model, unload trước khi
thử model tiếp theo.

## Giai đoạn 4 --- Translation Provider và cache

Mục tiêu:

-   Xây interface provider.
-   Tích hợp MT đầu tiên.
-   Cache kết quả.
-   Timeout và xử lý lỗi.

Đầu ra: nhập câu tiếng Anh và nhận bản dịch tiếng Việt.

Kiểm thử: câu lặp phải lấy từ cache; đổi model phải tạo cache key khác.

## Giai đoạn 5 --- Cloud API

Mục tiêu:

-   Cấu hình endpoint, model và API key.
-   Timeout, retry có giới hạn.
-   Không log bí mật.
-   Có thể tắt hoàn toàn khi chơi game.

Đầu ra: một API provider hoạt động độc lập với MT.

## Giai đoạn 6 --- Ollama provider

Mục tiêu:

-   Liệt kê model Ollama có sẵn.
-   Gửi yêu cầu dịch.
-   Cho phép cấu hình model và keep-alive.
-   Có thao tác unload khi cần.

Đầu ra: LLM cục bộ là engine tùy chọn trong Desktop Mode.

Không bật mặc định trong Gaming Mode.

## Giai đoạn 7 --- Context và glossary

Mục tiêu:

-   Lưu phiên và lịch sử.
-   Glossary có thể chỉnh sửa.
-   Compact thủ công và tự động.
-   Reset phiên.
-   Xóa lịch sử.
-   Backup an toàn trước compact.

Đầu ra: bản dịch nhất quán hơn trong hội thoại dài.

## Giai đoạn 8 --- Dashboard và overlay

Mục tiêu:

-   Dashboard dark mode.
-   Overlay có thể kéo, chỉnh kích thước và độ trong suốt.
-   Hotkey.
-   Start tự ẩn Dashboard.
-   Pause/Stop và mở lại Dashboard.

Đầu ra: dùng được trong game.

## Giai đoạn 9 --- Tối ưu và kiểm thử tích hợp

Mục tiêu:

-   Đo RAM, CPU, độ trễ.
-   Kiểm tra hàng đợi.
-   Kiểm tra rò rỉ bộ nhớ.
-   Kiểm tra độ ổn định khi chạy lâu.
-   Đánh giá tương thích với game chạy fullscreen/borderless.

Đầu ra: báo cáo benchmark và danh sách lỗi còn lại.

## Giai đoạn 10 --- Đóng gói

Chỉ thực hiện sau khi các chức năng cốt lõi ổn định.

-   Đóng gói Windows.
-   Kiểm tra đường dẫn model và config.
-   Kiểm tra máy không có Python.
-   Viết hướng dẫn cài đặt và gỡ cài đặt.

## Quy tắc hoàn thành mỗi giai đoạn

Mỗi giai đoạn phải có:

1.  Danh sách file tạo/sửa.
2.  Giải thích vai trò file.
3.  Lệnh chạy.
4.  Kết quả mong đợi.
5.  Kiểm thử thực tế.
6.  Các lỗi đã biết.
7.  Xác nhận của người dùng trước khi chuyển giai đoạn.


## Ghi nhận prototype đã kiểm thử trên máy phát triển

Các mục dưới đây là kết quả thử nghiệm độc lập trước khi tích hợp vào ứng dụng;
không có nghĩa các module sản phẩm đã hoàn thành:

- Python 3.12 virtual environment đã được tạo và kích hoạt.
- PySide6, MSS, Pillow, psutil và HTTPX đã cài đặt.
- RapidOCR và ONNX Runtime CPU đã cài đặt; `rapidocr check` chạy thành công.
- Thử nghiệm chụp toàn màn hình bằng MSS và OCR bằng RapidOCR đã nhận diện
  được văn bản tiếng Anh trên ảnh thử nghiệm.
- Thử nghiệm chọn vùng bằng PySide6 đã xử lý được Windows display scaling
  125% và trả về vùng crop đúng.

Các bước tiếp theo vẫn cần kiểm tra trạng thái Git, chuẩn hóa cấu trúc workspace,
requirements và `.gitignore` trước khi tích hợp prototype vào ứng dụng.
