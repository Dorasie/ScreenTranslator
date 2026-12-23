# Context Manager and Glossary

## 1. Mục tiêu

Bản dịch hội thoại game cần giữ nhất quán về tên nhân vật, địa danh,
thuật ngữ và cách xưng hô. Context Manager cung cấp thông tin cần thiết
cho engine dịch mà không gửi toàn bộ lịch sử vô hạn.

## 2. Thành phần dữ liệu

Một phiên có thể gồm:

-   Session ID.
-   Thời điểm bắt đầu.
-   Danh sách lượt OCR và bản dịch.
-   Summary ngắn.
-   Glossary liên quan.
-   Số lượt hội thoại.
-   Metadata về engine/model.

Mỗi lượt nên lưu văn bản nguồn, bản dịch, thời gian và metadata cần
thiết. Ảnh chụp không cần lưu mặc định.

## 3. Glossary

Mỗi mục glossary nên có:

-   Term nguồn.
-   Bản dịch ưu tiên.
-   Loại: character, location, item, skill, faction, concept hoặc
    custom.
-   Ghi chú ngữ cảnh.
-   Quy tắc viết hoa nếu cần.
-   Mức ưu tiên.
-   Trạng thái bật/tắt.

Ví dụ minh họa:

  -----------------------------------------------------------------------
  Source            Preferred         Type              Note
                    Vietnamese                          
  ----------------- ----------------- ----------------- -----------------
  Example Character Nhân vật Ví dụ    character         Tên riêng, giữ
                                                        nguyên cách viết
                                                        nếu người dùng
                                                        muốn

  Ancient Core      Lõi Cổ Đại        item              Thuật ngữ giả
                                                        tưởng
  -----------------------------------------------------------------------

Đây là dữ liệu mẫu, không phải thuật ngữ của một game cụ thể.

## 4. Context compaction

Khi lịch sử vượt giới hạn:

1.  Chọn phần lịch sử cũ cần compact.
2.  Tạo summary ngắn về sự kiện, nhân vật và quan hệ cần thiết.
3.  Giữ glossary.
4.  Kiểm tra summary không chứa thông tin bịa thêm.
5.  Ghi dữ liệu mới vào vùng tạm hoặc transaction.
6.  Chỉ thay thế dữ liệu cũ sau khi compact thành công.

Nếu compact thất bại, giữ nguyên lịch sử trước đó.

## 5. Session rotation

Sau số lượt cấu hình được:

-   Tạo session mới.
-   Có thể mang theo summary của phiên trước.
-   Có thể mang theo glossary.
-   Không tự mang toàn bộ lịch sử dài sang phiên mới.
-   Cho phép người dùng thay đổi hành vi này trong Settings.

## 6. Các thao tác thủ công

Phải hỗ trợ:

-   Compact now.
-   Reset current session.
-   Start new session.
-   Clear all history.
-   Clear translation cache.

Các thao tác xóa dữ liệu cần có xác nhận rõ ràng. Không xóa glossary khi
người dùng chỉ reset một session.

## 7. Giới hạn và quyền riêng tư

-   Giới hạn số lượt và kích thước context.
-   Không đưa API key vào context.
-   Không lưu ảnh màn hình nếu không cần.
-   Có tùy chọn tắt lưu lịch sử.
-   Có thể xóa dữ liệu lịch sử và cache độc lập.
