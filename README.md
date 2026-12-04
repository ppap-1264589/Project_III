# Project 3 - Xếp thời khóa biểu THCS

Ứng dụng web cục bộ để quản lý dữ liệu trường THCS trên SQLite (`backend/data/timetable.db`) và xếp thời khóa biểu bằng OR-Tools CP-SAT.

## Chạy thử trên Windows

Cài Python 3.10 trở lên. Từ thư mục gốc của dự án, chạy:

```powershell
.\run.bat
```

Script tạo môi trường Python trong `backend/.venv`, cài thư viện từ `requirements.txt` và khởi động FastAPI (qua `run_server.py`) ở cổng 8000. Mở [trang chủ](http://localhost:8000/) sau khi máy chủ chạy. Để chạy trên cổng khác sau khi đã cài thư viện, mở thư mục `backend` và chạy `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8001`.

## Quản lý dữ liệu và ràng buộc

- [Trang chủ](http://localhost:8000/) hiển thị thống kê dữ liệu đã lưu trong SQLite, tổng số tiết dạy và số tiết từng môn của mỗi giáo viên trong tuần mẫu theo thời khóa biểu đã lưu.
- [Quản trị dữ liệu](http://localhost:8000/admin) hỗ trợ chỉnh sửa lớp, môn, giáo viên, nhu cầu, khung giờ, giờ bận, giới hạn tiết dạy, cụm tiết liền nhau và hàm mục tiêu. **Kiểm tra và lưu** ghi bảng hoặc cấu hình đang mở; **Lưu tất cả thay đổi** ghi toàn bộ thay đổi đang chờ lưu.
- **Môn giáo viên có thể dạy** (`GV_Mon`) chia hai cột: bên trái chọn/bỏ nhiều môn cho từng giáo viên; khi bấm vào một môn của giáo viên, bên phải hiện **Tên giáo viên (Mã giáo viên) - Môn** cùng danh sách chọn các lớp có thể phụ trách lấy từ bảng **Lớp**. Chưa chọn lớp nào nghĩa là có thể phụ trách tất cả các lớp; tick chọn cụ thể sẽ giới hạn chỉ dạy các lớp đã chọn.
- **Nhu cầu tiết học** là ma trận lớp × môn, hỗ trợ chọn vùng, `Ctrl+C`/`Ctrl+V` và bấm chuột phải vào tên lớp để sao chép cùng khối.
- **Khung giờ học** là lưới kéo thả theo tuần (khung loại **Tiết học** và **Hoạt động**).
- **Giờ lớp không thể học** và **Giờ giáo viên không thể dạy** dùng cùng lưới khung giờ để đánh dấu các tiết bị chặn theo tuần.
- **Cụm tiết liền nhau** hỗ trợ chia số tiết của cặp lớp–môn thành các cụm tiết liên tiếp, chọn phân bổ (cùng buổi / khác buổi / khác ngày) và nhóm giáo viên phụ trách từng cụm.
- **Hàm mục tiêu** hỗ trợ chọn giữa tìm lịch hợp lệ hoặc tối ưu giảm tổng số tiết trống xen kẽ của giáo viên giữa hai tiết dạy trong cùng một buổi.

## Xếp thời khóa biểu và xuất kết quả

Ở [trang xếp lịch](http://localhost:8000/timetable), bấm **Tạo thời khóa biểu**. Bộ giải tạo một tuần mẫu đáp ứng toàn bộ ràng buộc (nhu cầu, chuyên môn + lớp phụ trách, cụm tiết liền nhau, giờ bận, giới hạn tiết tuần/ngày) và áp tuần mẫu cho cả học kỳ (bỏ các tiết rơi vào ngày nghỉ cố định).

Sau khi có lịch, có thể xem theo **Lớp** hoặc **Giáo viên**, lưu lời giải vào SQLite (**Lưu thời khóa biểu**), tải lại lời giải đã lưu, hoặc bấm **Tải Excel tuần này** để xuất bảng thời khóa biểu một tuần ra file `.xlsx`.

## Lưu trữ và API

- Toàn bộ dữ liệu được lưu trong file SQLite `backend/data/timetable.db`. Ứng dụng tự tạo bảng còn thiếu và cập nhật schema khi khởi động.
- `/api/timetable/admin-data` (`GET`, `PATCH`, `DELETE`): đọc, cập nhật giao dịch và xóa dữ liệu 10 bảng nghiệp vụ/giờ bận.
- `/api/timetable/constraints/teaching-load` (`GET`, `PATCH`) và `/api/timetable/constraints/lesson-blocks` (`GET`, `PUT`): quản lý định mức tiết và cụm tiết liền nhau.
- `/api/timetable/objective` (`GET`, `PUT`): cấu hình hàm mục tiêu.
- `/api/solve`, `/api/timetable/saved`, `/api/timetable/export`: chạy/dừng bộ giải, lưu lời giải và xuất lịch tuần.

## Build JavaScript trang quản trị

`/admin` tải `frontend/admin.bundle.js` sinh từ `admin.js` và các module trong `frontend/admin/`. Sau khi sửa mã nguồn admin, chạy:

```powershell
node frontend/build_admin.cjs
```

(Hoặc truyền đường dẫn `typescript/lib/typescript.js` làm tham số thứ nhất.)

## Kiểm thử

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests
```
