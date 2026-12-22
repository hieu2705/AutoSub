# AutoSub Studio

Tạo và dịch phụ đề trên Windows 10/11 64-bit. Kéo video, âm thanh hoặc cả thư mục vào cửa sổ, chọn ngôn ngữ rồi bấm **Bắt đầu xử lý**. AutoSub dùng Whisper turbo để nhận dạng và xuất SRT, VTT hoặc TXT.

**[Tải mã nguồn](https://github.com/hieu2705/AutoSub/archive/refs/heads/main.zip)** · **[Bản phát hành](https://github.com/hieu2705/AutoSub/releases/latest)**

## Cài lần đầu

1. Cài [Python 3.12 x64 cho Windows](https://www.python.org/downloads/windows/) kèm Python Launcher (`py`). Chuẩn bị khoảng 15 GB trống và kết nối Internet.
2. Giải nén mã nguồn vào đường dẫn ngắn, ví dụ `D:\AutoSub`. Chạy **Cai_dat.bat** và chờ thông báo cài xong. Lần đầu sẽ tải thư viện, FFmpeg, Whisper và M2M100. Máy có NVIDIA được nhận diện qua `nvidia-smi` sẽ tải PyTorch CUDA.
3. Mở **AutoSub.bat**. Trong **Tuỳ chọn nâng cao**, chọn định dạng, nơi lưu và thiết bị. Nếu GPU không tương thích, chọn **cpu**.

Để nhận dạng tự động, chọn **Auto detect** ở ngôn ngữ nguồn. Khi dịch bằng Google, ứng dụng gửi nội dung cần dịch tới Google. Để xử lý tại máy, chọn **Dịch cục bộ** hoặc **Không dịch**. Kiểm tra lại kết quả, đặc biệt với tên riêng và câu ngắn.

## Đã có AutoSub portable

Với bản cũ chưa có nút cập nhật, đóng AutoSub, sao lưu thư mục `app`, rồi giải nén **[AutoSub-update.zip](https://github.com/hieu2705/AutoSub/releases/latest/download/AutoSub-update.zip)** vào thư mục chứa `AutoSub.bat`. Đồng ý thay các tệp cùng tên trong `app`. Giữ nguyên `runtime`, `ffmpeg`, `models` và `data`.

Từ v1.0.0, AutoSub kiểm tra GitHub khi mở và mỗi 6 giờ. Có thể bấm **Kiểm tra cập nhật** ở góc trên bên phải bất cứ lúc nào ứng dụng đang rảnh. Nếu thấy **Cập nhật v…**, bấm nút và xác nhận để tải, kiểm tra SHA-256, cài và mở lại. Danh sách tệp sẽ được xóa khi mở lại. Cài đặt, model và phụ đề đã xuất được giữ nguyên.

Nếu mất mạng, vẫn dùng được nhận dạng và dịch cục bộ. Nếu cần khôi phục mã cũ, đóng AutoSub và chép các tệp trong bản sao lưu tương ứng ở `data/updates/backup-…` về `app`. Khi gặp lỗi khởi động, chạy **Chan_doan.bat** và xem `data/portable_error.log`.

## Phát hành bản cập nhật

1. Sửa mã rồi tăng phiên bản trong `app/version.txt` theo dạng `1.0.1`. Nếu thêm module chạy mới, thêm tên tệp vào `REQUIRED` trong `app/updater.py`.
2. Kiểm thử bằng Python trong `runtime`, chạy `python -m unittest discover -s app`. Từ thư mục gốc, chạy `py -3.12 make_update.py` để tạo `AutoSub-update.zip`.
3. Đưa mã lên GitHub. [Tạo Release](https://github.com/hieu2705/AutoSub/releases/new) với thẻ trùng phiên bản, ví dụ `v1.0.1`, đính kèm đúng tệp `AutoSub-update.zip` và đặt làm bản ổn định mới nhất.

Chỉ đẩy mã lên nhánh chính sẽ chưa kích hoạt cập nhật. Gói cập nhật chỉ chứa mã Python của ứng dụng và số phiên bản. Khi thay thư viện hoặc model, hãy cung cấp hướng dẫn cài lại riêng cho bản đó.

Xem [các thành phần bên thứ ba](THIRD_PARTY.txt). Kho mã nguồn không chứa model, thư viện nhị phân, tệp người dùng hay khóa truy cập.
