# Performance and RAM Budget

## 1. Mục tiêu

Gaming Mode hướng tới mức RAM tối đa khoảng **1 GB** cho Screen
Translator và các thành phần engine mà ứng dụng chủ động quản lý.

Không được xem đây là con số đã đạt. Phải đo trên máy thật.

## 2. Phân biệt RAM

Báo cáo riêng:

-   RAM tiến trình Screen Translator.
-   RAM tiến trình Ollama nếu Ollama chạy riêng.
-   RAM model server hoặc dịch vụ ngoài tiến trình.
-   RAM toàn hệ thống.

Nếu Ollama dùng 2 GB RAM, không thể tuyên bố toàn bộ giải pháp chỉ dùng
1 GB chỉ vì ứng dụng GUI dùng ít RAM.

## 3. Ngân sách mục tiêu tham khảo

Đây là phân bổ thiết kế ban đầu, không phải benchmark:

  Thành phần                                    Ngân sách mục tiêu
  ------------------------------------------- --------------------
  UI và overlay                                             150 MB
  Capture, xử lý ảnh và OCR                                 250 MB
  MT engine và dữ liệu model đang hoạt động                 300 MB
  Buffer, cache ngắn hạn và phần dự phòng                   300 MB
  **Tổng**                                            **1.000 MB**

Nếu model MT thực tế chiếm quá nhiều RAM, cần đánh giá model khác hoặc
chuyển sang API. Không được ép số liệu để khớp ngân sách.

## 4. Quy tắc tối ưu

-   Dùng OCR CPU trong Gaming Mode.
-   Dùng MT nhẹ; thử INT8 nếu backend hỗ trợ.
-   Không chạy local LLM mặc định.
-   Chỉ giữ một model dịch hoạt động tại một thời điểm.
-   Không giữ toàn bộ ảnh capture trong bộ nhớ.
-   Giới hạn queue.
-   Nếu xử lý chậm, bỏ ảnh cũ và ưu tiên ảnh mới.
-   Cache văn bản đã dịch.
-   Tránh OCR lại khi ảnh không thay đổi.
-   Tắt animation và timer UI không cần thiết.
-   Ẩn Dashboard khi dịch, nhưng giữ Overlay.
-   Unload model khi dừng hoặc khi người dùng chọn chế độ tiết kiệm bộ
    nhớ, nếu backend hỗ trợ.

## 5. Phương pháp benchmark

Với mỗi cấu hình, đo:

1.  RAM sau khi mở ứng dụng nhưng chưa load model.
2.  RAM sau khi load OCR.
3.  RAM sau khi load MT.
4.  RAM khi capture/OCR/dịch liên tục.
5.  Peak RAM trong ít nhất 10--15 phút.
6.  CPU trung bình và đỉnh.
7.  Thời gian OCR.
8.  Thời gian dịch mỗi câu.
9.  Số lượng tác vụ chờ trong queue.
10. RAM sau khi dừng và unload model.

Lặp lại mỗi phép thử ít nhất ba lần nếu có thể.

## 6. Điều kiện test

-   Dùng cùng một vùng màn hình và cùng bộ câu thoại.
-   Ghi rõ độ phân giải.
-   Ghi rõ model, quantization và backend.
-   Ghi rõ Gaming Mode hay Desktop Mode.
-   Ghi rõ game đang chạy hay không.
-   Đóng các ứng dụng không cần thiết trong các lần so sánh.
-   Không so sánh số đo từ các điều kiện khác nhau mà không ghi chú.

## 7. Tiêu chí đạt

Gaming Mode chỉ được đánh dấu đạt khi:

-   Peak RAM nằm trong mục tiêu 1 GB theo phạm vi đo đã định nghĩa.
-   Không tăng RAM liên tục theo thời gian.
-   Queue không tăng vô hạn.
-   Overlay phản hồi ổn định.
-   Không làm game giật rõ rệt.
-   Có số liệu đo và cấu hình tái lập được.

Nếu không đạt, báo cáo thành phần gây tốn RAM và đề xuất thay đổi. Không
được âm thầm giảm độ chính xác OCR hoặc chất lượng dịch mà không thông
báo.
