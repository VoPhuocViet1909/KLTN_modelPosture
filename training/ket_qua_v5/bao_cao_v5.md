### Dữ liệu huấn luyện

| Người | Loại | Nguồn landmark | Số cửa sổ | % BAD |
|---|---|---|---|---|
| P01 | thật | — | 1339 | 46.7% |
| P02 | thật | — | 1270 | 50.9% |
| P03 | thật | — | 1341 | 55.7% |
| P04 | thật | — | 1442 | 53.3% |
| P05 | thật | — | 1392 | 49.4% |
| P06 | thật | — | 1449 | 53.8% |
| P07 | thật | — | 1343 | 54.4% |
| P08 | thật | — | 1368 | 57.6% |
| P09_SYN | tổng hợp | P01, P02, P03, P05, P06, P07, P08 | 1354 | 52.6% |
| P10_SYN | tổng hợp | P01, P02, P03, P04, P05, P06, P07, P08 | 1309 | 52.0% |
| **Tổng** | | | **13607** | 52.7% |

### Kết quả LOSO (test trên từng người thật, trung bình 8 fold)

| Mô hình | Dữ liệu train | Accuracy | Kappa | Độ nhạy BAD | Độ đặc hiệu GOOD | F1 BAD | Acc 6 lớp | Macro-F1 6 lớp |
|---|---|---|---|---|---|---|---|---|
| Transformer | 8 thật + 2 tổng hợp | 99.5% | 0.990 | 99.4% | 99.7% | 99.5% | 97.0% | 93.2% |
| Random Forest | 8 thật + 2 tổng hợp | 99.6% | 0.991 | 99.9% | 99.2% | 99.6% | 99.0% | 96.2% |
| Transformer | chỉ 8 thật | 99.2% | 0.984 | 99.1% | 99.3% | 99.2% | 96.7% | 92.9% |
| Random Forest | chỉ 8 thật | 99.5% | 0.991 | 99.9% | 99.1% | 99.6% | 98.9% | 96.2% |

### Theo từng người (Transformer, 8 thật + 2 tổng hợp)

| Người test | n | Accuracy | Kappa | Độ nhạy BAD | Độ đặc hiệu GOOD | Macro-F1 6 lớp |
|---|---|---|---|---|---|---|
| P01 | 1339 | 98.6% | 0.972 | 99.7% | 97.6% | 75.1% |
| P02 | 1270 | 99.8% | 0.997 | 99.7% | 100.0% | 100.0% |
| P03 | 1341 | 99.8% | 0.995 | 99.6% | 100.0% | 91.0% |
| P04 | 1442 | 100.0% | 1.000 | 100.0% | 100.0% | 92.4% |
| P05 | 1392 | 99.9% | 0.999 | 100.0% | 99.9% | 95.7% |
| P06 | 1449 | 100.0% | 1.000 | 100.0% | 100.0% | 99.8% |
| P07 | 1343 | 97.9% | 0.958 | 96.2% | 100.0% | 96.5% |
| P08 | 1368 | 100.0% | 1.000 | 100.0% | 100.0% | 95.0% |

### Đoạn mô tả (gợi ý)

Bộ dữ liệu gồm 8 người tham gia quay (P01, P02, P03, P04, P05, P06, P07, P08), mỗi người một buổi theo cùng kịch bản quay, camera đặt bên hông 90°. Để tăng độ đa dạng về tỉ lệ cơ thể và góc đặt camera, nhóm sinh thêm 2 người tổng hợp (P09_SYN, P10_SYN) bằng tăng cường dữ liệu trên chuỗi landmark MediaPipe của người thật: co giãn không đồng đều theo hai trục, xoay ảnh, thay đổi tốc độ và thêm nhiễu (P09_SYN: co ngang 0.90, co dọc 1.01, xoay -0.3°, tốc độ ×0.97; P10_SYN: co ngang 0.95, co dọc 1.02, xoay -3.4°, tốc độ ×1.03). Nhãn của dữ liệu tổng hợp được teacher RULA nhóm B tính lại trên góc sau biến đổi. Tổng cộng 13607 cửa sổ 2 giây (10944 từ người thật, 2663 tổng hợp). Mô hình được đánh giá bằng leave-one-subject-out chỉ trên người thật; khi kiểm tra một người, các mẫu tổng hợp sinh từ người đó bị loại khỏi tập huấn luyện để tránh rò rỉ dữ liệu. So với chỉ dùng người thật, dữ liệu tổng hợp làm accuracy trung bình thay đổi +0.3 điểm phần trăm.