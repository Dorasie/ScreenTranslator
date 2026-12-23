# Project Specification

## 1. Mô tả sản phẩm

Screen Translator là ứng dụng desktop Windows giúp người dùng đọc hội
thoại tiếng Anh trong game bằng bản dịch tiếng Việt. Ứng dụng lấy hình
ảnh từ màn hình, nhận diện chữ bằng OCR, gửi văn bản đến engine dịch và
hiển thị kết quả trong một cửa sổ overlay.

Ứng dụng không cần tự nhận diện game, không tự cấu hình mọi thứ và không
cần tích hợp sâu vào tiến trình game.

## 2. Người dùng và phần cứng mục tiêu

Máy phát triển/kiểm thử ban đầu:

-   CPU: AMD Ryzen 7 8845HS
-   GPU: Radeon 780M tích hợp
-   RAM: 16 GB LPDDR5X
-   Hệ điều hành: Windows

Người dùng ưu tiên độ mượt và độ ổn định khi chơi game hơn hiệu ứng giao
diện.

## 3. Phạm vi ngôn ngữ

-   Ngôn ngữ nguồn: English.
-   Ngôn ngữ đích: Vietnamese.
-   OCR ban đầu chỉ cần nhận diện tiếng Anh.
-   Không triển khai Nhật → Việt trong phiên bản mục tiêu hiện tại.

## 4. Chức năng bắt buộc

### 4.1 Screen capture

-   Chụp toàn màn hình.
-   Chọn thủ công một vùng chữ trên màn hình.
-   Chụp một lần theo yêu cầu.
-   Theo dõi liên tục theo chu kỳ có thể cấu hình.
-   Có thể tạm dừng và tiếp tục.
-   Không tự động phát hiện tên game hoặc cửa sổ game.

### 4.2 OCR

-   Nhận diện văn bản tiếng Anh.
-   Giữ thứ tự dòng hợp lý.
-   Lọc kết quả rỗng và kết quả trùng lặp.
-   Có ngưỡng tin cậy để loại bỏ nhận diện kém.
-   Không OCR lại nếu vùng ảnh gần như không thay đổi, nếu việc so sánh
    ảnh chứng minh có lợi.
-   OCR độc lập với engine dịch.

### 4.3 Translation engines

Ứng dụng cần một giao diện provider thống nhất cho ba nhóm:

1.  **Machine Translation (MT):** engine mặc định trong Gaming Mode. Ưu
    tiên model chuyên dịch Anh → Việt, chạy CPU và lượng tử hóa nếu được
    hỗ trợ.
2.  **Local LLM:** kết nối Ollama để dịch câu cần ngữ cảnh hoặc xử lý
    trường hợp đặc biệt. Mặc định tắt trong Gaming Mode.
3.  **Cloud API:** cho phép cấu hình API key, endpoint và model. Không
    khóa ứng dụng vào một nhà cung cấp duy nhất.

Người dùng có thể chọn engine thủ công. Có thể bổ sung quy tắc fallback
sau khi từng provider hoạt động ổn định.

### 4.4 Overlay

-   Cửa sổ nổi hiển thị bản dịch.
-   Có thể kéo, đổi kích thước và điều chỉnh độ trong suốt.
-   Có tùy chọn nền dễ đọc.
-   Không che quá nhiều nội dung game.
-   Có thể ẩn/hiện bằng hotkey.
-   Không cần hiệu ứng chuyển động hoặc hoạt ảnh nặng.

### 4.5 Dashboard và Settings

Dashboard cần có:

-   Chọn vùng hoặc toàn màn hình.
-   Chọn chế độ chụp một lần/liên tục.
-   Chọn engine dịch.
-   Nút Start, Pause, Stop.
-   Trạng thái OCR và dịch.
-   Chỉ số tài nguyên cơ bản.

Settings nâng cao cần có:

-   Chu kỳ chụp.
-   Ngưỡng thay đổi ảnh.
-   Ngưỡng OCR.
-   Cấu hình engine.
-   Cấu hình API.
-   Hotkey.
-   Kích thước, vị trí và độ trong suốt overlay.
-   Thiết lập context, glossary và cache.

