# Đề xuất ShopAssist V3 — Trợ lý tư vấn sản phẩm chuyên sâu có căn cứ

## 1. Tóm tắt đề xuất

ShopAssist V3 là hệ thống **Grounded Domain-Aware Product Advisory System** dành cho một sàn thương mại hoặc cửa hàng có catalog riêng. Hệ thống phục vụ khách đã tìm được một hoặc vài sản phẩm quan tâm và muốn hiểu sâu hơn trước khi quyết định mua: hỏi thông số kỹ thuật, kiểm tra tương thích, phân tích đánh đổi theo nhu cầu hoặc so sánh các mẫu đã chọn.

**Telegram Bot là kênh tương tác và kiểm thử của V3.** Khách gửi mã hoặc link của sản phẩm có trong catalog. ShopAssist xác định đúng mẫu, kiểm tra phạm vi hỗ trợ, giữ các sản phẩm và tiêu chí trong phiên, rồi trả lời dựa trên thông tin có nguồn. Giao diện bán hàng là điểm tích hợp về sau. Khi có giao diện, nó có thể gọi cùng API bằng các `product_id` khách đã chọn.

Về mặt kỹ thuật AI Engineering, V3 được thiết kế xoay quanh **4 trụ cột**:
1. **Chiến lược *General Engine, 3-Category Scoped Rollout*:** Lõi nhận diện sản phẩm, quản lý phiên và xử lý lượt được thiết kế tổng quát theo hướng *data-driven*; ở giai đoạn V3, hệ thống tập trung triển khai và chứng minh chiều sâu tư vấn trên **đúng 3 danh mục** (`Computers`, `Mobiles & Accessories`, `Watches` — 2.198 sản phẩm) thay vì dàn trải 16 danh mục, và từ chối rõ ràng các sản phẩm ngoài phạm vi ngay khi mở phiên.
2. **Pipeline nạp & chuẩn hóa tri thức offline (bước `4.0` trong [Data Flow Diagram](data-flow.md)):** Chuẩn hóa key thông số, đơn vị đo và trích xuất dữ kiện có phiên bản từ catalog và tài liệu kỹ thuật trước khi đưa vào phục vụ.
3. **Kiến trúc tri thức hai tầng:** Tách biệt **Tầng 1 — Instance Evidence** (dữ kiện gắn chặt từng `product_id`) khỏi **Tầng 2 — Domain Knowledge Asset** (quy tắc hỏi làm rõ, diễn giải thông số và đánh đổi theo ngành hàng).
4. **Kiểm chứng lúc chạy & Bộ đánh giá offline (Runtime Verification & Eval Harness):** Mọi nhận định đều được backend kiểm tra chéo nguồn trước khi trả lời và đo lường định lượng bằng bộ Golden Eval Suite.

## 2. Bối cảnh và lý do đổi hướng

