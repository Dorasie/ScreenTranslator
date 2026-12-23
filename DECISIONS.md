# Decisions and Open Questions

Tài liệu ghi lại những điều đã chốt và những điều còn cần thử nghiệm.
Cập nhật khi có quyết định mới.

## 1. Đã chốt

  Hạng mục         Quyết định
  ---------------- --------------------------------------------
  Tên dự án        Screen Translator
  Nền tảng         Windows desktop
  Ngôn ngữ nguồn   English
  Ngôn ngữ đích    Vietnamese
  Mục đích         Dịch chữ/hội thoại trong game
  Capture          Toàn màn hình hoặc vùng chọn thủ công
  Game detection   Không cần
  OCR              Tách riêng khỏi translation engine
  Engine           MT, Local LLM qua Ollama, Cloud API
  Overlay          Cửa sổ nổi hiển thị bản dịch
  UI               PySide6 / Qt Widgets dự kiến
  Gaming Mode      Ưu tiên nhẹ, LLM tắt mặc định
  RAM              Mục tiêu khoảng 1 GB, cần benchmark
  Phát triển       Từng giai đoạn, kiểm thử trước khi đi tiếp

## 2. Chưa chốt

-   Model MT Anh → Việt cụ thể.
-   Backend inference cuối cùng cho MT.
-   Model OCR cuối cùng.
-   Chu kỳ capture mặc định.
-   Cách xác định ảnh thay đổi.
-   Hotkey mặc định.
-   Overlay hiển thị một dòng, nhiều dòng hay lịch sử cuộn.
-   Cloud API provider mặc định (nếu có).
-   Có lưu ảnh debug hay không.

## 3. Quy tắc cập nhật quyết định

Khi thay đổi một quyết định:

1.  Ghi quyết định mới.
2.  Ghi lý do.
3.  Ghi ảnh hưởng đến RAM, dependency và kiến trúc.
4.  Cập nhật các tài liệu liên quan.
5.  Không để tài liệu cũ mâu thuẫn với quyết định mới.

## 4. Quyết định về model

Không chốt model chỉ bằng cảm tính. Cần có benchmark gồm chất lượng,
RAM, độ trễ, license và khả năng chạy offline.
