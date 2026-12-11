# KLTN_modelPosture

Bước15: [chẩn đoán hàng đợi và đồng bộ trên web](docs/device-diagnostics.md) bổ sung counters gửi dữ liệu, mốc ACK và thời gian tải/nạp cấu hình thực đo. Chỉ gửi metadata an toàn cho chủ thiết bị sau khi backend xác nhận hỗ trợ; không đổi model hoặc schema telemetry. Đã kiểm local/mock, chưa nghiệm thu webcam/exe/full stack thực.

Bước 12/A5, nhánh `feat/workspace-profiles`: nút **Vị trí làm việc** tải hồ sơ trên web và đăng ký/gán đúng mã máy. **Áp dụng và hiệu chỉnh lại** chỉ dừng/mở phiên sau khi server xác nhận; dữ liệu chờ gửi vẫn giữ. Lựa chọn camera và bản ghi calibration nằm trong SQLite riêng theo API server/tài khoản/mã máy/vị trí. Góc baseline đã lưu không tự khôi phục; mỗi phiên đo lại. Web đổi hồ sơ thì app báo cần xác nhận; không âm thầm đổi baseline. GUI mới dùng hiệu chỉnh camera cục bộ ưu tiên hơn thiết lập cá nhân chung. Backend cần migration V5; chưa kiểm DB/webcam thật hoặc exe mới.

Bước 12/A2, nhánh `feat/notification-policy`: web Cấu hình có chính sách giờ yên lặng/tập trung/giãn cách và kênh PC. Desktop lấy bản có phiên bản mỗi 30 giây hoặc khi reconnect, hiển thị chính sách đã nạp và lúc hết tập trung. Chỉ chặn toast/bíp/popup; banner và telemetry vẫn hoạt động, không phát bù thông báo cũ. IoT dùng cấu hình riêng. Giải thích cảnh báo bổ sung dữ liệu đo hợp lệ, không suy nguyên nhân cụ thể từ nhãn nhị phân. Đã kiểm local/mock; chưa kiểm stack/webcam hoặc build exe mới.

A6, nhánh `feat/config-offline-history` (13/11/2026): app hiển thị phiên bản cấu hình đã nạp, lấy lại lúc kết nối lại và kiểm mỗi 30 giây. **Dữ liệu trên máy** mở lịch sử sự kiện/số liệu theo tài khoản và máy chủ, lọc/phân trang/xuất tóm tắt JSON. Dữ liệu cũ chưa rõ máy chủ cần xác nhận trước khi gửi; ID/payload được giữ nguyên. Xem [hướng dẫn cấu hình và dữ liệu trên máy](api_handover/config-offline-history.md). Đã kiểm local/mock, chưa nghiệm thu backend/webcam thật hoặc build exe mới.

Truyền hình lên dashboard, nhánh `feat/live-camera-setup` (13/11/2026): mở **Cài đặt → Chia sẻ hình** để bật chia sẻ hoặc lưu địa chỉ RTSP cho máy chủ hiện tại, sao chép mã thiết bị hiển thị rồi dùng trên web. Cùng máy giữ `rtsp://127.0.0.1:8554`; khác máy cần MediaMTX/mạng được cấu hình trước. Xem [hướng dẫn camera](api_handover/live-camera.md). Mặc định không chia sẻ; không có video outbox hoặc ghi hình. Chưa đóng gói lại exe.

Nhánh `feat/device-observation` (A1, 13/11/2026) phân biệt hiệu chỉnh/chưa đủ mẫu/mất camera, gửi quan sát còn mới qua Socket.IO sẵn có và hiển thị UNKNOWN nếu quá 3 giây không nhận trạng thái engine. Kết nối lại vẫn hiệu chỉnh và giữ outbox như trước. Không đổi model hoặc telemetry v1.5; backend/web phải cùng hỗ trợ luồng mới. Có kiểm video giả, Qt offscreen và mock; chưa kiểm webcam, driver treo hoặc exe mới.

Nhánh `feat/software-expansion-m1`: thêm **Nghỉ và phản hồi**, hộp thư REST lưu riêng theo owner/server và timing tùy chọn (mặc định tắt). Đã kiểm local/mock/offscreen; chưa kiểm backend/webcam thật. Kế hoạch kiểm lại ở repo backend `docs/software-expansion-v1/RETEST-M1.md`.

Để kiểm mã mới, chạy source `posture_model/app.py` bằng môi trường Python đã cài requirements. File exe có sẵn và `MoUngDung.vbs` ưu tiên exe có thể vẫn là bản cũ; chưa đóng gói lại trong đợt này.

