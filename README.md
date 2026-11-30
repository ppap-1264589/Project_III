# Project 3 - Xếp thời khóa biểu THCS

**Trạng thái dự án** · Đã hoàn thành Đồ án 3.

Ứng dụng web cục bộ để nhập dữ liệu trường THCS, chỉnh sửa trên lưới và xếp thời khóa biểu bằng OR-Tools CP-SAT. File Excel mẫu dùng dữ liệu giả định để chạy thử đồ án.

## Chạy thử trên Windows

Cài Python 3.10 trở lên. Từ thư mục gốc của dự án, chạy:

```powershell
.\backend\run.bat
```

Script tạo môi trường Python trong `backend/.venv`, cài thư viện từ `backend/requirements.txt` và khởi động FastAPI ở cổng 8000. Mở [trang chủ](http://localhost:8000/) sau khi máy chủ chạy. Để chạy trên cổng khác sau khi đã cài thư viện, mở thư mục `backend` và chạy `.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8001`.

## Nhập và chỉnh sửa dữ liệu

- [Trang chủ](http://localhost:8000/) dùng để kiểm tra và nhập Excel, xem thống kê dữ liệu đã lưu, tổng số tiết dạy và số tiết từng môn của mỗi giáo viên trong tuần mẫu. Xác nhận nhập Excel sẽ thay thế dữ liệu đầu vào đang lưu.
- [Quản trị dữ liệu](http://localhost:8000/admin) hỗ trợ chỉnh sửa lớp, môn, giáo viên và các ràng buộc. **Kiểm tra và lưu** ghi bảng hoặc cấu hình đang mở. **Lưu tất cả thay đổi** ở thanh quản trị ghi các bảng dữ liệu và bảng giờ bận đã sửa trong một giao dịch. Các cấu hình chuyên biệt dùng nút lưu tại mục tương ứng. **Tải lại từ database** bỏ các thay đổi chưa lưu. Nút xóa dòng hoặc bỏ môn yêu cầu bấm lần hai. Nút xóa toàn bộ nằm trong mục thu gọn ở cuối trang.
- **Môn giáo viên có thể dạy** có cột **Thao tác** để thêm môn. Nút bỏ môn nằm cạnh môn tương ứng.
- **Nhu cầu tiết học** là ma trận lớp × môn, với các cột theo thứ tự của bảng **Môn học**. Kéo để chọn vùng hoặc bấm tên lớp để chọn cả hàng, rồi dùng `Ctrl+C` và `Ctrl+V`. Bấm chuột phải vào tên lớp để sao chép số tiết sang các lớp còn lại cùng khối. Thao tác ghi đè sau lần xác nhận thứ hai.
- **Khung giờ học** là lưới theo tuần. Có thể thêm, kéo, sửa, xóa và sao chép khung giờ qua các ngày. Khung loại **Tiết học** là vị trí bộ giải có thể dùng. Các hoạt động như **Truy bài** được hiển thị trên lưới.
- **Giờ lớp không thể học** và **Giờ giáo viên không thể dạy** dùng cùng khung giờ. Chọn lớp hoặc giáo viên trong dropdown, rồi bấm một tiết, **Sáng**, **Chiều** hoặc tên ngày để chặn hay bỏ chặn theo tuần. Ô đỏ có dấu **X** là tiết bị chặn. Nút buổi chuyển đỏ khi cả buổi đã bị chặn.
- **Cấu hình học kỳ** và **Ngày nghỉ cố định** hỗ trợ gõ ngày theo `dd/mm/yy` hoặc bấm **Mở lịch**. Mã của dòng mới được sinh khi lưu. Dòng trống hoàn toàn được bỏ qua. Nếu ngày sai, thông báo chỉ rõ bảng, dòng và cột.

## Ràng buộc theo tiết và cụm tiết

- **Cho phép / ngăn cấm tiết** có ba bảng theo lớp, giáo viên và môn. Danh sách giáo viên sắp theo mã tăng dần và hiển thị **Tên giáo viên (Mã giáo viên)**. Danh sách môn theo thứ tự của bảng **Môn học**.
- Chọn một ô tiết rồi bấm **+** để tìm và thêm tổ hợp lớp, môn, giáo viên. Xác nhận phương án ở từng phía đã chỉnh, xác nhận tiết bằng dấu **✓**, rồi bấm **Kiểm tra và lưu**. Bấm lại ô tiết đang chọn để bỏ chọn và hủy chỉnh sửa chưa xác nhận của tiết đó.
- Ô giờ bận của lớp hoặc giáo viên không chọn được trong bảng tương ứng. Cả ba bảng loại tổ hợp trùng giờ bận khỏi danh sách thêm mới, kể cả giờ bận vừa đánh dấu trên lưới. Muốn sử dụng lại một giờ bận đã lưu, hãy bỏ chặn rồi lưu bảng giờ bận.
- Danh sách **Cho phép** giới hạn các tổ hợp có thể xếp vào tiết đó. Tiết vẫn có thể để trống. Danh sách **Ngăn cấm** loại các tổ hợp đã chọn khỏi tiết.
- **Cụm tiết liền nhau** có ba chế độ **Theo lớp**, **Theo môn** và **Theo bảng** trên một hàng riêng. Theo lớp và theo môn có thể sao chép hoặc xóa cách chia của mục đang chọn. Nút **Xóa toàn bộ cách chia** áp dụng cho toàn bảng.
- Khi bấm **Xác nhận**, **✓** hoặc áp dụng hàng loạt, giữ nguyên vị trí cuộn của trang và của bảng, tab, bảng và vùng đang thao tác. Ô chỉnh sửa có thể đóng sau khi cập nhật bảng. Hiện phản hồi ngay tại vùng thao tác và ghi rõ thay đổi còn là bản nháp nếu cần bấm **Kiểm tra và lưu** để ghi vào SQLite.
- Tải lại trang quản trị trong cùng tab sẽ mở lại mục đang dùng. Khi đang ở **Hàm mục tiêu**, cả tải lại trang và nút **Tải lại từ cơ sở dữ liệu** đều giữ mục này mở.

## Cách xếp thời khóa biểu

Khi khởi động lần đầu, SQLite tự tạo các bảng trống. Nếu nhập tay, lưu **Cấu hình học kỳ** cùng dữ liệu đầu vào cần thiết trước khi tạo lịch. Khi thiếu học kỳ đã lưu, trang **Xếp lịch** hiển thị hướng dẫn bổ sung hoặc nhập bảng `HocKy`.

Để chạy workbook mẫu, xem trước và xác nhận nhập ở trang chủ. Trong **Quản trị dữ liệu → Ràng buộc**, để trống mức tối thiểu theo tuần rồi bấm **Kiểm tra và lưu**. Dữ liệu mẫu có giáo viên không thể đạt mức mặc định 19 tiết/tuần.

Ở **Quản trị dữ liệu → Hàm mục tiêu**, chọn tiêu chí rồi bấm **Kiểm tra và lưu**. Khi bỏ chọn cả hai, bộ giải tìm một lịch thỏa các ràng buộc bắt buộc. Chọn **Tối ưu giảm tiết trống cho giáo viên** để giảm tổng số tiết giáo viên còn rảnh giữa hai tiết dạy trong cùng một buổi. Chọn **Cân bằng chuyên môn cho một giáo viên** sẽ tự bật tiêu chí thứ nhất. Bộ giải ưu tiên giảm tiết trống trước, rồi ưu tiên chia đều số tiết giữa các môn có thể phân công cho từng giáo viên. Cân bằng là tiêu chí mềm.

Ở [trang xếp lịch](http://localhost:8000/timetable), bấm **Tạo thời khóa biểu**. Bộ giải tạo một tuần mẫu từ dữ liệu đã lưu và luôn áp dụng các ràng buộc bắt buộc, gồm giờ bận, chuyên môn và định mức tiết dạy đã cấu hình. Trạng thái `optimal` cho biết đã chứng minh tối ưu theo các tiêu chí đã bật. Trạng thái `feasible` cho biết đã tìm được lịch hợp lệ. Thông báo kết quả cho biết còn tiêu chí nào chưa chứng minh tối ưu.

Ứng dụng áp tuần mẫu cho cả học kỳ và bỏ các tiết rơi vào ngày nghỉ cố định. Hiện chưa tự xếp tiết học bù hoặc giải lại lịch riêng cho tuần có ngày nghỉ.

Sau khi tạo lịch, chọn **Tuần**, **Xem theo** và tên lớp hoặc giáo viên. Bảng đặt các ngày ở cột và các tiết theo buổi ở hàng. Khi xem theo lớp, mỗi ô có môn và giáo viên. Khi xem theo giáo viên, mỗi ô có môn và lớp. Ô trống là tiết chưa được xếp cho đối tượng đang xem. Dấu **—** chỉ khung giờ ngoài lịch học hoặc ngày nghỉ.

Bấm **Tải Excel tuần này** để lưu bảng của tuần và lớp hoặc giáo viên đang chọn thành file `.xlsx`. Có thể mở mục **Tất cả tiết học trong tuần** để xem danh sách của toàn trường.

Bấm **Lưu thời khóa biểu** để lưu lời giải hiện tại vào SQLite và cập nhật số tiết dạy trong tuần mẫu trên trang chủ. Hệ thống giữ một lời giải, nên lần lưu tiếp theo sẽ thay thế lời giải trước. Bấm **Tải lại lời giải đã có** để mở lịch đã lưu. Trình duyệt ghi nhớ bảng đang mở khi tải lại trang quản trị trong cùng tab.

Trong trang quản trị, có thể bôi đen và sao chép thông báo lưu hoặc xóa. Thông báo ẩn khi thực hiện thao tác khác như chuyển bảng hoặc bấm nút chức năng.

Ô **Thời gian tối đa (giây)** mặc định là 30. Thông báo kết quả hiển thị thời gian chạy thực tế của bộ giải đến hai chữ số thập phân, kể cả khi hết giờ. Nếu hết giờ trước khi tìm được lịch hợp lệ hoặc chứng minh vô nghiệm, bộ giải trả `UNKNOWN` và giao diện báo chưa đủ thông tin để kết luận dữ liệu mâu thuẫn. Có thể thử tăng giới hạn lên 180 giây để bộ giải có thêm thời gian tìm lịch và tối ưu.

Bấm **Dừng bộ giải** để hủy lượt xếp lịch đang chạy. Lịch đang hiển thị vẫn có thể được xem sau khi dừng.

Bên dưới bảng thời khóa biểu, **Tải tiết dạy trong tuần của giáo viên** hiển thị tổng số tiết và số tiết trống. **Phân công chuyên môn của giáo viên** liệt kê số tiết từng môn theo cùng cách trình bày với trang chủ. Cả hai bảng thống kê theo tuần mẫu của lịch đang xem, kể cả khi lời giải mới chưa lưu. Trang chủ cập nhật hai thống kê này sau khi bấm **Lưu thời khóa biểu**.

## Excel và lưu trữ

Workbook có tiêu đề cột ở hàng 4 và dữ liệu từ hàng 5. Tám bảng được nhập gồm `Lop`, `Mon`, `GiaoVien`, `GV_Mon`, `KhungGio`, `NhuCau`, `HocKy` và `NgayNghi`. File cũ có thể giữ các sheet `GV_Ban`, `Lop_Ban` và `PhanCong`, ứng dụng sẽ ghi rõ các sheet này bị bỏ qua khi xem trước.

- **Dữ liệu đầu vào** mô tả danh mục, nhu cầu và lịch học của trường. GET và PATCH dùng `/api/timetable/input-data`. POST tới `/api/timetable/input-data/imports` để xem trước, rồi POST tới `/api/timetable/input-data/imports/{preview_id}/apply` để áp dụng.
- **Ràng buộc** xác định phương án hợp lệ. API dưới `/api/timetable/constraints/` gồm `teacher-unavailability`, `class-unavailability`, `lesson-options`, `lesson-blocks` và `teaching-load`. Giới hạn tiết dạy dùng PATCH để cập nhật từng nhóm ngày hoặc tuần.
- **Hàm mục tiêu** xác định tiêu chí solver ưu tiên trong các phương án hợp lệ. GET và PUT dùng `/api/timetable/objective`.
- Nút lưu tất cả dùng PATCH `/api/timetable/admin-data` khi bản nháp gồm nhiều nhóm bảng, để lưu cùng một giao dịch. DELETE ở cùng đường dẫn thực hiện thao tác xóa dữ liệu đã xác nhận trên trang quản trị.

Xem trước Excel liệt kê ràng buộc sẽ bị xóa do mất tham chiếu. Khi áp dụng, ứng dụng giữ các ràng buộc còn tham chiếu hợp lệ theo mã và yêu cầu kiểm tra lại file nếu dữ liệu đầu vào hoặc danh sách ràng buộc bị ảnh hưởng đã đổi. Các hàng phân công tham khảo cũ được bỏ khi thay bộ dữ liệu.

SQLite lưu tại `backend/data/timetable.db`. Ứng dụng tự tạo bảng còn thiếu khi khởi động. Mỗi lượt lưu từ trang quản trị hoặc xác nhận nhập Excel ghi dữ liệu đầu vào trong một giao dịch. Cấu hình số tiết tối thiểu được giữ khi thay dữ liệu đầu vào.

## Cấu trúc mã nguồn

| Tệp hoặc thư mục | Vai trò |
| --- | --- |
| `backend/app/main.py` | Khởi tạo ứng dụng, route và SQLite |
| `backend/app/routes/` | API nhập Excel, quản trị, thống kê và xếp lịch |
| `backend/app/input_schema.py`, `input_validation.py` | Cấu trúc và quy tắc kiểm tra dữ liệu |
| `backend/app/models.py`, `db_io.py` | Mô hình SQLAlchemy và đọc ghi SQLite |
| `backend/app/solver.py`, `calendar_expand.py` | Giải tuần mẫu và mở rộng lịch theo học kỳ |
| `backend/app/static/` | Giao diện HTML, CSS và JavaScript |

Xem [tài liệu API](http://localhost:8000/docs) khi phát triển. Xem `CLAUDE.md` để nắm chi tiết luồng dữ liệu và hành vi cần giữ khi sửa mã.

## Build JavaScript trang quản trị

`/admin` tải `backend/app/static/admin.bundle.js` để giảm số request qua tunnel. File này được sinh từ `admin.js` và các module mà nó import. Sau khi sửa các file nguồn, chạy lại lệnh dưới đây từ thư mục gốc và lưu cả bundle cập nhật vào Git. Máy chạy FastAPI dùng bundle có sẵn.

```powershell
npm install --no-save --no-package-lock typescript@6.0.3
node backend/build_admin.cjs
```

Nếu đã có TypeScript trong VS Code, có thể truyền đường dẫn đến `typescript/lib/typescript.js` làm đối số cho script build. `number-wheel.js` được nạp riêng trên trang quản trị.

## Kiểm thử khi phát triển

Sau khi tạo môi trường bằng `backend\run.bat`, chạy từ thư mục gốc:

```powershell
cd backend
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

## Kiểm tra bản build cuối

1. Chạy ứng dụng với SQLite mới trong bản sao của dự án. Mở **Quản trị dữ liệu** để kiểm tra bảng trống vẫn có cấu trúc cột, rồi bấm **Tạo thời khóa biểu** để kiểm tra chẩn đoán khi thiếu học kỳ.
2. Nhập workbook mẫu, bỏ mức tối thiểu theo tuần như hướng dẫn trên, rồi chạy xếp lịch, lưu và tải lại lời giải. Kiểm tra cả hai chế độ xem theo lớp và theo giáo viên, rồi tải Excel của một tuần.
3. Kiểm tra nút **Dừng bộ giải** khi có lượt chạy và khả năng sao chép thông báo lưu hoặc xóa ở trang quản trị. Chạy lại bộ kiểm thử trước khi đóng gói. File `backend/data/timetable.db` được tạo khi chạy ứng dụng.
