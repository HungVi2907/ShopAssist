# Domain sản phẩm ShopAssist và câu thử Telegram

Catalog đã xử lý của ShopAssist có **8.405 sản phẩm thuộc 16 nhóm**. Tên nhóm trong bảng giữ nguyên giá trị cột `category`. Giá trong các câu thử là INR. [Dataset catalog](../data/processed/products.parquet)

## Câu thử theo nhóm sản phẩm

Trên Telegram, bạn có thể gửi liên tiếp các câu thử trong cùng một chat. Dùng `/reset` khi muốn bắt đầu một phiên riêng. Cột **Gợi ý qua API** ghi số sản phẩm trả về khi thử cả 16 nhóm trong cùng một phiên với backend Ollama ngày **02/12/2026**, với giới hạn 3 gợi ý mỗi lượt. Kết quả đúng nhóm và nằm dưới trần giá của từng câu.

Để tái hiện ca đổi nhóm, lần lượt gửi `running shoes under 2000 INR`, `lens hood under 1500 INR`, `keyboard under 2500 INR` và `analog watch under 2000 INR` trong cùng chat.

| Nhóm trong catalog | Ví dụ mặt hàng | Số sản phẩm | Câu gửi Telegram | Gợi ý qua API |
| --- | --- | ---: | --- | ---: |
| `Automotive` | Thảm ô tô, bạt phủ xe, tấm chắn nắng | 1.010 | `car mat under 2000 INR` | 3 |
| `Baby Care` | Tã tái sử dụng, yếm, đồ sơ sinh | 360 | `reusable diaper under 800 INR` | 3 |
| `Bags, Wallets & Belts` | Ba lô, ví, túi đeo vai | 263 | `backpack under 2000 INR` | 3 |
| `Cameras & Accessories` | Loa che nắng ống kính, đèn flash, sạc pin máy ảnh | 72 | `lens hood under 1500 INR` | 3 |
| `Computers` | Bàn phím, bộ chia USB, bộ định tuyến | 573 | `keyboard under 2500 INR` | 3 |
| `Footwear` | Giày chạy bộ, bốt, dép | 1.179 | `running shoes under 2000 INR` | 3 |
| `Furniture` | Đệm nằm cho thú cưng, bàn, ghế | 180 | `pet bed under 3000 INR` | 3 |
| `Home Decor & Festive Needs` | Đồ trang trí, đồng hồ treo tường, tranh | 866 | `showpiece under 800 INR` | 3 |
| `Home Furnishing` | Rèm cửa, ga giường, khăn | 689 | `window curtain under 1500 INR` | 3 |
| `Home Improvement` | Bộ vòi sen, công tắc điện | 79 | `DOCOSS shower under 2000 INR` | 1 |
| `Kitchen & Dining` | Nồi áp suất, cốc, chảo | 643 | `pressure cooker under 2500 INR` | 3 |
| `Mobiles & Accessories` | Cáp sạc, tai nghe, kính cường lực | 1.097 | `Remax charging cable under 300 INR` | 2 |
| `Pens & Stationery` | Hộp bút, bút bi, sổ tay | 313 | `pencil box under 500 INR` | 3 |
| `Sports & Fitness` | Tạ tay, gậy cricket, bóng rổ | 166 | Xem ca thử hai lượt bên dưới | 3 |
| `Tools & Hardware` | Đầu vít, dụng cụ cầm tay, mũ bảo hộ | 387 | `Bosch screwdriver under 1200 INR` | 3 |
| `Watches` | Đồng hồ kim, đồng hồ điện tử | 528 | `analog watch under 2000 INR` | 3 |

## Ca hai lượt cho đồ thể thao

1. Gửi `/reset`.
2. Gửi `Tìm đồ thể thao dưới 2.000 INR`. Bot hỏi bạn muốn tìm loại đồ thể thao nào.
3. Trả lời `tạ tay` trong cùng phiên. Lượt kiểm tra trả ba sản phẩm thuộc `Sports & Fitness`, với giá 625, 1.399 và 1.400 INR.

Để thử một nhánh khác, bắt đầu lại từ bước 1 rồi trả lời `giày nam` ở bước 3. Câu này chuyển sang nhóm `Footwear` và giữ trần giá **dưới 2.000 INR**. [Ca hội thoại với catalog thật](v2/stage10_acceptance.md#api-với-catalog-thật)

## Đọc kết quả khi thử

- `SUCCESS` và `DETERMINISTIC_FALLBACK` đều có thể trả gợi ý. Với `DETERMINISTIC_FALLBACK`, backend dựng phần giải thích từ dữ kiện catalog. [Nghiệm thu trên catalog thật](v2/stage10_acceptance.md#api-với-catalog-thật)
- Nếu bot hỏi làm rõ, gửi tên sản phẩm cụ thể hoặc trả lời đúng trường bot đang hỏi. Các câu có `under` yêu cầu giá **thấp hơn** con số đã ghi.
- Nếu muốn thử một nhóm ngoài phạm vi catalog, dùng câu `shop có bán quần áo không`. Catalog này có 0 sản phẩm trong nhóm `Clothing`. [Phạm vi catalog trên Telegram](v2/stage10_acceptance.md#telegram-thật)

## Thử hỏi đối tượng sử dụng

1. Gửi `Tôi muốn mua giày`. Ollama đọc yêu cầu. Python kiểm tra còn thiếu đối tượng, rồi gửi trường đó và ngôn ngữ cho Ollama soạn câu hỏi. Python gắn các lựa chọn lấy từ catalog.
2. Trả lời `Nam nhé, dưới 2.000 thôi`. Ollama đọc lượt trả lời. Python xác minh đối tượng từ tin nhắn, giữ loại sản phẩm ở lượt trước và lọc theo cả đối tượng lẫn trần giá.
3. Trong một phiên khác, khi bot đang hỏi đối tượng, gửi `lens hood under 1500 INR`. Kết quả dùng tiêu chí của câu mới.

Câu `Giày nam dưới 2.000 INR` đi thẳng đến tìm kiếm. Nếu bot đang hỏi đối tượng, bạn có thể trả lời `Mình thấy ai cũng được hết` để xem kết quả rộng hơn. Với yêu cầu về giày, Python đối chiếu các lựa chọn từ `Ideal For` trong catalog và dùng câu hỏi dự phòng nếu Ollama tạo câu sai trường hoặc sai ngôn ngữ. [Cấu hình câu hỏi](../config/catalog_audience.yaml)
