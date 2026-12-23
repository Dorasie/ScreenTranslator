# Engine Selection

## 1. Nguyên tắc

Chưa chọn model dịch cuối cùng. Cần benchmark một số ứng viên trên cùng
bộ câu thoại trước khi quyết định.

Đích sử dụng là dịch **English → Vietnamese** trong game, không phải
dịch tài liệu dài hoặc hội thoại thông thường.

## 2. Tiêu chí chọn MT

Đánh giá theo thứ tự:

1.  Chất lượng dịch câu thoại game.
2.  Khả năng xử lý thành ngữ, câu ngắn và câu thiếu chủ ngữ.
3.  Tính nhất quán tên nhân vật và thuật ngữ.
4.  RAM sau khi load.
5.  Độ trễ trên CPU Ryzen 7 8845HS.
6.  Kích thước tải xuống.
7.  Khả năng chạy offline.
8.  License và điều kiện sử dụng.

Không đánh giá model chỉ bằng số tham số hoặc kích thước file.

## 3. Bộ kiểm thử dịch

Tạo bộ câu thử nghiệm gồm:

-   Câu hội thoại ngắn.
-   Câu dài có nhiều mệnh đề.
-   Thành ngữ và tiếng lóng.
-   Câu nói mỉa mai.
-   Câu không có chủ ngữ rõ ràng.
-   Câu có tên riêng.
-   Câu có thuật ngữ giả tưởng.
-   Câu có đại từ/xưng hô phụ thuộc quan hệ nhân vật.

Mỗi model nhận đúng cùng một bộ câu. Người đánh giá chấm:

-   Đúng nghĩa.
-   Tự nhiên trong tiếng Việt.
-   Giữ sắc thái nhân vật.
-   Nhất quán thuật ngữ.
-   Không tự thêm thông tin.

## 4. Các hướng model cần khảo sát

Có thể khảo sát các dòng model dịch máy như OPUS-MT/MarianMT, NLLB hoặc
model MT phù hợp khác. Đây chỉ là danh sách hướng nghiên cứu, không phải
khẳng định model nào chắc chắn phù hợp nhất.

Trước khi tải cần kiểm tra:

-   Có đúng cặp ngôn ngữ Anh → Việt không.
-   Có checkpoint phù hợp không.
-   License.
-   Kích thước model thực tế.
-   Backend inference được hỗ trợ.
-   RAM thực tế sau khi load.
-   Chất lượng dịch trên bộ test game.

Không tải nhiều model cùng lúc.

## 5. OCR

OCR là thành phần độc lập với dịch thuật. Có thể bắt đầu khảo sát
RapidOCR với ONNX Runtime CPU.

Đánh giá:

-   Độ chính xác với font game.
-   Khả năng nhận diện chữ có viền/bóng.
-   Văn bản trên nền nhiều màu.
-   Chữ nhỏ.
-   Nhiều dòng.
-   Thời gian xử lý và RAM.

Không mặc định OCR hoạt động tốt chỉ vì nó nhận diện được ảnh văn bản
thông thường.

## 6. Local LLM qua Ollama

LLM là engine phụ, không phải lựa chọn mặc định trong Gaming Mode.

Dùng khi:

-   Câu cần ngữ cảnh dài.
-   Cần giữ giọng nhân vật.
-   MT tạo ra bản dịch khó hiểu.
-   Người dùng đang ở Desktop Mode.

Cần đo RAM riêng của Ollama và model. Không để Ollama tự tải model mới
mà không có sự đồng ý của người dùng.

## 7. Cloud API

Cho phép cấu hình:

-   Provider hoặc endpoint tương thích.
-   Model.
-   API key.
-   Timeout.
-   Giới hạn retry.
-   Giới hạn độ dài đầu vào.

Cloud API có thể có chất lượng cao nhưng cần Internet và có thể phát
sinh chi phí. Không tự gửi ảnh màn hình lên cloud; mặc định chỉ gửi văn
bản OCR cần dịch.

## 8. Quyết định cuối cùng

Tạo bảng benchmark trước khi chốt:

  ------------------------------------------------------------------------
  Model    Cặp ngôn    RAM peak      Độ trễ  Chất lượng License   Kết luận
           ngữ                                      / 5           
  -------- -------- ----------- ----------- ----------- --------- --------
  Ứng viên EN → VI      Chưa đo     Chưa đo   Chưa chấm Cần kiểm  Chưa
  A                                                     tra       chọn

  Ứng viên EN → VI      Chưa đo     Chưa đo   Chưa chấm Cần kiểm  Chưa
  B                                                     tra       chọn
  ------------------------------------------------------------------------

Không điền số liệu ước đoán vào bảng benchmark.
