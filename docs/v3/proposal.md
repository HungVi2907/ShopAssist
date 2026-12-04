# Đề xuất ShopAssist V3 — Trợ lý tư vấn sản phẩm

## 1. Tóm tắt đề xuất

ShopAssist V3 là trợ lý tư vấn dành cho một sàn thương mại hoặc cửa hàng có catalog riêng. Hệ thống phục vụ khách đã tìm được một hoặc vài sản phẩm quan tâm và muốn hiểu sâu hơn trước khi quyết định mua. Khách có thể hỏi về thông số, kiểm tra sự phù hợp với nhu cầu hoặc so sánh các mẫu đã chọn.

**Telegram Bot là kênh tương tác và kiểm thử của V3.** Khách gửi mã hoặc link của sản phẩm có trong catalog. ShopAssist xác định đúng mẫu, giữ các sản phẩm và tiêu chí trong phiên, rồi trả lời dựa trên thông tin có nguồn. Giao diện bán hàng là điểm tích hợp về sau. Khi có giao diện, nó có thể gọi cùng API bằng các `product_id` khách đã chọn.

## 2. Bối cảnh và lý do đổi hướng

[Đề xuất ban đầu](../v1/proposal.md) đặt trọng tâm vào tìm và xếp hạng sản phẩm từ yêu cầu mua sắm. Catalog đã xử lý hiện có **8.405 sản phẩm thuộc 16 danh mục**. Bảng `public.products` lưu tên, danh mục cấp một, hãng, giá, mô tả và thông số dạng JSONB. Tên danh mục cấp một có thể gom nhiều loại mặt hàng dưới cùng một nhãn. [Danh mục hiện có](../product_domains_telegram_tests.md) · [Schema PostgreSQL](../../database/migrations/001_create_product_knowledge_base.sql#L14)

Ca thử `I want to buy a camera.` minh họa giới hạn này. Bot trả về hai bộ sạc pin và một giá đỡ vì các tiêu đề đều chứa từ `camera`. Khi đối chiếu 72 bản ghi thuộc `Cameras & Accessories` trong catalog đã xử lý với cây danh mục Flipkart gốc, cả 72 nằm trong nhánh `Camera Accessories`. Với tiêu đề và danh mục cấp một, khớp từ khóa có thể đúng nhóm nhưng sai loại mặt hàng khách muốn mua. [Quy tắc đối chiếu hiện tại](../../src/shopassist/retrieval/product_matching.py#L66) · [Catalog đã xử lý](../../data/processed/products.parquet)

V3 đặt điểm bắt đầu ở **sản phẩm cụ thể mà khách đã chọn**. Mã sản phẩm xác định phạm vi tư vấn. Hội thoại được dùng để làm rõ tiêu chí, đối chiếu thông tin có sẵn và giải thích những khác biệt có thể ảnh hưởng đến quyết định mua.

## 3. Đối tượng và phạm vi

| Thành phần | Phạm vi V3 |
| --- | --- |
| Người sử dụng | Khách mua hàng đã có sản phẩm quan tâm hoặc một danh sách để so sánh. |
| Kênh triển khai | Telegram Bot nhận sản phẩm, gửi câu hỏi làm rõ và hiển thị kết quả tư vấn. |
| Phạm vi dữ liệu | Một catalog của cửa hàng, cùng các tài liệu tham chiếu được cửa hàng duyệt nếu có. |
| Điểm vào | Một hoặc nhiều mã hay link đã lưu trong catalog. API dùng `product_id` làm định danh chuẩn sau khi đối chiếu. |
| Giá trị đầu ra | Thông tin có nguồn, so sánh theo tiêu chí của khách hoặc một câu hỏi cụ thể khi câu trả lời có thể thay đổi kết luận. |
| Ngôn ngữ | Mã nguồn, tin nhắn của bot và các ca kiểm thử dùng tiếng Anh. Proposal này dùng tiếng Việt. |

Luồng nhận diện sản phẩm và giữ phiên dùng chung cho toàn bộ catalog. Chất lượng tư vấn chuyên sâu phụ thuộc vào mức đầy đủ của thông số và tài liệu cho từng mẫu. Vì vậy, V3 có thể kiểm chứng luồng chung trên cả 16 nhóm, đồng thời chọn các nhóm có dữ kiện đối chiếu được để đánh giá chiều sâu tư vấn.

## 4. Các tình huống sử dụng chính

### 4.1. Tìm hiểu một sản phẩm

Khách gửi mã hoặc link, bot xác nhận đúng mẫu rồi nhận câu hỏi. Với câu hỏi về một thuộc tính có dữ kiện, bot trả lời trực tiếp và dẫn nguồn. Với câu hỏi về khả năng tương thích, bot kiểm tra các định danh cần thiết của cả hai phía, chẳng hạn model của bộ sạc và mã pin.

Ví dụ, catalog xác nhận **Camelion BC-1012** là bộ sạc pin. Khi khách hỏi `Will this charger work with my camera battery?`, bot hỏi `What is the model number of your camera battery?` và giữ nguyên bộ sạc trong phiên. Nếu khách trả lời `The battery model is NP-FW50.`, bot đối chiếu đúng hai model rồi kết luận theo bằng chứng tìm được. Nếu nguồn chưa xác nhận quan hệ tương thích, bot nêu rõ trạng thái chưa xác minh. Việc nhận diện được mã pin chỉ làm rõ đối tượng cần kiểm tra.

### 4.2. So sánh các sản phẩm đã chọn

Khách gửi các mẫu muốn so sánh và có thể nêu ưu tiên ngay hoặc bổ sung ở lượt sau. Bot dùng **cùng tiêu chí và đơn vị** cho các mẫu, trình bày dữ kiện tương ứng, sau đó giải thích khác biệt nào có ý nghĩa với nhu cầu của khách.

Với câu `Which of these keyboards is better for a quiet office?`, bot tìm dữ kiện liên quan đến độ ồn cho từng mẫu. Nếu catalog chỉ có thông tin loại switch, bot trình bày đúng thông tin đó và chỉ ra giới hạn khi suy ra độ ồn thực tế. Nếu khách bổ sung `Keep it under 1,500 INR.`, giới hạn giá được áp dụng để đánh giá chính các sản phẩm trong phiên. Mỗi mẫu được đánh dấu theo giá đã ghi nhận.

### 4.3. Làm rõ và tiếp tục hội thoại

| Tình huống | Hành vi đề xuất |
| --- | --- |
| Một mã hoặc link trong danh sách chưa đối chiếu được | Bot chỉ rõ mục cần sửa và yêu cầu gửi lại danh sách. Phiên mới được mở sau khi xác nhận đủ sản phẩm. |
| Thiếu thông tin khách có thể cung cấp | Bot hỏi một câu nhắm vào thông tin quyết định, lưu trường đang chờ và tiếp tục ở lượt kế tiếp với cùng sản phẩm. |
| Nguồn thiếu thông số hoặc có dữ kiện mâu thuẫn | Bot trình bày phần xác minh được và nêu cụ thể phần còn thiếu hoặc khác nhau giữa các nguồn. |
| Khách thay đổi tiêu chí | Bot cập nhật tiêu chí có căn cứ trong lượt mới và giữ danh sách sản phẩm. |
| Khách gửi một tập sản phẩm khác để tư vấn | Bot mở phiên mới cho tập sản phẩm mới. |

## 5. Thiết kế hệ thống đề xuất

| Thành phần | Trách nhiệm |
| --- | --- |
| Telegram Bot | Nhận mã, link và câu hỏi. Gắn lượt với người gửi trong chat. Hiển thị xác nhận sản phẩm, câu hỏi làm rõ, bảng so sánh ngắn và trích dẫn. |
| API tư vấn | Đối chiếu tham chiếu với catalog, mở phiên, kiểm tra chủ phiên và tiếp nhận các lượt hỏi đáp. |
| Điều phối hội thoại | Đọc tập sản phẩm và tiêu chí đã xác nhận, nhận diện câu hỏi cần trả lời, chọn dữ kiện cần tra và xác định có cần làm rõ hay không. |
| Lớp dữ liệu sản phẩm | Cung cấp thông tin theo `product_id` và lưu nguồn của từng dữ kiện. |
| Sinh và xác minh câu trả lời | Mô hình ngôn ngữ có thể hỗ trợ hiểu câu hỏi và soạn nháp. Backend đối chiếu các nhận định với dữ kiện của đúng sản phẩm trước khi trả lời. |
| Kho phiên | Lưu sản phẩm đã chọn, tiêu chí, lượt hội thoại, trường đang chờ và trích dẫn. |

V3 có thể dùng lại bot Python, FastAPI, PostgreSQL và LLM Gateway hiện có. Tra cứu sản phẩm và dữ kiện trong phiên bắt đầu từ mã sản phẩm đã xác nhận. Bộ kiểm thử tích hợp cần có thể thay mô hình bằng phản hồi định sẵn để kiểm tra độc lập các quy tắc của backend. [Thành phần hiện có](../../README.md)

### Hợp đồng giữa bot và API

- **Mở phiên.** Bot gửi mã hoặc link cùng định danh người gửi trong cuộc trò chuyện. API so khớp theo `product_id`, `pid` hoặc URL đã lưu và trả lại `session_id` cùng tên, mã của các sản phẩm đã xác nhận. Link trong tin nhắn được dùng để tra bản ghi trong catalog.
- **Xử lý lượt hỏi đáp.** Bot gửi `session_id`, `request_key` và nội dung tin nhắn trong ngữ cảnh định danh người gửi. API kiểm tra quyền truy cập và thời hạn phiên. Mỗi lượt tư vấn có một kết quả trong ba trạng thái `answered`, `needs_clarification` và `insufficient_evidence`.
- **Xử lý gửi lại.** `request_key` được dẫn xuất từ mã tin nhắn Telegram. Khi nhận lại cùng yêu cầu trong phiên, API dùng lại lượt đã lưu. Nếu cùng khóa đi kèm nội dung khác, API báo xung đột và giữ trạng thái đã xác nhận.

Luồng chi tiết được mô tả trong [Use Case Diagram](use-case.md), [Activity Diagram](activity.md), [Sequence Diagram](sequence.md) và [Data Flow Diagram](data-flow.md).

## 6. Mô hình dữ liệu và căn cứ tư vấn

V3 dùng lại `public.products` làm catalog gốc. Giá dùng trong tư vấn là giá ghi nhận trong catalog của cửa hàng. Dữ liệu giá, thông số và phiên bản tài liệu cần giữ được thời điểm hoặc nguồn tương ứng để người đọc hiểu điều kiện của kết luận. [Schema catalog](../../database/migrations/001_create_product_knowledge_base.sql)

| Nhóm bảng | Vai trò |
| --- | --- |
| `products` | Bản ghi sản phẩm hiện có, định danh bằng `product_id`. |
| `evidence_sources`, `product_facts` | Lưu từng dữ kiện theo sản phẩm, nguồn, phiên bản nguồn và vị trí trích dẫn. Dữ kiện có thể đến từ trường catalog hoặc tài liệu đã duyệt. |
| `advice_sessions`, `advice_session_products` | Gắn người gửi với phiên và lưu danh sách sản phẩm đã xác nhận theo thứ tự. |
| `advice_turns`, `advice_session_criteria` | Lưu tin nhắn, phản hồi, trạng thái lượt, câu hỏi đang chờ và giá trị hiện hành của từng tiêu chí. |
| `advice_citations` | Liên kết nhận định trong phản hồi với dữ kiện đã dùng, để truy được nguồn sau khi trả lời. |

Một dữ kiện có thể là **loại sản phẩm**, đặc tính kỹ thuật hoặc thông tin tương thích. Khi dữ liệu gốc có cây danh mục, có thể đưa nhánh cụ thể vào nguồn chứng cứ. Khi mức chi tiết chỉ xuất hiện trong một trường như `Type` hoặc trong tài liệu, lưu vị trí đó để truy lại. Đối chiếu tương thích cần bằng chứng cho đúng mẫu và biến thể liên quan. Các trích dẫn trong một lượt phải thuộc tập sản phẩm của phiên.

Xem [ERD khái niệm](erd-conceptual.md) để hiểu thực thể nghiệp vụ và [ERD logic](erd-logical.md) để xem khóa, quan hệ và bảng đề xuất.

## 7. Kiểm thử và tiêu chí nghiệm thu

Kiểm thử được thực hiện ở ba mức. Kiểm thử đơn vị xác nhận ánh xạ mã hoặc link, tiêu chí và kiểm tra nguồn. Kiểm thử tích hợp qua API kiểm tra trạng thái phiên, trích dẫn và xử lý gửi lại. Kiểm thử Telegram xác nhận luồng nhiều lượt với người dùng thật hoặc phiên thử được kiểm soát. Tin nhắn, tên ca và kỳ vọng kiểm thử dùng tiếng Anh.

| Test scenario | Telegram input or event | Expected behavior |
| --- | --- | --- |
| Exact product link | `I'd like advice about this product: <catalog product URL>.` | Open a session for the exact catalog product and confirm its model. |
| Unresolved reference | `Compare <valid product ID> and <unknown product ID>.` | Identify the unresolved item and ask for a clearer reference before opening a comparison session. |
| Missing compatibility detail | `Will this charger work with my camera battery?` | Ask for the battery model and keep the selected charger. |
| Compatibility without supporting evidence | `The battery model is NP-FW50.` | State that compatibility is unverified when the approved sources do not confirm the exact pair. |
| Verified compatibility | `Does this charger support <battery model>?` | In a fixture with an approved source for the exact pair, give the supported conclusion and cite that source. |
| Evidence-based comparison | `Which of these two keyboards is better for a quiet office?` | Apply the same noise-related criteria and show which facts are available for each model. |
| New purchase criterion | `Keep it under 1,500 INR.` | Apply the budget to the selected products and keep the other criteria. |
| Product selection change | `Now compare <product C> and <product D>.` | Start a new session for the confirmed selection. |
| Duplicate Telegram message | Deliver the same message twice. | Reuse the stored turn and reply without duplicating the state update. |

**Điều kiện nghiệm thu luồng chung.** Mỗi nhóm catalog có mẫu kiểm thử nhận diện theo mã hoặc link và hỏi tiếp trong cùng phiên. Kết quả phải giữ đúng sản phẩm và tiêu chí, kể cả khi dữ liệu chưa đủ để tư vấn sâu.

**Điều kiện nghiệm thu tư vấn chuyên sâu.** Trên các mẫu có bằng chứng đối chiếu, câu trả lời phải trích nguồn của đúng sản phẩm. Các ca thiếu dữ liệu phải thể hiện được thông tin nào chưa xác minh. Các ca hỏi làm rõ phải chứng minh rằng câu trả lời của khách được dùng ở lượt tiếp theo. Giữ một tập câu tiếng Anh riêng để nghiệm thu sau khi hoàn thành chỉnh sửa.

Báo cáo nghiệm thu ghi số ca đạt trên tổng số ca theo nhóm và tình huống. Các mục cần đo gồm nhận diện đúng mẫu, giữ đúng ngữ cảnh, hỏi đúng thông tin còn thiếu và tỷ lệ trích dẫn thực sự hỗ trợ nhận định. Ghi riêng lỗi do dữ liệu thiếu để xác định sản phẩm hoặc nhóm nào cần bổ sung nguồn.

## 8. Lộ trình triển khai đề xuất

| Giai đoạn | Kết quả cần có |
| --- | --- |
| 1. Khảo sát dữ liệu | Kiểm tra độ phủ mã, URL, thông số và tài liệu. Chọn mẫu có đủ dữ kiện cho tư vấn chi tiết và mẫu thiếu dữ kiện để kiểm thử. |
| 2. Mở phiên qua Telegram | Nhận mã hoặc link, xác nhận đúng sản phẩm, cách ly phiên theo người gửi và xử lý tin nhắn gửi lại. |
| 3. Tư vấn một sản phẩm | Tra dữ kiện theo sản phẩm, hỏi làm rõ qua nhiều lượt và trả lời có trích dẫn. |
| 4. So sánh sản phẩm | Đối chiếu các mẫu trên cùng tiêu chí, giữ các cập nhật trong phiên và trình bày phần còn thiếu. |
| 5. Nghiệm thu | Chạy kiểm thử luồng chung trên 16 nhóm, kiểm thử tư vấn sâu trên các mẫu có tài liệu và ghi lại kết quả từ Telegram. |

## 9. Rủi ro và cách xử lý

| Rủi ro | Cách xử lý đề xuất |
| --- | --- |
| Hai biến thể có tên hoặc link gần giống nhau | Xác nhận bằng mã catalog và tên model. Hỏi lại tham chiếu trước khi ghi lựa chọn vào phiên nếu kết quả còn nhập nhằng. |
| Catalog thiếu thông số ảnh hưởng đến quyết định mua | Đo độ phủ theo nhóm và tiêu chí. Bổ sung nguồn cửa hàng đã duyệt cho các mẫu cần tư vấn sâu. |
| Dữ kiện cũ hoặc mâu thuẫn giữa các nguồn | Lưu phiên bản, thời điểm ghi nhận và vị trí thông tin. Nêu mâu thuẫn khi chưa đủ cơ sở chọn một giá trị. |
| Mô hình suy diễn tính năng hoặc tương thích | Yêu cầu căn cứ theo đúng `product_id`, kiểm tra trích dẫn trước khi trả lời và giới hạn kết luận ở mức dữ kiện hỗ trợ. |
| Lượt hỏi tiếp dùng nhầm sản phẩm hoặc phiên | Gắn phiên với người gửi trong chat, giữ tập sản phẩm đã xác nhận và kiểm thử cách ly phiên. |

Tài liệu tổng quan, sơ đồ và ví dụ hội thoại được tập hợp tại [ShopAssist V3](README.md).