Giao diện mặc định dùng dark mode, đơn giản và dễ thao tác.

### 4.6 Vòng đời giao diện

Khi người dùng nhấn Start Translation:

-   Dashboard tự ẩn hoặc thu nhỏ.
-   Bộ xử lý nền tiếp tục hoạt động.
-   Overlay vẫn hiển thị.
-   Hotkey cho phép mở lại Dashboard hoặc dừng dịch.

Lưu ý: ẩn Dashboard không đồng nghĩa giải phóng toàn bộ RAM hoặc GPU.
Phải dừng timer, animation và công việc UI không cần thiết.

### 4.7 Context Manager và glossary

-   Lưu lịch sử hội thoại theo phiên.
-   Giữ ngữ cảnh trong giới hạn cấu hình.
-   Tự compact khi chạm giới hạn.
-   Tự tạo phiên mới sau số lượt hội thoại cấu hình được.
-   Có thao tác compact thủ công.
-   Có thao tác reset phiên hiện tại.
-   Có thao tác xóa toàn bộ lịch sử và dữ liệu phiên.
-   Glossary lưu tên riêng, địa danh, thuật ngữ game và quy tắc xưng hô.
-   Compact phải giữ lại tóm tắt và glossary cần thiết.
-   Thao tác compact phải an toàn: nếu thất bại, dữ liệu cũ không được
    mất.

### 4.8 Cache

-   Cache kết quả theo văn bản nguồn, engine, model và thiết lập liên
    quan.
-   Không dùng kết quả cache nếu model hoặc cấu hình dịch đã thay đổi mà
    không được tính vào cache key.
-   Có thể xóa cache thủ công.
-   Giới hạn kích thước cache.

### 4.9 Resource monitor

Theo dõi tối thiểu:

-   RAM của tiến trình ứng dụng.
-   CPU của tiến trình.
-   GPU nếu có cách đo đáng tin cậy.
-   Độ trễ OCR.
-   Độ trễ dịch.
-   Số yêu cầu đang chờ.

Nếu không lấy được số liệu GPU đáng tin cậy, hiển thị "không khả dụng"
thay vì tự ước lượng.

## 5. Hai profile vận hành

### Gaming Mode

-   OCR chạy CPU.
-   MT nhẹ là engine mặc định.
-   Local LLM tắt mặc định.
-   API là tùy chọn.
-   Dashboard tự ẩn khi bắt đầu.
-   Overlay tối giản.
-   Giới hạn hàng đợi và không tích lũy ảnh cũ.
-   Mục tiêu RAM: tối đa khoảng 1 GB cho ứng dụng và các thành phần nó
    quản lý; phải đo thực tế.

### Desktop Mode

-   Cho phép dùng Ollama/local LLM.
-   Có thể dùng engine nặng hơn.
-   Dashboard và công cụ quản lý ngữ cảnh có thể hoạt động đầy đủ.
-   Không áp dụng mục tiêu RAM nghiêm ngặt như Gaming Mode.

## 6. Ngoài phạm vi phiên bản đầu

-   Tự động nhận diện game.
-   Tự động chọn vùng hội thoại bằng AI.
-   Dịch giọng nói hoặc âm thanh.
-   Dịch Nhật → Việt.
-   Tích hợp hoặc can thiệp vào tiến trình game.
-   Hệ thống plugin bên thứ ba.
-   Đồng bộ cloud lịch sử giữa nhiều thiết bị.

## 7. Tiêu chí nghiệm thu

-   Chọn được vùng màn hình và chụp toàn màn hình.
-   OCR đúng các dòng tiếng Anh trong bộ ảnh kiểm thử.
-   Dịch được văn bản Anh → Việt bằng ít nhất một MT provider.
-   Overlay hiển thị bản dịch ổn định.
-   Chế độ liên tục không tạo hàng đợi vô hạn.
-   Có thể dừng/ẩn/hiện bằng hotkey.
-   Context, glossary và cache hoạt động đúng.
-   API key không xuất hiện trong log hoặc source code.
-   Có báo cáo benchmark RAM, CPU và độ trễ trên máy mục tiêu.
