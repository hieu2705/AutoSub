# AutoSub Studio

## [⬇ Tải AutoSub cho máy mới · Windows 10/11 x64](https://github.com/hieu2705/AutoSub/releases/download/v1.1.0/AutoSub-Cai-Moi-Windows-x64.zip)

**AutoSub-Cai-Moi-Windows-x64.zip** (v1.1.0, khoảng 14 MB) đã kèm Python 3.12. Lần đầu cần Internet và khoảng 15 GB trống để cài thư viện, FFmpeg, Whisper và M2M100.

1. Giải nén toàn bộ thư mục **AutoSub** vào đường dẫn ngắn, ví dụ `D:\AutoSub`.
2. Mở **Cai_dat.bat** và đợi thông báo `Da cai xong`. Nếu mạng bị ngắt, chạy lại tệp này.
3. Mở **AutoSub.bat** để dùng. Những lần sau chỉ cần mở tệp này.

Nếu Windows báo thiếu thư viện như `MSVCP140.dll` hoặc `VCRUNTIME140.dll`, cài [Visual C++ x64 của Microsoft](https://aka.ms/vs/17/release/vc_redist.x64.exe) rồi chạy lại **Cai_dat.bat**.

**Đã có AutoSub?** Bấm **Kiểm tra cập nhật** trong ứng dụng. Tệp `AutoSub-update.zip` chỉ dùng để [cập nhật bản có sẵn](#đã-có-autosub-portable).

## Tạo phụ đề

Tạo và dịch phụ đề trên Windows 10/11 64-bit. Kéo video, âm thanh hoặc cả thư mục vào một tab, chọn ngôn ngữ rồi bấm **Chạy tab này**. AutoSub dùng Whisper turbo để nhận dạng và xuất SRT, VTT hoặc TXT.

Để nhận dạng tự động, chọn **Auto detect** ở ngôn ngữ nguồn. Khi dịch bằng Google, ứng dụng gửi nội dung cần dịch tới Google. Để xử lý tại máy, chọn **Dịch cục bộ** hoặc **Không dịch**. Kiểm tra lại kết quả, đặc biệt với tên riêng và câu ngắn.

## Làm nhiều video cùng lúc

1. Bấm **Mỗi file một tab…** (`Ctrl+O`) để mở nhiều video riêng biệt. Dùng **+ Tab mới** (`Ctrl+T`) nếu muốn gom nhiều file vào một tab để xử lý lần lượt.
2. Chọn ngôn ngữ, định dạng và thư mục lưu cho từng tab. Tab mới kế thừa cài đặt của tab đang xem.
3. Đặt **Chạy cùng lúc** từ 1 đến 3 tab rồi bấm **Chạy tất cả**. Mặc định 2 tab chạy song song, các tab còn lại chờ đến lượt. Chọn 1 tab nếu máy thiếu RAM hoặc bộ nhớ GPU.

Mỗi tab có tiến độ và nhật ký riêng. Dùng **Dừng tab**, **Huỷ chờ** hoặc `Ctrl+W` để đóng tab hiện tại. Các tab khác vẫn tiếp tục. AutoSub cảnh báo nếu hai tác vụ dùng chung file nguồn hoặc trùng tên đầu ra trong cùng thư mục.

**Chạy tất cả** bỏ qua các tab đã xong nếu danh sách file và cài đặt chưa đổi. Bấm **Chạy tab này** để xử lý lại.

## Cài từ mã nguồn (tùy chọn)

Nếu đã tải gói cài ở đầu trang, bỏ qua phần này. [Tải mã nguồn](https://github.com/hieu2705/AutoSub/archive/refs/heads/main.zip) · [Bản phát hành mới nhất](https://github.com/hieu2705/AutoSub/releases/latest)

1. Cài [Python 3.12 x64 cho Windows](https://www.python.org/downloads/windows/) kèm Python Launcher (`py`). Chuẩn bị khoảng 15 GB trống và kết nối Internet.
2. Giải nén mã nguồn vào đường dẫn ngắn, ví dụ `D:\AutoSub`. Chạy **Cai_dat.bat** và chờ thông báo cài xong. Lần đầu sẽ tải thư viện, FFmpeg, Whisper và M2M100. Máy có NVIDIA được nhận diện qua `nvidia-smi` sẽ tải PyTorch CUDA.
3. Mở **AutoSub.bat**. Trong **Tuỳ chọn nâng cao**, chọn định dạng, nơi lưu và thiết bị. Nếu GPU không tương thích, chọn **cpu**.

## Đã có AutoSub portable

Với bản cũ chưa có nút cập nhật, đóng AutoSub, sao lưu thư mục `app`, rồi giải nén **[AutoSub-update.zip](https://github.com/hieu2705/AutoSub/releases/latest/download/AutoSub-update.zip)** vào thư mục chứa `AutoSub.bat`. Đồng ý thay các tệp cùng tên trong `app`. Giữ nguyên `runtime`, `ffmpeg`, `models` và `data`.

Từ v1.0.0, AutoSub kiểm tra GitHub khi mở và mỗi 6 giờ. Khi không còn tab đang chạy hoặc chờ, bấm **Kiểm tra cập nhật** ở góc trên bên phải. Nếu thấy **Cập nhật v…**, bấm nút và xác nhận để tải, kiểm tra SHA-256, cài và mở lại. Danh sách tệp trong các tab sẽ đóng khi mở lại. AutoSub lưu cài đặt của tab đang xem và giữ nguyên model cùng phụ đề đã xuất.

Nếu mất mạng, vẫn dùng được nhận dạng và dịch cục bộ. Nếu cần khôi phục mã cũ, đóng AutoSub và chép các tệp trong bản sao lưu tương ứng ở `data/updates/backup-…` về `app`. Khi gặp lỗi khởi động, chạy **Chan_doan.bat** và xem `data/portable_error.log`.

## Phát hành bản cập nhật

1. Sửa mã rồi tăng phiên bản trong `app/version.txt` theo dạng `1.0.1`. Nếu thêm module chạy mới, thêm tên tệp vào `REQUIRED` trong `app/updater.py`.
2. Kiểm thử bằng Python trong `runtime`, chạy `python -m unittest discover -s app`. Từ thư mục gốc, chạy `py -3.12 make_update.py` để tạo `AutoSub-update.zip`.
3. Đưa mã lên GitHub. [Tạo Release](https://github.com/hieu2705/AutoSub/releases/new) với thẻ trùng phiên bản, ví dụ `v1.0.1`, đính kèm đúng tệp `AutoSub-update.zip` và đặt làm bản ổn định mới nhất.
4. Đặt liên kết cài cho máy mới ở đầu ghi chú phát hành. Khi phát hành bộ cài mới, đính kèm `AutoSub-Cai-Moi-Windows-x64.zip` và cập nhật liên kết ở đầu README.

Chỉ đẩy mã lên nhánh chính sẽ chưa kích hoạt cập nhật. Gói cập nhật chỉ chứa mã Python của ứng dụng và số phiên bản. Khi thay thư viện hoặc model, hãy cung cấp hướng dẫn cài lại riêng cho bản đó.

Xem [các thành phần bên thứ ba](THIRD_PARTY.txt). Kho mã nguồn không chứa model, thư viện nhị phân, tệp người dùng hay khóa truy cập.
