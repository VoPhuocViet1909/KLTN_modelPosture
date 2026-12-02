# Kết quả model v5 – NC-08

Nguồn: lượt chạy Kaggle của `training/notebook_v5_8nguoi_kaggle.ipynb`. Các tệp được chép nguyên từ Output, không sửa tay.
Đánh giá LOSO 8 fold trên người thật; nhãn là teacher RULA nhóm B, không phải nhãn người chấm.

| Tệp | Nội dung |
| --- | --- |
| `nc08_calibration_v5.csv` | Theo người × điều kiện (`offline` / `app_CALIBRATION` / `app_GOOD_01`) × mô hình (Transformer, Random Forest): số cửa sổ `n`, `sens_bad`, `spec_good`, `macro_f1` (6 lớp) và các chỉ số khác. `doi_quyet_dinh` = tỷ lệ (0–1) cửa sổ Transformer đổi quyết định GOOD/BAD so với `offline`. |
| `nc08_side_v5.csv` | Theo điều kiện × bố trí camera (`setup`): nguồn đường chuẩn (`source`), bên (`side`), hướng mặt (`facing`) kèm giá trị theo cách dựng lúc train (`*_offline`), độ lệch đường chuẩn so với `offline` (`d_neck`, `d_trunk`, `d_head_pitch`, đơn vị độ). |
| `bao_cao_v5.md` | Báo cáo chính: dữ liệu huấn luyện và kết quả LOSO. |
| `bao_cao_bo_sung_v5.md` | Thí nghiệm bổ sung NC-05, NC-06, NC-08. |

- `offline` = cách dựng cửa sổ lúc train; `app_CALIBRATION` = bên, hướng mặt, đường chuẩn chỉ lấy từ CALIBRATION 3–18 s như app;
  `app_GOOD_01` = giả định thiếu CALIBRATION, dùng GOOD_01 3–13 s. Đoạn GOOD_01 này bị loại khỏi phép so ở cả ba điều kiện.
- `bao_cao_bo_sung_v5.md` có nhắc `loso_predictions_v5.csv` và `train_log_v5.csv`; hai tệp đó không nằm trong thư mục này.