[Đề xuất ban đầu](../v1/proposal.md) đặt trọng tâm vào tìm và xếp hạng sản phẩm từ yêu cầu mua sắm. Catalog đã xử lý ban đầu có **8.405 sản phẩm thuộc 16 danh mục**. Bảng `public.products` lưu tên, danh mục cấp một, hãng, giá, mô tả và thông số dạng JSONB. Tên danh mục cấp một có thể gom nhiều loại mặt hàng dưới cùng một nhãn. [Danh mục hiện có](../product_domains_telegram_tests.md) · [Schema PostgreSQL](../../database/migrations/001_create_product_knowledge_base.sql#L14)

Ca thử `I want to buy a camera.` minh họa giới hạn này. Bot trả về hai bộ sạc pin và một giá đỡ vì các tiêu đề đều chứa từ `camera`. Khi đối chiếu 72 bản ghi thuộc `Cameras & Accessories` trong catalog đã xử lý với cây danh mục Flipkart gốc, cả 72 nằm trong nhánh `Camera Accessories`. Với tiêu đề và danh mục cấp một, khớp từ khóa có thể đúng nhóm nhưng sai loại mặt hàng khách muốn mua. [Quy tắc đối chiếu hiện tại](../../src/shopassist/retrieval/product_matching.py#L66) · [Catalog đã xử lý](../../data/processed/products.parquet)

Bên cạnh đó, khảo sát trực tiếp `products.parquet` cho thấy hai khoảng trống dữ liệu nếu muốn làm chatbot tư vấn chuyên sâu:
- **Thông số rời rạc và thiếu đồng nhất:** Trung bình mỗi sản phẩm có khoảng **11,4 cặp `key-value`** trong `product_specifications`, nhưng tên trường không chuẩn hóa (ví dụ `Designed for` / `Designed For` / `Compatible Devices`, hay `Suitable For` / `Suitable for` / `Suitable_for`) và nhiều sản phẩm thiếu thông số quyết định cho câu hỏi tương thích hoặc sử dụng thực tế.
- **Thiếu tri thức diễn giải và đánh đổi:** Catalog chỉ chứa dữ kiện thô của từng sản phẩm, chưa có quy tắc diễn giải ý nghĩa kỹ thuật sang tác động thực tế cho người dùng (ví dụ *6-cell vs 9-cell* ảnh hưởng thế nào đến thời lượng pin và độ cồng kềnh, hoặc *Water Resistant* / chất liệu dây ảnh hưởng thế nào khi dùng hàng ngày).

Vì vậy, V3 đặt điểm bắt đầu ở **sản phẩm cụ thể mà khách đã chọn** để khóa phạm vi tư vấn, đồng thời **thu gọn phạm vi phục vụ xuống 3 danh mục giàu thông số nhất** (`Computers`, `Mobiles & Accessories`, `Watches`) đại diện cho cả 3 bài toán cốt lõi (kỹ thuật/bảo hành, tương thích thiết bị, so sánh đa tiêu chí) và từ chối sớm 13 danh mục còn lại ngay khi mở phiên.

## 3. Đối tượng và phạm vi

| Thành phần | Phạm vi V3 |
| --- | --- |
| Người sử dụng | Khách mua hàng đã có sản phẩm quan tâm hoặc một danh sách để so sánh trong 3 danh mục được hỗ trợ. |
| Kênh triển khai | Telegram Bot nhận mã/link sản phẩm, gửi câu hỏi làm rõ và hiển thị kết quả tư vấn có trích dẫn. |
| Phạm vi dữ liệu | Các sản phẩm thuộc **3 danh mục** trong `public.products` (`Computers`, `Mobiles & Accessories`, `Watches` — **2.198 sản phẩm**), tài liệu kỹ thuật duyệt trước cho Golden Subset (Tầng 1) và tài sản tri thức cho 3 danh mục (Tầng 2). |
| Chiến lược mở rộng | *General Engine, 3-Category Scoped Rollout*: lõi hệ thống tổng quát (thêm danh mục mới chỉ cần nạp thêm cấu hình + dữ liệu), chứng minh chiều sâu trên 3 danh mục và từ chối rõ 13 danh mục còn lại khi mở phiên. |
| Điểm vào | Một hoặc nhiều mã (`product_id`/`pid`) hay link đã lưu trong catalog. API dùng `product_id` làm định danh chuẩn sau khi đối chiếu. |
| Giá trị đầu ra | Tư vấn dựa trên bằng chứng có nguồn, so sánh công bằng theo tiêu chí, chỉ ra đánh đổi và hỏi 1 câu làm rõ cụ thể khi cần. |
| Ngôn ngữ | Mã nguồn, sơ đồ, tài sản tri thức, tin nhắn bot và ca kiểm thử dùng tiếng Anh. Proposal này dùng tiếng Việt. |

### 3.1. Trong phạm vi (In-Scope)

**Phạm vi 3 danh mục được hỗ trợ (2.198 / 8.405 sản phẩm trong `public.products`):**

| Danh mục (`category`) | Số sản phẩm | Spec TB/SP | Trọng tâm tư vấn chuyên sâu |
| --- | ---: | ---: | --- |
| `Computers` | 573 | 14,9 | Pin laptop, router, bàn phím; câu hỏi kỹ thuật, tương thích model (`Designed For`) và điều kiện bảo hành (`Warranty Summary`, `Covered/Not Covered in Warranty`). |
| `Mobiles & Accessories` | 1.097 | 9,2 | Phụ kiện điện thoại, cáp/sạc, kính cường lực; kiểm tra tương thích thiết bị (`Designed for` trên 846 SP), chất liệu (`Material`), chống nước (`Waterproof`). |
| `Watches` | 528 | 16,5 | Đồng hồ kim/điện tử; so sánh đa tiêu chí dày đặc (`Type`, `Ideal For`, `Strap Material`, `Water Resistant`) và phân tích đánh đổi theo ngữ cảnh sử dụng. |
| **Tổng cộng** | **2.198** | — | **Đủ 3 góc độ: kỹ thuật/bảo hành, tương thích thiết bị và so sánh đa tiêu chí.** |

- **Luồng nền tảng & kiểm soát phạm vi:** Đối chiếu chính xác mã hoặc link vào `public.products`, kiểm tra sản phẩm phải thuộc 1 trong 3 danh mục trên (từ chối rõ ràng nếu ngoài phạm vi), mở và cách ly phiên theo người gửi (`shopper_ref`), giữ ngữ cảnh nhiều lượt và xử lý gửi trùng (`request_key`).
- **Làm giàu dữ liệu theo 2 tầng:**
  - **Tầng 1 (Instance Evidence):** Chuẩn hóa `product_specifications` của cả 2.198 sản phẩm thuộc 3 danh mục vào `product_facts`, và làm giàu một tập **Golden Product Subset (15–30 sản phẩm tiêu biểu trải đều 3 danh mục)** bằng datasheet/manual đã duyệt (`manufacturer_doc`).
  - **Tầng 2 (Domain Knowledge Asset):** Xây dựng cấu hình tri thức cho 3 danh mục (`config/domain_knowledge/computers.yaml`, `mobiles_accessories.yaml`, `watches.yaml`) và tài liệu hướng dẫn (`data/knowledge_sources/<category>/*.md`) gồm `spec_aliases`, `clarification_slots`, `interpretation_rules` và `tradeoff_pairs`.
- **4 năng lực hội thoại chính:** (1) Tư vấn chi tiết & kiểm tra tương thích cho 1 sản phẩm; (2) So sánh nhiều sản phẩm trên cùng tiêu chí & đơn vị kèm phân tích đánh đổi; (3) Hỏi làm rõ chủ động nhiều lượt (`pending_field`); (4) Trung thực với bằng chứng (`answered`, `needs_clarification`, `insufficient_evidence`), nêu rõ phần thiếu hoặc mâu thuẫn thay vì suy diễn.
- **4 thành phần kỹ thuật bàn giao:** Pipeline nạp & chuẩn hóa tri thức offline, Advisory API & Session Engine trên PostgreSQL + Telegram Bot, Tầng LLM (`LLM Gateway`) kèm lớp xác minh runtime & Deterministic Fallback, và Offline Evaluation Harness với Golden Eval Suite.

### 3.2. Ngoài phạm vi (Out-of-Scope)

- **13 danh mục còn lại (6.207 sản phẩm)** trong `public.products` (ví dụ `Cameras & Accessories`, `Footwear`, `Automotive`, `Furniture`, ...): bị từ chối rõ ràng ngay tại bước mở phiên và thông báo cho khách danh sách 3 danh mục đang hỗ trợ.
- **Tìm kiếm và khám phá sản phẩm từ đầu (Search & Discovery)** trên toàn catalog (đã giải quyết ở V1/V2).
- **Làm giàu tài liệu kỹ thuật bên ngoài cho toàn bộ 2.198 sản phẩm** (chỉ làm giàu sâu bằng `manufacturer_doc` cho tập Golden Product Subset 15–30 sản phẩm để phục vụ đánh giá).
- **Xây dựng giao diện web bán hàng (Storefront UI)**, giỏ hàng, thanh toán, tồn kho hoặc giá thời gian thực (API thiết kế sẵn để storefront tích hợp về sau qua `product_id`).
- **Tự động crawl web ở runtime** hoặc cho phép mô hình tự bịa quy tắc diễn giải/tương thích chưa được duyệt.
- **Đa ngôn ngữ cho luồng chạy V3** (toàn bộ runtime, tri thức và bộ kiểm thử dùng tiếng Anh).

## 4. Các tình huống sử dụng chính

### 4.1. Tìm hiểu một sản phẩm & kiểm tra tương thích (`Computers` / `Mobiles & Accessories`)

Khách gửi mã hoặc link thuộc 1 trong 3 danh mục được hỗ trợ, bot xác nhận đúng mẫu rồi nhận câu hỏi. Với câu hỏi về một thuộc tính có dữ kiện, bot trả lời trực tiếp, diễn giải ý nghĩa thực tế (nếu có trong `interpretation_rules`) và dẫn nguồn. Với câu hỏi về khả năng tương thích, bot kiểm tra các định danh cần thiết theo `clarification_slots` của cả hai phía.

Ví dụ với nhóm `Computers`, catalog xác nhận **`4D Lenovo IdeaPad L08O6D02 6 Cell Laptop Battery`** có `Number Of Cells = 6` và `Designed For = Lenovo IdeaPad Y430 2781 V430a V450a Y430 Y430a Y430g 45K2221 L08O6D02`.
- Khi khách hỏi `Will this battery work with my Lenovo laptop?`, bot hỏi `What is your exact Lenovo laptop model?` và giữ nguyên mẫu pin trong phiên.
- Nếu khách trả lời `My laptop is Lenovo IdeaPad Y430a.`, bot đối chiếu thấy model khớp với `Designed For` và kết luận tương thích kèm trích dẫn `fact_id`.
- Ngược lại, nếu khách trả lời `My laptop is Lenovo ThinkPad X250.` (không có trong nguồn đã duyệt), bot trả về `insufficient_evidence` và nêu rõ chưa có bằng chứng xác nhận tương thích cho cặp model này.

Tương tự ở nhóm `Mobiles & Accessories`, với **`ACM TEM1161 Tempered Glass for Huawei Honor 6`** (`Type = Tempered Glass`, `Designed For = Huawei Honor 6`), bot chỉ xác nhận tương thích khi model điện thoại khách nêu khớp dữ kiện đã lưu.

### 4.2. So sánh các sản phẩm đã chọn (`Computers` / `Watches`)

Khách gửi các mẫu muốn so sánh và có thể nêu ưu tiên ngay hoặc bổ sung ở lượt sau. Bot dùng **cùng tiêu chí và đơn vị** (đã chuẩn hóa ở bước nạp dữ liệu offline) cho các mẫu, trình bày dữ kiện tương ứng, áp dụng `interpretation_rules` và `tradeoff_pairs` đã duyệt để giải thích khác biệt nào có ý nghĩa với nhu cầu của khách.

- **Ví dụ `Computers`:** Với câu `Which of these keyboards is better for a quiet office?`, bot tìm dữ kiện liên quan đến độ ồn cho từng mẫu bàn phím trong phiên. Nếu catalog chỉ có thông tin loại switch/thiết kế, bot trình bày đúng thông tin đó và chỉ ra giới hạn khi suy ra độ ồn thực tế. Nếu khách bổ sung `Keep it under 1,500 INR.`, giới hạn giá được áp dụng để đánh giá chính các sản phẩm trong phiên.
- **Ví dụ `Watches`:** Khi khách so sánh hai mẫu đồng hồ cho nhu cầu đeo đi mưa/đi làm, bot đối chiếu đồng bộ trên `Type`, `Strap Material` và `Water Resistant`, đồng thời áp dụng `tradeoff_pairs` (ví dụ dây da vs dây kim loại/nhựa về độ bền nước và thẩm mỹ) kèm trích dẫn nguồn.

### 4.3. Làm rõ, từ chối ngoài phạm vi và tiếp tục hội thoại

| Tình huống | Hành vi đề xuất |
| --- | --- |
| Một sản phẩm thuộc 13 danh mục ngoài phạm vi V3, quá 5 SP, hoặc so sánh chéo danh mục | Bot từ chối mở phiên mới (giữ nguyên phiên đang hoạt động nếu có), chỉ rõ mục không hợp lệ và liệt kê 3 danh mục hợp lệ (`Computers`, `Mobiles & Accessories`, `Watches`). |
| Một mã hoặc link trong danh sách chưa đối chiếu được | Bot chỉ rõ mục cần sửa và yêu cầu gửi lại danh sách. Phiên mới chỉ được mở sau khi xác nhận đủ sản phẩm hợp lệ (tối đa 5 SP, cùng danh mục nếu so sánh). |
| Thiếu thông tin khách có thể cung cấp (theo `clarification_slots`) | Bot hỏi một câu nhắm vào thông tin quyết định, lưu `pending_field` và tiếp tục ở lượt kế tiếp. Giới hạn tối đa 1–2 lượt/slot; nếu khách trả lời không biết hoặc vượt giới hạn, bot thoát vòng lặp và trả `insufficient_evidence`. |
| Nguồn thiếu thông số hoặc có dữ kiện mâu thuẫn | Bot trình bày phần xác minh được, nêu cụ thể phần còn thiếu hoặc sự khác biệt kèm phiên bản nguồn giữa các tài liệu. |
| Khách thay đổi tiêu chí | Bot cập nhật tiêu chí có căn cứ trong lượt mới và giữ danh sách sản phẩm. |
| Khách gửi một tập sản phẩm khác để tư vấn | Bot kiểm tra phạm vi 3 danh mục và mở phiên mới cho tập sản phẩm mới. |

## 5. Thiết kế hệ thống đề xuất

| Thành phần | Trách nhiệm |
| --- | --- |
| Pipeline nạp & chuẩn hóa tri thức offline | Đọc `public.products` (3 danh mục được hỗ trợ), tài liệu kỹ thuật duyệt trước và `domain_knowledge/*.yaml`; chuẩn hóa key qua `spec_aliases` và đơn vị đo; ghi `evidence_sources`, `product_facts` và `domain_rubrics`. |
| Telegram Bot | Nhận mã, link và câu hỏi. Gắn lượt với người gửi trong chat. Hiển thị xác nhận sản phẩm, thông báo từ chối ngoài phạm vi, câu hỏi làm rõ, bảng so sánh ngắn và trích dẫn. |
| API tư vấn | Đối chiếu tham chiếu với catalog, kiểm tra sản phẩm thuộc 3 danh mục hợp lệ, mở phiên, kiểm tra chủ phiên và tiếp nhận các lượt hỏi đáp. |
| Điều phối hội thoại | Đọc tập sản phẩm, tiêu chí đã xác nhận và `clarification_slots`; quyết định khi nào cần hỏi làm rõ hoặc gọi sinh phản hồi. |
| `LLM Gateway` (Turn Understanding & Grounded Generation) | Thực hiện hai tác vụ có JSON Schema ràng buộc: (1) trích xuất ý định & tiêu chí từ tin nhắn khách; (2) soạn lập luận tư vấn, so sánh và gắn `fact_id` / `rubric_id` từ dữ kiện được cấp. |
| Lớp xác minh & dự phòng (Runtime Verification & Deterministic Fallback) | Kiểm tra JSON Schema, đối chiếu phạm vi `product_id` và trích dẫn sau khi LLM trả lời; kích hoạt **Deterministic Fallback** từ `product_facts` nếu LLM lỗi hoặc vi phạm căn cứ. |
| Lớp tri thức hai tầng | Cung cấp `product_facts` theo đúng `product_id` (Tầng 1) và `domain_rubrics` theo 3 danh mục (Tầng 2) kèm nguồn và phiên bản. |
| Kho phiên | Lưu sản phẩm đã chọn, tiêu chí, lượt hội thoại, `pending_field` và trích dẫn (`advice_citations`). |

V3 **thay thế hoàn toàn** API và Telegram Bot của V1/V2 hiện tại (không duy trì luồng tìm kiếm V1/V2 nữa), đồng thời tái sử dụng hạ tầng Python, FastAPI, PostgreSQL và `LLM Gateway` hiện có. Tra cứu sản phẩm và dữ kiện trong phiên bắt đầu từ mã sản phẩm đã xác nhận. Bộ kiểm thử tích hợp và Golden Eval Suite có thể thay mô hình bằng phản hồi định sẵn (stub) để kiểm tra độc lập các quy tắc của backend. [Thành phần hiện có](../../README.md)

### 5.1. Tầng LLM, Xác minh trích dẫn và Cơ chế dự phòng

Thay vì để mô hình ngôn ngữ trò chuyện tự do, ShopAssist V3 tách tầng LLM thành **hai tác vụ có JSON Schema ràng buộc** chạy qua `LLM Gateway`:

1. **Turn Understanding (Hiểu lượt hỏi):**
   - *Đầu vào:* Tin nhắn mới của khách, ngữ cảnh phiên (`selected_products`, `criteria`, `pending_field`) và `clarification_slots` theo `sub_domain` của sản phẩm.
   - *Đầu ra JSON:* Ý định lượt hỏi (`detail`, `compatibility`, `compare`, `update_criteria`), các tiêu chí trích xuất kèm trích đoạn từ câu gốc của khách, và nhóm `fact_key` cần tra cứu.
   - *Quy tắc & xử lý lỗi:* Backend Python xác minh lại căn cứ trong tin nhắn gốc trước khi ghi vào `advice_session_criteria`. Nếu `LLM Gateway` trả sai JSON Schema hoặc timeout ở bước này, backend retry tối đa 1 lần; nếu vẫn lỗi thì trả lỗi tạm thời và giữ nguyên trạng thái phiên cũ để client retry an toàn bằng `request_key`.
2. **Deterministic Pre-Checks & Grounded Advice Generation (Tiền kiểm xác định & Sinh phản hồi có căn cứ):**
   - *Phân tầng 2 loại logic trước LLM:*
     - **Logic cứng (Python tính sẵn):** Khớp model tương thích `compatible_models`, lọc ngân sách `discounted_price <= budget`, so sánh số học và phát hiện mâu thuẫn giữa các nguồn đang hiệu lực (`is_active = TRUE`) cho cùng `(product_id, fact_key)` → xuất thành `verified_findings` và `conflicts[]` (tránh lỗi LLM gắn đúng `fact_id` nhưng kết luận sai).
     - **Logic định tính (Lọc cho LLM diễn giải):** Python lọc đúng các `interpretation_rules` và `tradeoff_pairs` đang active khớp với `sub_domain` và các `fact_key` hiện có của sản phẩm, rồi giao LLM Task 2 diễn giải kèm trích dẫn bắt buộc `rubric_id` + `fact_id`.
   - *Đầu vào LLM:* Tập `product_facts` (từ `evidence_sources.is_active = TRUE`) đã lọc theo đúng `product_id` trong phiên (kèm `unit`, `source_ref`, `revision`), `verified_findings`, `conflicts[]`, `domain_rubrics` đã lọc và tiêu chí đã xác nhận.
   - *Đầu ra JSON:* Danh sách nhận định (`claims`) với từng `claim_ref` gắn `fact_id` hoặc `rubric_id`, cờ phát hiện thiếu/mâu thuẫn dữ kiện, và nội dung phản hồi/bảng so sánh ngắn.

**Xác minh sau LLM & Deterministic Fallback:**
- Backend Python kiểm tra JSON Schema, đối chiếu mọi `fact_id` phải thuộc đúng sản phẩm trong `ADVICE_SESSION_PRODUCTS`, mọi `rubric_id` phải thuộc `DOMAIN_RUBRICS` đã duyệt, và bảo đảm không bỏ sót mâu thuẫn giữa các nguồn.
- Nếu LLM trả sai schema, gắn trích dẫn không hợp lệ hoặc gặp lỗi sinh phản hồi, backend chuyển sang **Deterministic Fallback** — dựng câu trả lời xác định trực tiếp từ bảng `PRODUCT_FACTS` và nguồn có sẵn thay vì tự suy diễn.
- Nếu `LLM Gateway` timeout hoặc lỗi kết nối trước khi ghi lượt, backend giữ nguyên trạng thái phiên đã xác nhận trước đó để client retry an toàn bằng `request_key`.

**Hạ tầng & Kiểm thử:** V3 chọn **Modal-hosted vLLM (`Qwen/Qwen2.5-7B-Instruct`)** ([cấu hình Modal](../../config/llm_gateway_v3_modal.yaml), khóa qua biến môi trường `MODAL_VLLM_API_KEY`, ngữ cảnh `16384` tokens, có bước warm-up `/models` xử lý cold start) làm LLM baseline chính (với `json_schema` strict và ghi telemetry độ trễ/token/lỗi phục vụ Golden Eval Suite); hỗ trợ tiêm phản hồi giả lập (stub) khi chạy kiểm thử tích hợp CI.

### 5.2. Hợp đồng giữa bot và API

- **Mở phiên & Hỗ trợ gửi gộp (1-shot open+ask).** Bot gửi mã hoặc link cùng định danh người gửi `shopper_ref = (chat_id, user_id)` trong cuộc trò chuyện. API chuẩn hóa URL (bỏ tracking params, `http`/`https`, trailing slash) và so khớp theo `product_id`, `pid` hoặc `product_url` (có index ở migration V3), kiểm tra số lượng (1–5 SP), `category` thuộc `('Computers', 'Mobiles & Accessories', 'Watches')` và cùng `category` nếu so sánh nhiều mẫu. Nếu hợp lệ hết, API tạo `session_id` (kèm TTL trượt, vd 24 giờ): nếu tin nhắn **chỉ có mã/link**, bot xác nhận các sản phẩm đã chọn và chờ câu hỏi tiếp theo; nếu tin nhắn **gửi gộp cả mã/link lẫn câu hỏi** (vd `Compare <url1> and <url2> for rainy commute`), API mở phiên **và chạy luôn lượt tư vấn đầu tiên** trong cùng 1 lần phản hồi. Nếu có mục không tra được hoặc ngoài phạm vi, API từ chối mở phiên mới (giữ nguyên phiên đang hoạt động nếu có) và trả danh sách mục cần sửa/ngoài phạm vi. Việc đổi sang tập sản phẩm mới được kích hoạt rõ ràng khi phát hiện link/PID mới hoặc lệnh `/new` / `/select`.
- **Xử lý lượt hỏi đáp.** Bot gửi `session_id`, `request_key` và nội dung tin nhắn trong ngữ cảnh định danh người gửi. API kiểm tra quyền truy cập và thời hạn phiên. Mỗi lượt tư vấn có một kết quả trong ba trạng thái `answered`, `needs_clarification` và `insufficient_evidence`.
- **Xử lý gửi lại.** `request_key` được dẫn xuất từ mã tin nhắn Telegram. Khi nhận lại cùng yêu cầu trong phiên, API dùng lại lượt đã lưu. Nếu cùng khóa đi kèm nội dung khác, API báo xung đột và giữ trạng thái đã xác nhận.

Luồng chi tiết được mô tả trong [Use Case Diagram](use-case.md), [Activity Diagram](activity.md), [Sequence Diagram](sequence.md) và [Data Flow Diagram](data-flow.md).

## 6. Mô hình dữ liệu, Tri thức hai tầng và Căn cứ tư vấn

V3 dùng lại `public.products` làm catalog gốc. Giá dùng trong tư vấn là giá ghi nhận trong catalog của cửa hàng. Dữ liệu giá, thông số và phiên bản tài liệu cần giữ được thời điểm và nguồn tương ứng để người đọc hiểu điều kiện của kết luận. [Schema catalog](../../database/migrations/001_create_product_knowledge_base.sql)

### 6.1. Kiến trúc tri thức hai tầng

- **Tầng 1 — Instance Evidence (`PRODUCT_PROFILES` + `EVIDENCE_SOURCES` + `PRODUCT_FACTS`):** `PRODUCT_PROFILES` ánh xạ mỗi `product_id` trong phạm vi sang `sub_domain` (ví dụ `laptop_battery`, `keyboard`, `router`, `watch`) bằng **rule-based** từ `product_name` + `spec keys` (từ điển trong YAML), sản phẩm không khớp rơi về `sub_domain = 'general'` của danh mục đó. `PRODUCT_FACTS` lưu từng dữ kiện kiểm chứng được theo đúng `product_id` (`fact_key`, `value`, `unit`, `source_locator`) với khóa unique nghiệp vụ bảo đảm nạp idempotent; pipeline nạp offline cũng materialize các cột cốt lõi (`discounted_price`, `retail_price`, `brand`, `rating`) và **trích xuất tự động bằng rule/regex các thuộc tính phổ biến từ `products.description`** (bảo hành, chống nước, dung lượng pin, tương thích..., với `source_locator = 'products.description'`) cho toàn bộ 2.198 SP thành `catalog_record` facts. Nguồn (`evidence_sources`) và quy tắc (`domain_rubrics`) đều có `is_active BOOLEAN NOT NULL DEFAULT TRUE` để giữ bản cũ làm lịch sử/audit cho `advice_citations`, nhưng runtime chỉ truy vấn các bản `is_active = TRUE`.
- **Tầng 2 — Domain Knowledge Asset (`DOMAIN_RUBRICS` + nguồn `domain_guide`):** Lưu tri thức tư vấn cấp danh mục cho 3 danh mục được hỗ trợ, quản lý phiên bản bằng Git theo cấu trúc đã khởi đầu ở [catalog_audience.yaml](../../config/catalog_audience.yaml):
  - **Cấu hình có cấu trúc (`config/domain_knowledge/computers.yaml`, `mobiles_accessories.yaml`, `watches.yaml`):** Validate bằng Pydantic, gồm `spec_aliases` (gom các key rời rạc về tên chuẩn, ví dụ `Designed for` / `Designed For` / `Compatible Devices` → `compatible_models`, `Suitable For` / `Suitable for` / `Suitable_for` → `suitable_for`), `clarification_slots`, `interpretation_rules` và `tradeoff_pairs`.
  - **Tài liệu tham chiếu được duyệt (`data/knowledge_sources/<category>/*.md`):** Buying guide, hướng dẫn chọn mua và lưu ý kỹ thuật cho 3 danh mục, gắn với `source_kind = domain_guide` và `source_locator` theo từng mục.

### 6.2. Quy trình 4 bước tạo Domain Knowledge Asset (Offline)

1. **Bottom-up Profiling:** Thống kê phân bố `key` và giá trị thực tế trong `product_specifications` của 3 danh mục (`Computers`, `Mobiles & Accessories`, `Watches`) để chỉ viết quy tắc cho các thuộc tính thực sự có dữ liệu.
2. **Authoritative Sourcing:** Thu thập nguồn uy tín cho buying guide của 3 danh mục (Tầng 2) và datasheet/manual cho Golden Product Subset 15–30 sản phẩm (Tầng 1 bổ sung, bao gồm cả ca thiếu và ca mâu thuẫn nguồn). Ghi rõ `source_ref` và `observed_at`.
3. **LLM-Assisted Curation & Human Approval:** Dùng LLM hỗ trợ soạn nháp YAML/Markdown ở bước offline, sau đó con người rà soát, loại bỏ suy diễn không có nguồn và chuẩn hóa đơn vị trước khi commit. LLM không bao giờ tự sinh luật mới ở runtime.
4. **Automated Ingestion (Pipeline nạp offline):** Chạy script nạp đọc catalog (3 danh mục) + tài liệu kỹ thuật + cấu hình YAML/Markdown để cập nhật `evidence_sources`, `product_facts` và `domain_rubrics`.

### 6.3. Các nhóm bảng PostgreSQL đề xuất

| Nhóm bảng | Vai trò |
| --- | --- |
| `products` | Bản ghi sản phẩm hiện có, định danh bằng `product_id` (bổ sung index trên `pid` và `product_url` chuẩn hóa ở migration V3). |
| `product_profiles` | Ánh xạ mỗi `product_id` trong 3 danh mục sang `sub_domain` (`laptop_battery`, `keyboard`, `watch`, hoặc `general`) bằng rule-based để runtime nạp đúng `domain_rubrics`. |
| `evidence_sources` | Lưu nguồn chứng cứ có phiên bản (`source_kind`: `catalog_record`, `manufacturer_doc`, `domain_guide`, kèm `source_ref`, `revision`, `is_active`, `observed_at`) với `UNIQUE(source_kind, source_ref, revision)`. |
| `product_facts` | Lưu dữ kiện chuẩn hóa theo `product_id`, `source_id`, `fact_key`, `value`, `unit` và `source_locator` (gồm spec JSONB chuẩn hóa, cột giá/hãng/rating được materialize và thuộc tính trích bằng regex từ `products.description`), idempotent qua khóa unique nghiệp vụ. |
| `domain_rubrics` | Lưu các quy tắc cấp ngành hàng cho 3 danh mục (`clarification_slot`, `interpretation_rule`, `tradeoff_pair`) gắn với `source_id`, `revision` và `is_active`. |
| `advice_sessions`, `advice_session_products` | Gắn `shopper_ref = (chat_id, user_id)` với phiên (có `expires_at`) và lưu danh sách 1–5 sản phẩm đã xác nhận theo thứ tự `position`. |
| `advice_turns`, `advice_session_criteria` | Lưu `turn_index`, tin nhắn, phản hồi, trạng thái lượt (`answered`, `needs_clarification`, `insufficient_evidence`), `pending_field`, `fallback_used`, `telemetry` (latency/tokens/model) và giá trị hiện hành của từng tiêu chí (FK kép `(session_id, updated_in_turn_id)` bảo đảm cùng phiên). |
| `advice_citations` | Liên kết từng nhận định (`claim_ref`) với đúng một `fact_id` (thuộc sản phẩm trong phiên) hoặc một `rubric_id` (thuộc `domain_rubrics` đã duyệt) bằng 2 partial unique index (`WHERE fact_id IS NOT NULL` và `WHERE rubric_id IS NOT NULL`). |

Xem [ERD khái niệm](erd-conceptual.md) để hiểu thực thể nghiệp vụ và [ERD logic](erd-logical.md) để xem khóa, cột và ràng buộc toàn vẹn đề xuất.

## 7. Kiểm thử, Đánh giá AI và Tiêu chí nghiệm thu

Kiểm thử và đánh giá được thực hiện ở bốn mức:
1. **Kiểm thử đơn vị:** Xác nhận ánh xạ mã/link, kiểm tra allow-list 3 danh mục, chuẩn hóa `spec_aliases` & `unit`, áp dụng `domain_rubrics` và kiểm tra điều kiện trích dẫn.
2. **Kiểm thử tích hợp qua API:** Kiểm tra mở/từ chối phiên, trích dẫn (`fact_id` / `rubric_id`), ràng buộc phạm vi sản phẩm và xử lý gửi lại (`request_key`).
3. **Offline Evaluation Harness (Golden Eval Suite):** Chạy tự động trên tập kịch bản chuẩn thuộc 3 danh mục (đủ dữ kiện, thiếu dữ kiện, mâu thuẫn nguồn, làm rõ nhiều lượt, so sánh trade-off) với LLM cố định hoặc phản hồi giả lập.
4. **Kiểm thử Telegram:** Xác nhận luồng nhiều lượt trên Telegram thật hoặc phiên thử được kiểm soát. Tin nhắn, tên ca và kỳ vọng kiểm thử dùng tiếng Anh.

| Test scenario | Telegram input or event | Expected behavior |
| --- | --- | --- |
| Exact product link (`Computers`) | `I'd like advice about this product: <catalog product URL>.` | Match the URL to the exact catalog product and open a session. |
| Out-of-scope category | `I'd like advice about this product: <Footwear or Cameras & Accessories URL>.` | Reject opening a session and inform the customer that V3 supports `Computers`, `Mobiles & Accessories`, and `Watches`. |
| Unresolved reference | `Compare <valid product ID> and <unknown product ID>.` | Identify the unresolved item and ask for a clearer reference before opening a comparison session. |
| Missing compatibility detail (`Computers`) | `Will this battery work with my Lenovo laptop?` (with `4D Lenovo IdeaPad L08O6D02` selected) | Ask for the exact Lenovo laptop model (`clarification_slot`) and keep the selected battery. |
| Verified compatibility (`Computers`) | `My laptop is Lenovo IdeaPad Y430a.` | Confirm compatibility using `Designed For` and cite the corresponding `fact_id`. |
| Compatibility without supporting evidence | `My laptop is Lenovo ThinkPad X250.` | Return `insufficient_evidence` and state that compatibility is unverified when approved sources do not confirm that model. |
| Conflicting sources | `What is the battery capacity of <product ID>?` | Report both values with their `source_ref` and `revision` instead of guessing one value. |
| Evidence-based comparison (`Computers`) | `Which of these two keyboards is better for a quiet office?` | Apply the same noise-related criteria, cite available facts, and identify any missing evidence. |
| Domain-guided trade-off comparison (`Watches`) | `Compare <watch A> and <watch B> for rainy daily commute.` | Compare normalized `Type`, `Strap Material`, and `Water Resistant` facts and cite `interpretation_rule` / `tradeoff_pair`. |
| New purchase criterion | `Keep it under 1,500 INR.` | Apply the budget to the selected products and keep the other criteria. |
| Product selection change | `Now compare <product C> and <product D>.` | Validate both against the 3 supported categories and start a new session. |
| Duplicate Telegram message | Deliver the same message twice. | Reuse the stored turn and reply without duplicating the state update. |
| LLM generation failure or invalid citation | LLM times out, violates JSON Schema, or cites an unselected product. | Reject ungrounded claims and return a Deterministic Fallback built from verified `PRODUCT_FACTS` (or preserve prior session state on timeout). |

### Chỉ số đánh giá AI Engineering (Golden Eval Suite)

| Nhóm chỉ số | Mục tiêu đo |
| --- | --- |
| **Citation Precision / Faithfulness** | Tỷ lệ nhận định có `fact_id` hoặc `rubric_id` thực sự hỗ trợ đúng nội dung khẳng định và thuộc đúng phạm vi phiên (**ngưỡng đạt ≥ 95%** trên baseline Modal `Qwen2.5-7B-Instruct`). |
| **Abstention Accuracy (Honesty Rate)** | Tỷ lệ trả về `insufficient_evidence` hoặc nêu rõ mâu thuẫn khi thiếu dữ kiện/nguồn xung đột, không bịa thông số (**ngưỡng đạt ≥ 90%** trên baseline Modal `Qwen2.5-7B-Instruct`). |
| **Clarification Efficiency / Utility** | Tỷ lệ hỏi đúng `clarification_slot` làm thay đổi kết luận trong tối thiểu lượt và dùng lại câu trả lời ở lượt kế tiếp. |
| **Comparison Fairness** | Mức độ áp dụng đồng nhất tiêu chí và đơn vị đo cho mọi sản phẩm đang so sánh. |
| **System Reliability** | Độ trễ theo lượt, lượng token/chi phí trên mỗi phiên và tỷ lệ idempotency khi gửi trùng `request_key` (**Idempotency = 100%**). |

**Điều kiện nghiệm thu phạm vi & luồng nền tảng.** Cả 3 danh mục được hỗ trợ (`Computers`, `Mobiles & Accessories`, `Watches`) đều có mẫu kiểm thử nhận diện theo mã/link và hỏi tiếp trong cùng phiên; các mẫu thử từ 13 danh mục còn lại bị từ chối rõ ràng ngay khi mở phiên.

**Điều kiện nghiệm thu tư vấn chuyên sâu.** Trên tập Golden Product Subset (15–30 sản phẩm thuộc 3 danh mục) có tài liệu đối chiếu, câu trả lời phải trích nguồn đúng sản phẩm và rubric đã duyệt; các ca thiếu dữ liệu hoặc mâu thuẫn phải nêu rõ phần chưa xác minh; các ca hỏi làm rõ phải chứng minh câu trả lời của khách được dùng ở lượt tiếp theo.

## 8. Lộ trình triển khai đề xuất

| Giai đoạn | Kết quả cần có |
| --- | --- |
| 1. Khảo sát sâu 3 danh mục & Chốt Golden Subset | Thống kê đầy đủ key/giá trị trong `product_specifications` của `Computers`, `Mobiles & Accessories`, `Watches` (2.198 SP); chốt Golden Product Subset (15–30 mẫu gồm đủ dữ kiện, thiếu dữ kiện và mâu thuẫn). |
| 2. Pipeline nạp & chuẩn hóa tri thức offline & Domain Knowledge Asset | Xây dựng `computers.yaml`, `mobiles_accessories.yaml`, `watches.yaml` và `data/knowledge_sources/<category>/*.md` theo quy trình 4 bước; triển khai script nạp chuẩn hóa vào `evidence_sources`, `product_facts` và `domain_rubrics`. |
| 3. Mở phiên Telegram & Tư vấn 1 sản phẩm | Nhận mã/link, kiểm tra allow-list 3 danh mục (từ chối ngoài phạm vi), cách ly phiên theo `shopper_ref`, xử lý `request_key`, tra `product_facts`, hỏi làm rõ theo `clarification_slots` và kiểm chứng trích dẫn runtime. |
| 4. So sánh sản phẩm & Phân tích đánh đổi | Đối chiếu nhiều mẫu trên cùng tiêu chí/đơn vị, áp dụng `interpretation_rules` và `tradeoff_pairs`, giữ cập nhật tiêu chí qua các lượt và báo phần còn thiếu. |
| 5. Offline Eval Harness & Nghiệm thu | Chạy Golden Eval Suite đo các chỉ số AI Engineering trên 3 danh mục, kiểm thử từ chối ngoài phạm vi và nghiệm thu thực tế qua Telegram. |

## 9. Rủi ro và cách xử lý

| Rủi ro | Cách xử lý đề xuất |
| --- | --- |
| Khách gửi sản phẩm thuộc 13 danh mục ngoài phạm vi V3 | Kiểm tra danh mục ngay khi mở phiên; từ chối tạo phiên, chỉ rõ sản phẩm không được hỗ trợ và liệt kê 3 danh mục hợp lệ. |
| Hai biến thể có tên hoặc link gần giống nhau | Xác nhận bằng mã catalog và tên model. Hỏi lại tham chiếu trước khi ghi lựa chọn vào phiên nếu kết quả còn nhập nhằng. |
| Tên trường thông số và đơn vị trong catalog không đồng nhất | Chuẩn hóa về `fact_key` chuẩn và cột `unit` qua `spec_aliases` trong Pipeline nạp tri thức offline trước khi đưa vào so sánh. |
| Catalog thiếu thông số ảnh hưởng đến quyết định mua | Đo độ phủ theo tiêu chí trên 3 danh mục; bổ sung nguồn `manufacturer_doc` đã duyệt cho tập Golden Subset. |
| Dữ kiện cũ hoặc mâu thuẫn giữa các nguồn | Lưu `revision`, `observed_at` và `source_locator`. Nêu rõ cả hai giá trị và nguồn khi chưa đủ cơ sở chọn một giá trị. |
| Mô hình tự bịa quy tắc diễn giải hoặc suy diễn tương thích | Chỉ cho phép dùng `DOMAIN_RUBRICS` đã duyệt (gắn `rubric_id`) và `PRODUCT_FACTS` theo đúng `product_id` của phiên; backend kiểm chứng trích dẫn trước khi trả lời. |
| LLM gắn đúng `fact_id` nhưng kết luận sai logic/số học (tương thích, ngân sách) | Chạy **Deterministic Pre-Checks** bằng Python (khớp `compatible_models`, lọc `discounted_price <= budget`, phát hiện `conflicts[]`) trước khi gọi LLM Task 2 để mô hình chỉ diễn đạt trên `verified_findings`. |
| `LLM Gateway` lỗi, timeout hoặc trả sai JSON Schema / trích dẫn giả | Kích hoạt **Deterministic Fallback** dựng phản hồi từ `PRODUCT_FACTS` đã xác minh, hoặc giữ nguyên trạng thái phiên cũ để client retry an toàn bằng `request_key`. |
| Lượt hỏi tiếp dùng nhầm sản phẩm hoặc phiên | Gắn phiên với `shopper_ref` trong chat, giữ tập sản phẩm đã xác nhận, kiểm tra chủ phiên và kiểm thử cách ly phiên. |

Tài liệu tổng quan, sơ đồ và ví dụ hội thoại được tập hợp tại [ShopAssist V3](README.md).
