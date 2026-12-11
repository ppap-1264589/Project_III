# Project 3 - Xếp thời khóa biểu THCS

Ứng dụng web cục bộ để quản lý dữ liệu trường THCS trên SQLite (`backend/data/timetable.db`) và xếp thời khóa biểu bằng OR-Tools CP-SAT.

## Chạy thử trên Windows

Cài Python 3.10 trở lên. Từ thư mục gốc của dự án, chạy:

```powershell
.\run.bat
```

Script tạo môi trường Python trong `backend/.venv`, chỉ chạy `pip install -r requirements.txt` khi chưa có hoặc `requirements.txt` thay đổi, rồi khởi động FastAPI (qua `run_server.py`) ở cổng 8000. Mở [trang chủ](http://localhost:8000/) sau khi máy chủ chạy. Để đổi cổng hoặc địa chỉ lắng nghe, chạy `.\run.bat --port 8001` (hoặc thêm `--host 0.0.0.0`, `--no-reload`).

## Quản lý dữ liệu và ràng buộc

- [Trang chủ](http://localhost:8000/) hiển thị thống kê dữ liệu đã lưu trong SQLite, tổng số tiết dạy và số tiết từng môn của mỗi giáo viên trong tuần mẫu theo thời khóa biểu đã lưu.
- [Quản trị dữ liệu](http://localhost:8000/admin) hỗ trợ chỉnh sửa lớp, môn, giáo viên, nhu cầu, khung giờ, giờ bận, giới hạn tiết dạy, cụm tiết liền nhau và hàm mục tiêu. **Kiểm tra và lưu** ghi bảng hoặc cấu hình đang mở; **Lưu tất cả thay đổi** ghi toàn bộ thay đổi đang chờ lưu.
- **Môn giáo viên có thể dạy** (`teacher_subjects`) chia hai cột: bên trái chọn/bỏ nhiều môn cho từng giáo viên; khi bấm vào một môn của giáo viên, bên phải hiện **Tên giáo viên (Mã giáo viên) - Môn** cùng danh sách chọn các lớp có thể phụ trách lấy từ bảng **Lớp**. Chưa chọn lớp nào nghĩa là có thể phụ trách tất cả các lớp; tick chọn cụ thể sẽ giới hạn chỉ dạy các lớp đã chọn.
- **Nhu cầu tiết học** là ma trận lớp × môn, hỗ trợ chọn vùng, `Ctrl+C`/`Ctrl+V` và bấm chuột phải vào tên lớp để sao chép cùng khối.
- **Khung giờ học** là lưới kéo thả theo tuần (khung loại **Tiết học** và **Hoạt động**).
- **Giờ lớp không thể học**, **Giờ môn không thể tổ chức** và **Giờ giáo viên không thể dạy** dùng cùng lưới khung giờ để đánh dấu các tiết bị chặn theo tuần (có thể chuyển nhanh giữa 3 góc nhìn và xem cảnh báo khóa gián tiếp).
- Bản nháp chưa lưu trên trang quản trị (các bảng dữ liệu, giờ bận, định mức tiết, cụm tiết liền nhau, hàm mục tiêu) được lưu thống nhất trong `sessionStorage` để giữ lại khi tải lại trang và tự xóa khi lưu thành công hoặc bấm **Tải lại từ cơ sở dữ liệu**.
- **Cụm tiết liền nhau** hỗ trợ chia số tiết của cặp lớp–môn thành các cụm tiết liên tiếp, chọn phân bổ (khác buổi / khác ngày) và nhóm giáo viên phụ trách từng cụm.
- **Hàm mục tiêu** hỗ trợ chọn giữa tìm lịch hợp lệ hoặc tối ưu giảm tổng số tiết trống xen kẽ của giáo viên giữa hai tiết dạy trong cùng một buổi.

## Xếp thời khóa biểu và xuất kết quả

Ở [trang xếp lịch](http://localhost:8000/timetable), bấm **Tạo thời khóa biểu**. Bộ giải tạo một tuần mẫu đáp ứng toàn bộ ràng buộc (nhu cầu, chuyên môn + lớp phụ trách, cụm tiết liền nhau, giờ bận, giới hạn tiết tuần/ngày) và áp tuần mẫu cho cả học kỳ (bỏ các tiết rơi vào ngày nghỉ cố định).

Sau khi có lịch, có thể xem theo **Lớp** hoặc **Giáo viên**, lưu lời giải vào SQLite (**Lưu thời khóa biểu**), tải lại lời giải đã lưu, hoặc bấm **Tải Excel tuần này** để xuất bảng thời khóa biểu một tuần ra file `.xlsx`.

## Lưu trữ và API

- Toàn bộ dữ liệu được lưu trong file SQLite `backend/data/timetable.db`. Ứng dụng tự tạo bảng còn thiếu và cập nhật schema khi khởi động.
- `/api/timetable/admin-data` (`GET`, `PATCH`, `DELETE`): đọc, cập nhật giao dịch và xóa dữ liệu 11 bảng nghiệp vụ/giờ bận (dùng tên bảng và cột tiếng Anh trùng khớp 1–1 với `models.py`).
- `/api/timetable/admin-save-all` (`POST`): lưu nguyên tử trong một giao dịch duy nhất toàn bộ thay đổi đang chờ lưu (bảng dữ liệu, định mức tiết, cụm tiết và hàm mục tiêu).
- `/api/timetable/constraints/teaching-load` (`GET`, `PATCH`) và `/api/timetable/constraints/lesson-blocks` (`GET`, `PUT`): quản lý định mức tiết và cụm tiết liền nhau.
- `/api/timetable/objective` (`GET`, `PUT`): cấu hình hàm mục tiêu.
- `/api/solve`, `/api/timetable/saved`, `/api/timetable/export`: chạy/dừng bộ giải (SSE báo kết quả tức thì), lưu lời giải và xuất lịch tuần.

## Mã nguồn JavaScript frontend

Mã nguồn viết bằng ES modules trong thư mục `frontend/` và được FastAPI tự động gộp trong bộ nhớ qua `/bundles/app.js`, `/bundles/admin.js`, `/bundles/timetable.js` (`backend/app/js_bundle.py`) kèm kiểm tra `ETag` (`304 Not Modified`) và tự cập nhật khi file nguồn thay đổi (không cần bước build Node trước khi chạy).

## Kiểm thử

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests
```
