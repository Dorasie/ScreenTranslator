# AI Workflow — Antigravity, OpenCode, and Git

Tài liệu này quy định cách phối hợp hai công cụ để tránh sửa trùng file,
mất thay đổi hoặc tiêu tốn token vào những việc không cần thiết.

## 1. Phân công vai trò

### Antigravity — Planner / Architect

- Đọc yêu cầu và tài liệu dự án.
- Phân tích vấn đề, đề xuất kiến trúc và chia nhỏ công việc.
- Làm rõ các quyết định chưa chốt.
- Viết task brief có phạm vi, file liên quan và tiêu chí nghiệm thu.
- Đánh giá kết quả tổng thể sau khi OpenCode bàn giao.

Antigravity không nên đồng thời chỉnh sửa một file mà OpenCode đang triển
khai.

### OpenCode — Developer

- Nhận task brief đã được thống nhất.
- Kiểm tra trạng thái repository trước khi sửa.
- Triển khai đúng phạm vi.
- Chạy test và báo cáo kết quả thực tế.
- Không tự ý mở rộng task hoặc đổi quyết định kiến trúc.

### OpenCode Reviewer — Reviewer

- Kiểm tra diff độc lập.
- Đối chiếu yêu cầu, kiến trúc, hiệu năng, bảo mật và test.
- Nêu findings theo mức độ nghiêm trọng.
- Không tự sửa code trong lượt review trừ khi được giao riêng.

### Người dùng — Decision owner

Người dùng quyết định các thay đổi ảnh hưởng đến phạm vi, kiến trúc,
dependency lớn, model, dữ liệu cá nhân, chi phí API và việc commit.

## 2. Luồng công việc chuẩn

1. Người dùng mô tả một mục tiêu nhỏ.
2. Antigravity đọc tài liệu và tạo task brief.
3. Người dùng duyệt task brief.
4. OpenCode Developer triển khai.
5. OpenCode Reviewer kiểm tra diff.
6. Nếu có findings, Developer sửa đúng các findings được chấp nhận.
7. Antigravity đánh giá lại kết quả và mức độ phù hợp với roadmap.
8. Người dùng kiểm tra thao tác thực tế nếu cần.
9. Chỉ commit khi người dùng cho phép hoặc quy trình đã được cho phép rõ.

## 3. Mẫu task brief

Mỗi task nên có:

- **Goal:** Kết quả cần đạt.
- **Why:** Vì sao cần làm.
- **Scope:** Việc được phép thực hiện.
- **Out of scope:** Việc không được làm trong task này.
- **Files:** File dự kiến đọc/sửa/tạo.
- **Constraints:** Ràng buộc kiến trúc, RAM, bảo mật và dependency.
- **Acceptance criteria:** Điều kiện nghiệm thu có thể kiểm tra.
- **Tests:** Lệnh/test dự kiến chạy.
- **Open decisions:** Câu hỏi cần người dùng quyết định.

## 4. Quy tắc tránh xung đột

- Chỉ một agent được quyền chỉnh sửa một nhóm file tại một thời điểm.
- Khi OpenCode đang code, Antigravity chỉ phân tích/review, không ghi đè
  cùng file.
- Trước khi bắt đầu task mới, kiểm tra `git status` và diff.
- Không dùng `git reset --hard`, `git clean`, hoặc thao tác phá hủy thay
  đổi chưa commit.
- Nếu phát hiện file đã bị agent khác sửa, dừng và đối chiếu thay vì ghi đè.

## 5. Quy tắc Git đề xuất

- Giữ `main` ở trạng thái có thể chạy.
- Mỗi task có thể dùng một branch riêng khi thay đổi đủ lớn.
- Commit nhỏ, mô tả đúng nội dung; không gom nhiều chức năng không liên quan.
- Không commit `.env`, API key, model weights, cache, ảnh debug riêng tư
  hoặc dữ liệu người dùng.
- Không tự commit, push hoặc tạo pull request nếu chưa được cho phép.
- Trước khi hoàn tất task, cung cấp `git status` và tóm tắt diff.

## 6. Mẫu báo cáo bàn giao

**Implemented**
- ...

**Files changed**
- ...

**Tests**
- Command:
- Result:

**Reviewer findings**
- ...

**Known limitations**
- ...

**User action required**
- ...

**Suggested next task**
- ...

## 7. Nguyên tắc quan trọng

Không giao cho hai công cụ cùng triển khai một task song song trên cùng
working tree. Có thể dùng Antigravity để phân tích trong khi OpenCode code,
nhưng chỉ một bên được chỉnh sửa cùng một file tại một thời điểm.
