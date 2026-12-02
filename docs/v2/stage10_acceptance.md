# Stage 10 · Nghiệm thu chạy thử V2

Đợt chạy ngày 01/12/2026 dùng LangGraph với checkpoint RAM, Ollama 0.40.19 cục bộ và model `qwen2.5:1.5b-instruct-local`. Catalog Supabase PostgreSQL 17.11 và pgvector được truy cập chỉ đọc. TF-IDF và dữ liệu văn bản chuẩn có 8.405 sản phẩm. Xếp hạng dùng RRF, truy xuất tối đa 20 ứng viên và trả tối đa 3 sản phẩm mỗi lượt.

Các kiểm tra Q1S, R3 và cập nhật hội thoại đã chạy lại trên Ollama để xác minh profile thử nghiệm còn hiệu lực. Bộ hồi quy đạt **900 ca** sau khi bổ sung ca đổi chủ đề trên fixture chứa cả tai nghe và hộp đựng. Cảnh báo `AsyncMock` từ bộ kiểm thử cũ vẫn xuất hiện.

## API với catalog thật

FastAPI báo sẵn sàng và toàn bộ **14 lượt trong 7 kịch bản** đạt kỳ vọng. Mỗi kịch bản dùng phiên mới. Nhật ký JSONL ghi nhánh, lý do chuyển nhánh, trường và số câu hỏi, đường retry, bộ lọc, thứ tự sản phẩm và độ trễ theo bước. Độ trễ bên dưới là thời gian chạy qua bộ điều phối LangGraph.

| Ca | Kết quả quan sát | Hiểu yêu cầu | Tìm sản phẩm | Giải thích | Độ trễ |
| --- | --- | --- | --- | --- | ---: |
| Đồ thể thao dưới 2.000 INR | Hỏi một câu về loại sản phẩm | Cần làm rõ | Chưa chạy | Chưa chạy | 622 ms |
| Giày nam | Cùng yêu cầu, `Footwear`, nam, `price < 2000 INR` | Đã xác minh | 3 sản phẩm | `DETERMINISTIC_FALLBACK` | 1.112 ms |
| Retry lượt hỏi đầu | Trả lại câu hỏi đã lưu với mã HTTP mới | Dùng phản hồi đã lưu | Chưa chạy | Chưa chạy | 0,18 ms |
| Tăng lên 3.000 INR | Giữ cùng yêu cầu, loại giày và đối tượng nam, trần thành `< 3000 INR` | Đã xác minh | 3 sản phẩm | `DETERMINISTIC_FALLBACK` | 802 ms |
| Đổi sang tai nghe | ID yêu cầu mới và bộ đếm bằng 0. Bộ lọc là `Mobiles & Accessories`, ngân sách cũ đã được gỡ | Đã xác minh | `NO_RESULTS` sau lọc ứng viên | Chưa chạy | 1.029 ms ở lượt đổi |
| Hai câu hỏi rồi chờ | Câu thứ hai cụ thể hơn. Lượt chờ giữ bộ đếm 2 và phát 0 câu. Sau khi nhận `giày nam`, hệ thống tìm theo trần cũ | Đã xác minh khi nhận câu trả lời cuối | 3 sản phẩm | `DETERMINISTIC_FALLBACK` ở lượt tìm | 924 ms ở lượt tìm |
| Thiếu thương hiệu | Đi thẳng tới tìm kiếm với `Footwear` và trần nghiêm ngặt | Đã xác minh | 3 sản phẩm | `DETERMINISTIC_FALLBACK` | 735 ms |
| Catalog rỗng với ngân sách dưới 1 INR | `NO_RESULTS` và danh sách rỗng | Đã xác minh | `NO_RESULTS` | Chưa chạy | 534 ms |
| `già thể thao nam` | Đi thẳng tới tìm kiếm giày thể thao trong `Footwear` | Đã xác minh | 3 sản phẩm | `DETERMINISTIC_FALLBACK` | 859 ms |
| `laptop sleeve` | `NO_RESULTS` sau bước lọc loại sản phẩm trên catalog thật | Đã xác minh | `NO_RESULTS` | Chưa chạy | 564 ms |

Ở lượt `giày nam`, thứ tự sản phẩm và giá INR là `dc279725fe71b76a7866c14ae220a6d9` (499), `8a3e23b6dc2d811d53bf9544c3e5f1a5` (499), `ca1f2174844857098f6c8912c90811be` (444). Gateway ghi `CONFIGURATION_ERROR` cho schema sinh giải thích của các tập ứng viên live. Profile thử nghiệm mới xác minh các schema của fixture, vì vậy các lượt tìm được sản phẩm dùng giải thích từ dữ kiện catalog.

