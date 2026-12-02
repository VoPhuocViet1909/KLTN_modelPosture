# Thí nghiệm bổ sung v5 (NC-05, NC-06, NC-08)

LOSO 8 fold trên người thật (P01, P02, P03, P04, P05, P06, P07, P08); nhãn là teacher RULA nhóm B, không phải nhãn người chấm.

## NC-05a — Tắt augmentation (Transformer, trung bình LOSO)

| Người tổng hợp | Augmentation | Accuracy | Kappa | Độ nhạy BAD | Độ đặc hiệu GOOD | F1 BAD | Acc 6 lớp | Macro-F1 6 lớp |
|---|---|---|---|---|---|---|---|---|
| có | có | 99.5% | 0.990 | 99.4% | 99.7% | 99.5% | 97.0% | 93.2% |
| không | có | 99.2% | 0.984 | 99.1% | 99.3% | 99.2% | 96.7% | 92.9% |
| có | không | 98.5% | 0.970 | 97.5% | 99.7% | 98.5% | 97.5% | 93.9% |
| không | không | 98.7% | 0.974 | 98.1% | 99.6% | 98.7% | 97.4% | 94.0% |

## NC-05b — Bố trí camera mô phỏng (trung bình 8 người)

Co ngang ax ≈ cos(góc lệch khỏi 90°), co dọc ay ≈ cam cao/thấp, roll = xoay ảnh. Hiệu chỉnh lại sau khi đổi camera. "Phủ" = tỉ lệ cửa sổ gốc còn qua bộ lọc sau biến đổi. Mô phỏng 2D, chưa thay được thử camera thật.

| Camera | Mô hình | Tổng hợp | Augmentation | Accuracy | Kappa | Độ nhạy BAD | Độ đặc hiệu GOOD | Macro-F1 6 lớp | Phủ |
|---|---|---|---|---|---|---|---|---|---|
| goc_chuan | Transformer | có | có | 99.5% | 0.990 | 99.4% | 99.6% | 93.5% | 99.0% |
| goc_chuan | Random Forest | có | - | 99.8% | 0.995 | 99.9% | 99.6% | 96.4% | 99.0% |
| goc_chuan | Transformer | có | không | 98.5% | 0.970 | 97.5% | 99.7% | 93.9% | 99.0% |
| goc_chuan | Transformer | không | có | 99.2% | 0.983 | 99.1% | 99.3% | 93.1% | 99.0% |
| goc_chuan | Random Forest | không | - | 99.8% | 0.996 | 99.9% | 99.7% | 96.4% | 99.0% |
| goc_chuan | Transformer | không | không | 98.7% | 0.975 | 98.1% | 99.6% | 93.9% | 99.0% |
| lech_20do | Transformer | có | có | 99.5% | 0.991 | 99.3% | 99.8% | 93.0% | 97.1% |
| lech_20do | Random Forest | có | - | 99.8% | 0.997 | 99.9% | 99.7% | 93.7% | 97.1% |
| lech_20do | Transformer | có | không | 98.6% | 0.973 | 97.6% | 99.8% | 93.4% | 97.1% |
| lech_20do | Transformer | không | có | 99.2% | 0.984 | 99.0% | 99.4% | 92.4% | 97.1% |
| lech_20do | Random Forest | không | - | 99.8% | 0.996 | 99.9% | 99.7% | 94.0% | 97.1% |
| lech_20do | Transformer | không | không | 98.9% | 0.978 | 98.2% | 99.7% | 93.0% | 97.1% |
| lech_30do | Transformer | có | có | 99.7% | 0.994 | 99.5% | 99.9% | 90.7% | 94.8% |
| lech_30do | Random Forest | có | - | 99.9% | 0.997 | 99.9% | 99.8% | 88.6% | 94.8% |
| lech_30do | Transformer | có | không | 98.5% | 0.970 | 97.3% | 99.9% | 87.6% | 94.8% |
| lech_30do | Transformer | không | có | 99.4% | 0.987 | 99.1% | 99.7% | 91.2% | 94.8% |
| lech_30do | Random Forest | không | - | 99.9% | 0.997 | 100.0% | 99.8% | 88.9% | 94.8% |
| lech_30do | Transformer | không | không | 98.8% | 0.976 | 97.9% | 99.8% | 89.3% | 94.8% |
| lech_40do | Transformer | có | có | 99.6% | 0.993 | 99.3% | 99.9% | 86.6% | 90.3% |
| lech_40do | Random Forest | có | - | 99.8% | 0.996 | 99.8% | 99.8% | 82.4% | 90.3% |
| lech_40do | Transformer | có | không | 98.5% | 0.970 | 97.1% | 99.9% | 81.3% | 90.3% |
| lech_40do | Transformer | không | có | 99.4% | 0.987 | 98.9% | 99.9% | 89.7% | 90.3% |
| lech_40do | Random Forest | không | - | 99.8% | 0.997 | 99.8% | 99.9% | 82.6% | 90.3% |
| lech_40do | Transformer | không | không | 98.9% | 0.978 | 98.1% | 99.8% | 84.1% | 90.3% |
| cam_cao_thap | Transformer | có | có | 99.6% | 0.992 | 99.7% | 99.6% | 91.3% | 98.8% |
| cam_cao_thap | Random Forest | có | - | 99.4% | 0.987 | 99.9% | 98.9% | 94.4% | 98.8% |
| cam_cao_thap | Transformer | có | không | 99.1% | 0.982 | 98.6% | 99.7% | 93.4% | 98.8% |
| cam_cao_thap | Transformer | không | có | 99.2% | 0.984 | 99.4% | 99.1% | 91.6% | 98.8% |
| cam_cao_thap | Random Forest | không | - | 99.4% | 0.988 | 99.9% | 98.9% | 94.5% | 98.8% |
| cam_cao_thap | Transformer | không | không | 99.0% | 0.981 | 98.7% | 99.5% | 93.5% | 98.8% |
| nghieng_7do | Transformer | có | có | 99.5% | 0.990 | 99.4% | 99.6% | 93.5% | 99.0% |
| nghieng_7do | Random Forest | có | - | 99.7% | 0.995 | 99.9% | 99.6% | 96.5% | 99.0% |
| nghieng_7do | Transformer | có | không | 98.5% | 0.970 | 97.5% | 99.7% | 93.9% | 99.0% |
| nghieng_7do | Transformer | không | có | 99.2% | 0.984 | 99.1% | 99.3% | 93.2% | 99.0% |
| nghieng_7do | Random Forest | không | - | 99.8% | 0.995 | 99.9% | 99.6% | 96.5% | 99.0% |
| nghieng_7do | Transformer | không | không | 98.7% | 0.975 | 98.1% | 99.6% | 94.1% | 99.0% |
| ket_hop | Transformer | có | có | 99.5% | 0.990 | 99.1% | 99.9% | 92.4% | 96.3% |
| ket_hop | Random Forest | có | - | 99.8% | 0.997 | 100.0% | 99.7% | 92.2% | 96.3% |
| ket_hop | Transformer | có | không | 98.6% | 0.973 | 97.5% | 99.9% | 92.4% | 96.3% |
| ket_hop | Transformer | không | có | 99.2% | 0.984 | 98.8% | 99.6% | 92.0% | 96.3% |
| ket_hop | Random Forest | không | - | 99.8% | 0.996 | 99.9% | 99.6% | 92.2% | 96.3% |
| ket_hop | Transformer | không | không | 98.9% | 0.977 | 98.1% | 99.8% | 92.3% | 96.3% |

