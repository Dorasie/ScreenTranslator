# Screen Translator

Ứng dụng Windows dịch văn bản trên màn hình game từ **tiếng Anh sang
tiếng Việt**.

## Mục tiêu

-   Chụp toàn màn hình hoặc một vùng màn hình do người dùng tự chọn.
-   OCR văn bản tiếng Anh trong ảnh.
-   Dịch sang tiếng Việt và hiển thị trong một overlay nổi.
-   Có chế độ chụp một lần và chế độ theo dõi liên tục.
-   Hỗ trợ ba nhóm engine: dịch máy chuyên dụng (MT), LLM cục bộ qua
    Ollama và Cloud API.
-   Có bộ nhớ ngữ cảnh, glossary, cache và theo dõi tài nguyên.
-   Gaming Mode hướng tới mức sử dụng RAM tối đa khoảng **1 GB** cho ứng
    dụng và các thành phần do ứng dụng quản lý.

## Trạng thái quan trọng

Đây là mục tiêu thiết kế, không phải cam kết hiệu năng đã được kiểm
chứng. Phải đo RAM, CPU, độ trễ và độ ổn định trên máy thật trước khi
kết luận đạt giới hạn 1 GB.

## Tài liệu trong thư mục

  -----------------------------------------------------------------------
  Tệp                                 Nội dung
  ----------------------------------- -----------------------------------
  `PROJECT_SPEC.md`                   Đặc tả yêu cầu và phạm vi sản phẩm

  `ARCHITECTURE.md`                   Kiến trúc phần mềm và trách nhiệm
                                      từng module

  `ROADMAP.md`                        Lộ trình phát triển theo từng giai
                                      đoạn

  `AI_AGENT_INSTRUCTIONS.md`          Quy tắc làm việc dành cho
                                      Antigravity hoặc AI coding agent

  `PERFORMANCE.md`                    Ngân sách RAM, tối ưu và cách
                                      benchmark

  `ENGINE_SELECTION.md`               Tiêu chí chọn OCR, MT, LLM và Cloud
                                      API

  `CONTEXT_AND_GLOSSARY.md`           Thiết kế quản lý ngữ cảnh, phiên
                                      dịch và thuật ngữ

  `DECISIONS.md`                      Các quyết định đã chốt và những
                                      điểm chưa chốt
  -----------------------------------------------------------------------

## Nền tảng dự kiến

-   Windows
-   Python 3.12
-   PySide6 / Qt Widgets
-   MSS cho screen capture
-   RapidOCR + ONNX Runtime cho OCR
-   CTranslate2 hoặc ONNX Runtime cho MT, tùy model được chọn
-   Ollama cho LLM cục bộ
-   HTTPX cho Cloud API
-   SQLite cho cache, lịch sử và glossary
-   psutil cho theo dõi tài nguyên

Không cài toàn bộ dependency hoặc tải model ngay từ đầu. Thực hiện theo
`ROADMAP.md`.

## Khởi tạo provider dịch

Chưa có lớp cấu hình ứng dụng riêng; backend khởi tạo provider qua hàm
`translation.create_translation_router`:

```python
from translation import create_translation_router

router = create_translation_router(
    model_dir="models/opus-mt-en-vi-ct2-int8",
    intra_threads=4,
    inter_threads=1,
)
```

Hàm này tạo một `OpusMtProvider` duy nhất, nối vào `TranslationRouter` và
có thể nhận các provider Ollama/Cloud API đã cấu hình qua
`additional_providers`, `primary`, `fallbacks` và `allow_fallback`. Router
sở hữu các provider và đóng chúng khi gọi `router.close()`. Lỗi khởi tạo
OPUS-MT được báo bằng `TranslationConfigError`.

## Cache bản dịch

Cache SQLite chỉ lưu kết quả dịch thành công và metadata provider/model,
không lưu văn bản nguồn, glossary, context hay API key. Truyền cache tùy chọn
vào router hoặc factory:

```python
from translation import TranslationCache, create_translation_router

cache = TranslationCache("translations.sqlite3", max_entries=1000)
router = create_translation_router(cache=cache)
```

Khóa cache phân biệt văn bản nguồn đã chuẩn hóa, cặp ngôn ngữ, provider,
model, glossary/context nếu provider thực sự sử dụng. Cache có thể tắt bằng
`enabled=False`; khi cache gặp lỗi cơ sở dữ liệu, bản dịch vẫn tiếp tục mà
không dùng cache. `router.close()` đóng cả cache.

## Quy tắc cốt lõi

1.  Ưu tiên hoạt động ổn định khi game đang chạy.
2.  Gaming Mode phải nhẹ; LLM cục bộ mặc định tắt.
3.  Không tự động phát hiện game. Người dùng tự chọn vùng hoặc toàn màn
    hình.
4.  OCR và dịch thuật phải là hai thành phần độc lập.
5.  Không chọn model chỉ dựa trên số tham số hoặc lời quảng cáo. Phải
    benchmark.
6.  Không triển khai toàn bộ ứng dụng trong một lần. Xây dựng và kiểm
    thử từng phần.


## Quy tắc và quy trình AI coding

- `AGENTS.md`: quy tắc chung bắt buộc cho mọi coding agent.
- `OPENCODE_DEVELOPER.md`: vai trò và quy tắc triển khai của OpenCode Developer.
- `OPENCODE_REVIEWER.md`: checklist review độc lập.
- `AI_WORKFLOW.md`: quy trình phối hợp Antigravity, OpenCode và Git.

Các tài liệu chỉ dẫn AI được viết bằng tiếng Anh để giảm mơ hồ khi làm
việc với coding agents; tài liệu quy trình dành cho người dùng giữ tiếng Việt.