## Các ca dùng fixture và dịch vụ kiểm thử

- Fixture có sản phẩm giá đúng 2.000 INR, ba lô, giày nữ và giày nam thường. Kết quả giữ đúng sản phẩm phù hợp với loại, đối tượng và toán tử giá. Một lượt thiếu `session_id` giữ đúng hợp đồng và thứ tự sản phẩm trên cả hai cấu hình. [Hồi quy một lượt](../../tests/test_v2_single_turn_baseline.py)
- Retry đồng thời, timeout, lỗi trước commit, TTL và retry qua restart đạt trên PostgreSQL 16.14 test. [Kiểm thử retry](../../tests/test_v2_turn_idempotency.py) · [Kiểm thử PostgreSQL](../../tests/test_v2_postgres_checkpoint.py)
- Hai chat xen kẽ, tin đến sát `/reset` và khởi động lại cả bot lẫn API đạt qua hàng chờ Telegram với API Telegram giả lập. [Kiểm thử Telegram](../../tests/test_v2_telegram.py)
- Fixture tai nghe chứa cả hộp đựng và tai nghe giá 3.999 INR. Lượt đổi chủ đề loại hộp đựng, bỏ trần 2.000 INR và tìm được tai nghe. [Kiểm thử đổi chủ đề](../../tests/test_v2_shopping_turn_gateway.py)

## Telegram thật

API loopback đã sẵn sàng. Bot đã xác nhận chat riêng của người vận hành và đang chờ hai tin nhắn của ca chính.

Kiểm thử Telegram phát hiện `tôi muốn tìm đồ thể thao` trả `INVALID_INPUT` sau một lượt tìm giày. Gateway nhận JSON hợp lệ. Khi tái hiện với ngữ cảnh `Footwear`, Ollama đề xuất `new_request`, `product_type=sports` và `audience=men` dù câu không có từ `nam`. Bộ nhận diện Python bỏ sót cụm `tôi muốn tìm`, nên nhánh làm rõ loại sản phẩm chưa được chọn.

Bản sửa nhận diện cụm đó, chuẩn hóa Unicode khi gửi sang Ollama và chỉ dùng bản nháp đã xác minh từ câu gốc khi đề xuất của Ollama không có căn cứ. 82 ca hồi quy liên quan đạt. 7 lượt API với catalog thật đạt, gồm ca dưới 2.000 INR và ca mới sau một lượt tìm đã hoàn tất. Ở ca mới, bot hỏi loại sản phẩm rồi tìm giày nam sau câu trả lời, với ngân sách trống. API loopback đã nạp bản sửa. [Ca hồi quy Unicode và context](../../tests/test_v2_shopping_turn_gateway.py)

Ba tin tiếp theo qua Telegram cũng bị gửi vào nhánh cập nhật yêu cầu đang lưu. Khi tái hiện sau một lượt tìm tạ tay, Ollama trả `new_request` cho cả ba, với `product_type` lần lượt là `weight`, `electronic`, `clothing` và tự thêm giới tính. Bản sửa trả lời lời chào, hỏi loại sản phẩm cho nhóm điện tử và trả thông tin về phạm vi catalog cho quần áo. Catalog đang dùng có 0 sản phẩm thuộc `Clothing`. Lời chào và câu hỏi quần áo giữ nguyên yêu cầu đang chờ. 132 ca hồi quy liên quan và 5 lượt qua API thật đã đạt, gồm lượt `tai nghe` nối tiếp câu hỏi điện tử. [Bài kiểm thử Telegram giả lập](../../tests/test_v2_telegram.py)

## Chạy lại

Tạo profile Ollama thử nghiệm với bằng chứng còn hiệu lực qua hai công cụ xác minh trước khi chạy các ca live. Chỉ dùng catalog đã cấu hình và địa chỉ Telegram riêng được xác nhận. [Xác minh Q1S và R3](../../scripts/validate_phase18_5.py) · [Xác minh cập nhật hội thoại](../../scripts/validate_v2_shopping_turn.py)

```powershell
python scripts/validate_v2_live_api.py --gateway-config .deps/v2-stage10-native/gateway.yaml --out .deps/v2-stage10-api-next
```

Kết quả chi tiết của đợt chạy nằm trong `.deps/v2-stage10-live-api-03/api.jsonl` và `.deps/v2-stage10-live-api-03/telemetry/gateway.jsonl`. Công cụ Telegram dùng tham số `--stage10` để ghi hai lượt của ca chính. [Công cụ Telegram](../../scripts/validate_phase18_7_telegram.py)
