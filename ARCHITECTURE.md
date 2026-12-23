# Architecture

## 1. Nguyên tắc kiến trúc

-   Tách capture, OCR, translation, context, storage và UI.
-   UI không thực hiện OCR hoặc gọi model trực tiếp.
-   Dùng interface/provider để có thể thay engine mà không viết lại
    pipeline.
-   Tác vụ nặng chạy ngoài UI thread.
-   Có giới hạn hàng đợi và cơ chế hủy tác vụ.
-   Chỉ lưu dữ liệu cần thiết; không giữ ảnh chụp màn hình lâu hơn mức
    cần thiết.

## 2. Pipeline tổng quát

``` text
Screen Capture
      |
      v
Change Detection
      |
      v
OCR (English)
      |
      v
Text Cleanup / Deduplication
      |
      v
Context + Glossary
      |
      v
Translation Router
   /      |       \
  MT    Local LLM  Cloud API
   \      |       /
      v
Translation Cache
      |
      v
Overlay
```

Luồng này là mô hình logic. Cache có thể được tra cứu trước khi gọi
engine để tránh dịch lặp.

## 3. Cấu trúc thư mục đề xuất

``` text
ScreenTranslator/
├── README.md
├── PROJECT_SPEC.md
├── ARCHITECTURE.md
├── ROADMAP.md
├── AI_AGENT_INSTRUCTIONS.md
├── PERFORMANCE.md
├── ENGINE_SELECTION.md
├── CONTEXT_AND_GLOSSARY.md
├── DECISIONS.md
├── main.py
├── requirements.txt
├── .env.example
├── .gitignore
├── config/
│   ├── settings.py
│   └── profiles.py
├── capture/
│   ├── screen_capture.py
│   ├── region_selector.py
│   └── change_detector.py
├── ocr/
│   ├── ocr_engine.py
│   └── text_processor.py
├── engines/
│   ├── base_provider.py
│   ├── mt/
│   ├── llm/
│   └── api/
├── translation/
│   ├── router.py
│   └── translation_cache.py
├── context_manager/
│   ├── session_manager.py
│   ├── context_compactor.py
│   └── glossary.py
├── resource_manager/
│   ├── ram_monitor.py
│   ├── cpu_monitor.py
│   └── model_manager.py
├── interface/
│   ├── dashboard.py
│   ├── overlay.py
│   ├── settings.py
│   ├── hotkeys.py
│   └── window_lifecycle.py
├── storage/
│   └── database.py
└── tests/
```

Không bắt buộc tạo toàn bộ thư mục ngay ngày đầu. Chỉ tạo module khi
roadmap yêu cầu.

## 4. Trách nhiệm từng lớp

### Capture

-   Lấy ảnh màn hình hoặc vùng đã chọn.
-   Chuẩn hóa ảnh đầu vào.
-   Không biết engine OCR hoặc engine dịch nào đang dùng.

### Change Detection

-   So sánh ảnh hiện tại với ảnh trước.
-   Bỏ qua ảnh không thay đổi đáng kể.
-   Có thể dùng hash hoặc phép đo sai khác nhẹ.
-   Không được làm mất đoạn hội thoại mới chỉ vì ngưỡng quá cao.

### OCR

-   Nhận ảnh và trả về các vùng văn bản, nội dung, vị trí và confidence.
-   Không dịch văn bản.
-   Có thể thay backend OCR mà không đổi capture.

### Text Processor

-   Chuẩn hóa khoảng trắng.
-   Ghép dòng khi phù hợp.
-   Lọc nội dung trùng.
-   Giữ thông tin vị trí để overlay có thể tham chiếu nếu cần.

### Translation Provider

Tất cả provider cần tuân theo một interface thống nhất, ví dụ:

``` python
class TranslationProvider:
    def translate(self, text: str, context=None, glossary=None) -> str:
        raise NotImplementedError
```

Đây chỉ là phác thảo interface; cần quyết định đồng bộ hay bất đồng bộ
sau khi prototype pipeline.

### Translation Router

-   Chọn provider đang hoạt động.
-   Áp dụng timeout.
-   Kiểm soát số tác vụ đồng thời.
-   Fallback chỉ khi người dùng bật.
-   Không tự động chuyển sang engine tốn RAM mà không báo.

### Context Manager

-   Quản lý phiên, lịch sử, summary và glossary.
-   Tạo context gọn cho provider.
-   Không để lịch sử tăng vô hạn.

### Storage

-   SQLite cho cache, glossary, lịch sử và metadata.
-   Cấu hình ứng dụng lưu riêng.
-   API key không lưu trong SQLite nếu không có thiết kế bảo vệ phù hợp.

### UI

-   Chỉ nhận trạng thái và kết quả từ service.
-   Không chạy model hoặc OCR trong UI thread.
-   Overlay cần nhẹ và không có animation không cần thiết.

## 5. Luồng nền và quản lý hàng đợi

-   UI thread chỉ xử lý sự kiện và vẽ giao diện.
-   Capture, OCR và translation chạy qua worker/thread phù hợp.
-   Giới hạn số ảnh chờ xử lý.
-   Nếu game đổi cảnh liên tục, ưu tiên ảnh mới nhất thay vì xử lý hàng
    loạt ảnh cũ.
-   Có trạng thái rõ ràng: Idle, Capturing, OCR, Translating, Paused,
    Error, Stopped.

## 6. Xử lý lỗi

-   OCR lỗi không được làm crash dashboard.
-   Provider timeout phải trả trạng thái lỗi có thể đọc được.
-   Mất mạng không làm mất lịch sử.
-   Model không khả dụng phải hiển thị thông báo và cho phép chọn
    provider khác.
-   Lỗi compact phải giữ nguyên dữ liệu cũ.
-   Ghi log kỹ thuật nhưng tuyệt đối không ghi API key.