## NC-08 — Hiệu chỉnh chỉ dùng thông tin có trước suy luận (trung bình 8 người)

`offline` = cách dựng lúc train; `app_CALIBRATION` = bên, hướng mặt, baseline chỉ từ CALIBRATION 3–18 s như app; `app_GOOD_01` = giả định thiếu CALIBRATION, dùng GOOD_01 3–13 s. "Đổi quyết định" = % cửa sổ đổi GOOD/BAD so với offline.

| Điều kiện | Mô hình | n TB/người | Accuracy | Kappa | Độ nhạy BAD | Độ đặc hiệu GOOD | Macro-F1 6 lớp | Đổi quyết định |
|---|---|---|---|---|---|---|---|---|
| offline | Transformer | 1348 | 99.5% | 0.990 | 99.4% | 99.7% | 93.2% | - |
| offline | Random Forest | 1348 | 99.6% | 0.991 | 99.9% | 99.2% | 96.2% | - |
| app_CALIBRATION | Transformer | 1348 | 99.5% | 0.990 | 99.4% | 99.7% | 93.2% | 0.0% |
| app_CALIBRATION | Random Forest | 1348 | 99.6% | 0.991 | 99.9% | 99.2% | 96.2% | - |
| app_GOOD_01 | Transformer | 1278 | 99.9% | 0.998 | 99.9% | 99.9% | 92.5% | 0.5% |
| app_GOOD_01 | Random Forest | 1278 | 99.6% | 0.993 | 99.9% | 99.4% | 95.1% | - |

## NC-06 — Tệp kèm theo

- `loso_predictions_v5.csv`: dự đoán LOSO theo từng cửa sổ (mọi lượt).
- `train_log_v5.csv`: loss từng epoch của mọi lần train LOSO.