Bước 11/A6, nhánh `feat/local-command-history`: trong **Nghỉ và phản hồi → Xem lịch sử trên máy**, lọc thao tác chờ/đã gửi/bị từ chối/đã bỏ sau đối soát, xem chi tiết, thử gửi lệnh chờ và xuất toàn bộ lịch sử theo bộ lọc ra JSON. Dữ liệu giới hạn đúng tài khoản và máy chủ; file xuất chỉ gồm nghỉ/phản hồi lưu trên máy, không phải bản sao toàn bộ telemetry. Có kiểm SQLite/Qt offscreen; chưa nghiệm thu backend, webcam hoặc bản exe.

Nhánh `feat/shoulder-elevation`: nhánh vai thêm đặc trưng `shoulder_raise` (khoảng cách dọc tai→vai / độ rộng vai, theo Estrada 2023) để bắt **nhún vai**, kể cả khi nhún cả hai vai (lệch vai không thấy), cùng cửa sổ 10 s đo cử động (`shoulder_motion_std`, mặc định `null` = tắt; khi bật, hết cử động phải BAD đủ `alert_sec` mới báo). `shoulder_raise_on/off` mặc định `null` = tắt cho tới khi chọn ngưỡng từ dữ liệu nhóm bằng `python posture_model/shoulder_threshold_stats.py --videos <thư mục clip>` (có `--demo`; cần `pip install -r posture_model/requirements-dev.txt`). Vẫn là cảnh báo `SHOULDER_TILT`, không đổi API/schema. Có kiểm bằng pose giả (`tests/test_shoulder_raise.py`); chưa kiểm webcam thật và chưa có ngưỡng thật.

## Desktop App

Mở bằng nhấp đúp `MoUngDung.vbs`, hoặc `posture_model/dist/PostureMonitor/PostureMonitor.exe`
khi đã build. Lần đầu chọn và kiểm tra hình từ camera hông, sau đó thêm hoặc bỏ qua camera trước.
Ngồi thẳng theo hướng dẫn hiệu chỉnh để bắt đầu theo dõi tại máy. Những lần sau app dùng camera đã lưu.
Chọn **Thiết lập lại camera** khi đổi máy hoặc chỗ ngồi. Máy chủ, chia sẻ hình, IoT và nghiên cứu nằm trong **Cài đặt**.
Để kết thúc phiên trên máy này, chọn **Đăng xuất** cạnh thông tin tài khoản trong cửa sổ theo dõi rồi xác nhận.
Dữ liệu chưa gửi được giữ trên máy và có thể gửi tiếp khi đăng nhập lại cùng tài khoản và máy chủ.
Xem [cách dùng/build](api_handover/desktop-app.md) và [kế hoạch tiếp theo](api_handover/desktop-next-steps.md).

Đặt biến môi trường `POSTURE_DASHBOARD_URL` bằng địa chỉ HTTPS của Dashboard để màn đăng nhập có nút **Tạo tài khoản** và **Quên mật khẩu**. Hai nút mở Dashboard trên trình duyệt mặc định. Xác minh email hoặc đặt lại mật khẩu xong, quay lại Desktop App để đăng nhập.

## Camera trực tiếp

Ứng dụng hỗ trợ bật truyền hình bằng `--stream-camera side|front|both`; xem [hợp đồng video v1, cách chạy và phần chưa kiểm](api_handover/live-camera.md). Mặc định tắt, chỉ chủ tài khoản xem được, không ghi hình.

## Công cụ quay dữ liệu 2 camera

`posture_model/record_session.py` quay 35 clip theo `TaiLieu/KichBan_Quay_DataTrain_10Nguoi_v2.xlsx` (thay OBS + ffmpeg): đồng hồ, hiệu lệnh, bíp, kiểm tư thế trực tiếp bằng đúng các hàm của engine, ghi thẳng `P01_S01_<CLIP>_SIDE.mp4` / `_FRONT.mp4` + `_frames.csv` + `sessions.csv`. Danh sách clip nằm ở `posture_model/recording/script_v2.json` (sinh từ Excel bằng `recording/make_script.py`, cần `requirements-dev.txt`). Ví dụ: `python posture_model/record_session.py --person P01 --session S01 --side 1 --front 0`. Hướng dẫn đầy đủ: `TaiLieu/HuongDan_QuayDuLieu.md`. Kiểm bằng video/pose giả: `tests/test_recording.py`, `tests/test_recording_ui.py`; chưa kiểm webcam / iPhone Iriun thật.
