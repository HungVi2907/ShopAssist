# ShopAssist V2 — Kế hoạch triển khai LangGraph và hội thoại nhiều lượt

## Mục tiêu nghiệm thu

Người dùng gửi **“Tìm đồ thể thao dưới 2.000 INR”**. Bot hỏi một câu về loại sản phẩm. Người dùng chỉ cần trả lời **“giày nam”**. ShopAssist tìm giày thể thao nam trong `Footwear` với điều kiện **`price < 2000 INR`**. Hai lượt dùng chung một phiên. Kết quả dựa trên sản phẩm và dẫn chứng trong catalog.

LangGraph điều phối các dịch vụ ShopAssist bên trong FastAPI. Ollama qua Gateway đề xuất thông tin cần cập nhật. Python xác minh căn cứ, hợp nhất điều kiện và chọn nhánh. Mỗi tin nhắn mới chạy graph một lần đến `END`. Khi cần hỏi lại, backend lưu trạng thái, trả phản hồi rồi đợi tin nhắn tiếp theo từ client. Tích hợp LangChain có thể thực hiện khi nhiều luồng thực sự cần chia sẻ một giao diện công cụ. [Kiến trúc V1](../v1/architecture.md) · [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api)

## Thứ tự bàn giao

| Mốc | Stage | Kết quả cần có trước khi chuyển mốc |
| --- | --- | --- |
| V2.1 | 01–02 | V1 và LangGraph cho kết quả tương đương trên bộ hồi quy một lượt. V1 vẫn là cấu hình mặc định. |
| V2.2 | 03–07 | Hội thoại chính chạy qua API với checkpoint RAM và Ollama thật. Quy tắc hỏi lại, đổi chủ đề và retry có test. |
| V2.3 | 08–09 | PostgreSQL giữ được context qua restart backend. Telegram xử lý đúng câu trả lời ngắn, thứ tự tin nhắn và `/reset`. |
| V2.4 | 10–11 | Có kết quả nghiệm thu API và Telegram. Chuyển mặc định sang V2 sau khi kiểm chứng đường quay lại V1. |

Mỗi stage dưới đây có phần việc và tiêu chí hoàn thành riêng. Tên cấu hình, trường bổ sung API và tên trạng thái nội bộ trong tài liệu là đề xuất triển khai.

## Luồng xử lý và trạng thái

```mermaid
flowchart TD
    A[FastAPI nhận tin nhắn] --> B{Lượt đã hoàn tất?}
    B -->|Có| R[Trả phản hồi đã lưu]
    B -->|Lượt mới| C[Đọc yêu cầu đang xử lý]
    C --> V{Đầu vào hợp lệ?}
    V -->|Có| D[Ollama đề xuất cập nhật qua Gateway]
    V -->|Bị từ chối| I
    D --> E[Python xác minh và chọn nhánh]
    E -->|Đủ thông tin| F[Biểu diễn sở thích, tìm catalog, xếp hạng]
    E -->|Còn lượt hỏi| G[Tạo một câu hỏi]
    E -->|Đã dùng hai câu hỏi| H[Báo đang chờ người dùng bổ sung]
    E -->|Đầu vào hoặc điều kiện bị từ chối| I[Dựng phản hồi theo trạng thái nghiệp vụ]
    F -->|Có ứng viên hợp lệ| J[Dựng phản hồi có dẫn chứng]
    F -->|Catalog rỗng hoặc có lỗi| I
    G --> K[Lưu trạng thái và phản hồi của lượt]
    H --> K
    I --> K
    J --> K
    K --> L[END và trả phản hồi cho FastAPI]
```

| Nhóm dữ liệu | Nội dung dự kiến |
| --- | --- |
| Phiên và yêu cầu | `session_id` dùng làm `thread_id`. Mỗi yêu cầu mua sắm có ID riêng trong cùng phiên. Lưu thời điểm cập nhật để áp dụng TTL phiên. |
| Trường đã xác nhận | Loại sản phẩm, danh mục, mục đích, đối tượng, thương hiệu, giới hạn giá và sở thích. Một giới hạn giá lưu giá trị, đơn vị và toán tử cùng nhau. |
| Căn cứ | Mỗi trường có lượt nguồn và đoạn văn bản hoặc tham chiếu xác minh được. Giá trị thay đổi có căn cứ mới. Các trường khác giữ căn cứ cũ. |
| Làm rõ | Trạng thái `clarifying`, `ready_to_search` hoặc `waiting_for_input`. Lưu trường đang hỏi, câu hỏi và số câu đã phát cho yêu cầu hiện tại. |
| Lượt đã xử lý | Khóa `(session_id, turn_id)`, dấu vết để phát hiện dùng lại khóa với payload khác, và kết quả đã hoàn tất trong thời hạn phiên. |

Lịch sử chat hiện tại có thể tiếp tục phục vụ ghi nhận lượt. Checkpoint là nguồn để đọc yêu cầu mua sắm đang xử lý. Các dịch vụ, kết nối DB, deadline của request và dữ liệu trung gian nặng đi theo từng lần chạy. Kiểm tra các dữ liệu đưa vào checkpoint có thể tuần tự hóa và có vòng đời phù hợp trước khi đổi sang PostgreSQL. [Session hiện tại](../../src/shopassist/api/session.py) · [LangGraph persistence](https://docs.langchain.com/oss/python/langgraph/persistence)

## V2.1 — Chuyển pipeline sang LangGraph

### Stage 01 · Chốt bộ hồi quy một lượt

1. Chọn fixture cố định và ghi kỳ vọng theo từng ca gồm trạng thái HTTP khi có lỗi giao vận, trạng thái nghiệp vụ, bộ lọc đã áp dụng, thứ tự ID sản phẩm và bước kết thúc. Cố định `top_k`, cấu hình reranking và đầu ra mô hình khi so sánh hai luồng.
2. Bao phủ tìm kiếm thành công, thiếu thông tin ảnh hưởng đến tìm kiếm, điều kiện giá mơ hồ, tiền tệ không được hỗ trợ, catalog rỗng, lỗi retrieval, fallback khi sinh phản hồi và deadline trả `504`. Kiểm tra cả `POST /api/v1/recommend` và alias `/recommend`.
3. Giữ `già thể thao nam` và `laptop sleeve` thành hai ca độc lập. Ca thứ nhất quan sát việc sửa lỗi gõ và việc gọi retrieval. Ca thứ hai đặt sleeve và ba lô cạnh nhau trong fixture để kiểm tra sản phẩm giữ lại.

**Hoàn thành khi** bộ hồi quy chạy với dịch vụ giả lập và ghi được kỳ vọng rõ cho từng ca. Đánh dấu các lỗi V1 phát hiện được để phân biệt chúng với sai khác phát sinh khi đổi bộ điều phối. [Kiểm thử orchestrator](../../tests/test_api_orchestrator.py) · [Kiểm thử API](../../tests/test_api_integration_mocked.py) · [Kiểm thử chuẩn hóa](../../tests/test_phase18_2.py) · [Kiểm thử laptop sleeve](../../tests/test_phase18_3.py)

### Stage 02 · Đưa pipeline hiện tại vào graph

1. Dùng `StateGraph` khai báo các node kiểm tra đầu vào, hiểu truy vấn qua Gateway, xác minh điều kiện, biểu diễn sở thích, hybrid retrieval, reranking và dựng phản hồi có dẫn chứng. Nối nhánh dừng sớm theo kết quả của từng bước.
2. Dùng lại các dịch vụ, hàm dựng phản hồi và hợp đồng đầu vào giữa các bước. Giữ deadline chung, xử lý lỗi Gateway và các đoạn chạy CPU ngoài event loop như luồng hiện tại. Khởi tạo graph và phụ thuộc dùng chung trong vòng đời FastAPI.
3. Thêm cấu hình đề xuất `API_ORCHESTRATION=legacy|langgraph`. Giai đoạn này mặc định `legacy`. Luồng `langgraph` chạy một lượt với cùng hợp đồng endpoint.

**Hoàn thành khi** hai cấu hình cho cùng trạng thái, bộ lọc và thứ tự ID sản phẩm trên fixture. Client gửi truy vấn thiếu `session_id` vẫn nhận phản hồi một lượt. Trace của graph cho biết node chạy và lý do dừng. [Orchestrator](../../src/shopassist/api/services/orchestrator.py) · [FastAPI lifespan](../../src/shopassist/api/main.py) · [Route](../../src/shopassist/api/routes/recommendations.py)

## V2.2 — Hội thoại nhiều lượt trong RAM

### Stage 03 · Lưu yêu cầu đang xử lý theo phiên

1. Định nghĩa schema trạng thái theo bảng trên. Tách dữ liệu yêu cầu giữa các lượt khỏi dữ liệu xử lý riêng của từng lần gọi. Đặt điểm đọc yêu cầu ở đầu graph và điểm ghi trạng thái đã xác nhận ở cuối lượt.
2. Dùng `InMemorySaver` khi client gửi `session_id`. Áp dụng cùng `API_SESSION_TTL_SECONDS` cho context và kết quả dùng để xử lý retry. Chọn luồng một lượt khi thiếu `session_id`.
3. Định nghĩa chuyển trạng thái khi mở yêu cầu, phát câu hỏi, sẵn sàng tìm kiếm và chờ bổ sung. Khi bắt đầu yêu cầu mới, tạo ID yêu cầu mới và khởi tạo lại câu hỏi cùng bộ đếm.

**Hoàn thành khi** test đọc lại được giá trị và căn cứ ở lượt sau, hai ID có context riêng và phiên hết hạn bắt đầu với trạng thái trống. [Cấu hình phiên](../../src/shopassist/api/config.py) · [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

### Stage 04 · Chạy ca hai lượt bằng đầu ra Ollama giả lập

1. Với `Tìm đồ thể thao dưới 2.000 INR`, dùng parser và bộ kiểm tra giá để xác nhận trần `2000 INR` với toán tử `<`. Lưu mục đích thể thao và đánh dấu loại sản phẩm là trường cần làm rõ. Phát một câu, ví dụ “Bạn muốn tìm loại đồ thể thao nào, chẳng hạn giày hay dụng cụ tập?”
2. Với `giày nam`, xác minh `giày` và `nam` từ lượt hai. Ánh xạ sang `Footwear`. Kết hợp mục đích thể thao từ lượt một để tạo truy vấn tìm kiếm tương ứng với giày thể thao nam, theo cách bộ kiểm tra hiện có nhận diện được, ví dụ `men's sports shoes`. Truyền `max_price=2000` và `max_inclusive=false` xuống bước lọc giá từ trạng thái đã hợp nhất.
3. Kiểm tra catalog nhận đúng bộ lọc và truy vấn. Fixture nên có giày thể thao nam giá `1.999 INR`, giày cùng loại đúng `2.000 INR`, giày thể thao nữ, giày nam dùng cho mục đích khác và dụng cụ thể thao giá thấp. Kiểm tra điều kiện trên cả nhánh dense và TF-IDF theo hợp đồng retrieval, rồi kiểm tra lại sản phẩm đầu ra.

**Hoàn thành khi** lượt đầu trả `CLARIFICATION_REQUIRED`, phát đúng một câu hỏi và số lượt gọi catalog là `0`. Lượt hai tìm đúng sản phẩm phù hợp và loại ứng viên sai loại, sai đối tượng hoặc chạm ngưỡng giá. Nguồn của `< 2000 INR` vẫn là lượt đầu. [Price adapter](../../src/shopassist/api/price_adapter.py) · [Kiểm tra loại sản phẩm](../../src/shopassist/retrieval/product_matching.py) · [Hybrid retrieval](../../src/shopassist/retrieval/hybrid.py)

### Stage 05 · Đọc đề xuất có cấu trúc qua Ollama Gateway

1. Định nghĩa đầu ra cho ba thao tác `supplement`, `revise` và `new_request`. Mỗi cập nhật mang trường, giá trị đề xuất và căn cứ từ lượt hiện tại. Cung cấp cho Ollama yêu cầu đã xác nhận, câu hỏi đang chờ và tin nhắn mới.
2. Đăng ký binding, profile và schema ID phù hợp với cơ chế Gateway. Trình nạp cấu hình native hiện liệt kê cố định schema ID và giới hạn token cho từng route. Thêm schema hội thoại và giới hạn tương ứng vào danh sách hợp lệ, rồi tạo route evidence khớp fingerprint, model digest và tùy chọn inference. Giữ profile hiện có cho hồi quy một lượt và quay lại V1.
3. Python kiểm tra schema, căn cứ và quy tắc của từng trường trước khi ghi state. Khi `tăng lên 3.000 INR` rõ ràng chỉ sửa giá trị của trần hiện tại, giữ toán tử cũ và ghi nguồn mới cho giá trị. Nếu người dùng chỉ định toán tử mới, xác minh từ chính lượt cập nhật. Nếu tin nhắn mở chủ đề rõ ràng, như `Thôi, tìm tai nghe`, khởi tạo yêu cầu mới với điều kiện có căn cứ trong lượt đó.
4. Bao phủ lỗi schema, timeout và đề xuất thiếu căn cứ. Giữ trạng thái đã xác nhận khi Gateway lỗi. Dùng các trạng thái lỗi hiện có cho trường hợp tương ứng. Số câu hỏi chỉ tăng khi backend phát một câu hỏi nghiệp vụ.

**Hoàn thành khi** ca stage 04 chạy được qua Gateway với Ollama thật, cả ba thao tác có test và đầu ra sai schema hoặc sai căn cứ giữ nguyên các trường đã xác nhận. [Query understanding](../../src/shopassist/llm/query_understanding.py) · [Schema bindings](../../src/shopassist/llm_gateway/experiment_factory.py) · [Cấu hình Gateway](../../src/shopassist/llm_gateway/config.py) · [Kiểm tra fingerprint](../../src/shopassist/llm_gateway/registry.py)

### Stage 06 · Chốt chính sách hỏi lại

1. Chọn hỏi khi thông tin thiếu làm thay đổi loại sản phẩm hoặc điều kiện lọc. Ví dụ hỏi loại sản phẩm khi `đồ thể thao` còn quá rộng. Thiếu thương hiệu thì tìm kiếm với các điều kiện đã có.
2. Python tạo tối đa một câu hỏi mỗi lượt và hai câu cho mỗi yêu cầu. Dùng trường đã hỏi và câu hỏi trước để quyết định câu thứ hai có thu hẹp lựa chọn hoặc giải quyết một điểm mơ hồ khác hay không. Một câu trả lời lặp và chưa bổ sung gì chỉ dẫn đến câu hỏi thứ hai nếu có câu hỏi cụ thể hơn phù hợp với yêu cầu.
3. Khi đã hỏi hai lần mà thông tin vẫn thiếu, lưu `waiting_for_input`. Đề xuất duy trì trạng thái API `CLARIFICATION_REQUIRED` và thêm dữ liệu tùy chọn để client phân biệt `ask` với `waiting_for_input`. Ở chế độ chờ, `question` để trống và `overview` cho biết thông tin cần bổ sung. Nếu người dùng bổ sung đủ trong TTL, chuyển sang tìm kiếm ngay.
4. Khi điều kiện hợp lệ nhưng catalog thiếu sản phẩm, trả `NO_RESULTS`. Giữ yêu cầu trong phiên để người dùng có thể chỉnh điều kiện đã xác nhận ở lượt tiếp theo.

**Hoàn thành khi** test bao phủ câu hỏi thứ nhất, câu thứ hai cụ thể hơn hoặc hỏi trường khác, giới hạn hai câu, bổ sung muộn, thiếu thương hiệu và catalog rỗng. Response ở trạng thái chờ có bộ đếm `2` và số câu hỏi mới là `0`. [Schema API](../../src/shopassist/api/schemas.py) · [Formatter Telegram hiện tại](../../src/shopassist/bot/formatters/products.py)

### Stage 07 · Xử lý retry, timeout và thứ tự lượt

1. Thêm `turn_id` tùy chọn cho client có `session_id`. Schema nhận trường này ở cả hai chế độ cấu hình để bot có thể gửi cùng một payload khi backend chuyển về V1. Client dùng cùng ID khi retry cùng payload. `request_id` tiếp tục dùng để theo dõi mỗi HTTP request. Khi nhận lại `(session_id, turn_id)` đã hoàn tất trong V2, trả cùng kết quả nghiệp vụ và giữ tracing phù hợp cho lần gọi HTTP hiện tại. Nếu ID được dùng lại với payload khác, trả lỗi hợp đồng rõ ràng.
2. Xử lý lần lượt các lượt được tiếp nhận trong cùng phiên. Bảo vệ toàn bộ đoạn kiểm tra trùng, đọc trạng thái, chạy graph, lưu trạng thái và ghi kết quả. Các phiên khác vẫn có thể chạy đồng thời.
3. Ghi phản hồi hoàn tất và số câu đã phát như cùng một lần cập nhật logic. Chỉ trả phản hồi sau khi dữ liệu cần cho retry đã được ghi. Với lỗi giữa chừng, dùng trạng thái đã hoàn tất gần nhất làm điểm khôi phục và kiểm tra việc xử lý lại trong giới hạn deadline. Bao phủ retry đến khi lượt gốc đang chạy, sau khi client mất phản hồi và sau khi một lượt sau đó đã hoàn tất.

**Hoàn thành khi** cùng một `turn_id` hoàn tất chỉ tăng bộ đếm một lần. Hai tin nhắn có nội dung giống nhau nhưng ID khác nhau vẫn được xét như hai lượt. Một lỗi giữa chừng giữ được trạng thái đã hoàn tất gần nhất. Tin nhắn thứ hai trong cùng phiên đọc được cập nhật từ tin thứ nhất.

## V2.3 — PostgreSQL và Telegram

### Stage 08 · Chuyển checkpoint sang PostgreSQL

1. Thêm tùy chọn chọn checkpointer RAM hoặc PostgreSQL. Dùng `AsyncPostgresSaver` trong vòng đời FastAPI, có bước thiết lập schema riêng và kiểm tra kết nối khi khởi động chế độ PostgreSQL. Chạy kiểm thử trên database dành cho test.
2. Giữ dữ liệu nhận diện lượt và phản hồi cần cho retry qua restart. Áp dụng TTL khi đọc và dọn checkpoint cùng dữ liệu retry đã hết hạn. Kiểm tra khôi phục trạng thái hoàn tất trước khi có lượt lỗi.
3. Nếu cấu hình chạy nhiều worker, chuyển cơ chế bảo vệ theo phiên sang cơ chế dùng chung và kiểm thử thứ tự giữa worker. Tiêu chí thứ tự của API dựa trên thứ tự lượt được backend tiếp nhận cho phiên. Kiểm tra bảo vệ theo phiên trong cả tình huống hai request trùng đến đồng thời.

**Hoàn thành khi** gửi lượt đầu, restart backend, rồi dùng cùng `session_id` gửi `giày nam` vẫn tìm đúng với `< 2000 INR`. Retry sau restart trả cùng kết quả nghiệp vụ. Hai phiên chạy xen kẽ giữ đúng context riêng. [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers) · [Vòng đời FastAPI](../../src/shopassist/api/main.py)

### Stage 09 · Tích hợp Telegram

1. Dùng `BotSessionManager` để lấy phiên và khóa hiện có theo chat. Gửi `turn_id` ổn định của tin nhắn qua HTTP client sau khi triển khai schema API ở stage 07. Giữ thứ tự Telegram nhận được cho từng chat, kể cả khi `/reset` đến sát một tin nhắn thường.
2. Đưa `/reset` vào cùng luồng tuần tự theo chat. Sau khi xoay `session_id`, tin tiếp theo bắt đầu phiên mới. Nếu yêu cầu vận hành bao gồm restart bot, lưu bền ánh xạ chat → phiên và việc xoay phiên.
3. Hiển thị câu hỏi backend gửi ở chế độ `ask`. Ở chế độ chờ, chỉ hiển thị thông báo cần bổ sung. Tiếp tục dựng thẻ sản phẩm từ `SUCCESS` và `DETERMINISTIC_FALLBACK` khi phản hồi có sản phẩm.

**Hoàn thành khi** ca chính chạy trên Telegram bằng đúng hai tin nhắn. Hai chat có thể trả lời xen kẽ mà vẫn nhận đúng kết quả của mình. `/reset` giữa hai tin chuyển tin sau sang session mới. Nếu bật lưu ánh xạ, restart bot giữa hai lượt vẫn giữ phiên. [Session manager](../../src/shopassist/bot/session.py) · [Handler tin nhắn](../../src/shopassist/bot/handlers/messages.py) · [Lệnh `/reset`](../../src/shopassist/bot/handlers/commands.py) · [HTTP client](../../src/shopassist/bot/clients/recommendation.py)

## V2.4 — Chạy thử và chuyển mặc định

### Stage 10 · Chạy nghiệm thu qua API rồi Telegram

1. Chạy hồi quy cố định sau đó chạy API với Ollama và catalog thật. Dùng phiên mới cho từng kịch bản độc lập. Chạy Telegram sau khi ca chính và các ca chuyển trạng thái đạt qua API.
2. Ghi nhánh đã đi, lý do chọn nhánh, trường đang hỏi, số câu đã phát, nhánh retry và độ trễ theo bước. Dùng ID tương quan trong log để nối các bước của cùng lượt. Ghi riêng thời gian chờ xử lý tuần tự và thời gian chạy graph khi cần phân tích độ trễ.
3. Ghi ba kết quả riêng cho mỗi lượt. **Hiểu yêu cầu** được xác nhận khi Python đã xác minh đủ điều kiện để tìm. **Tìm được sản phẩm** được xác nhận khi còn ứng viên hợp lệ sau lọc và xếp hạng. **Sinh được giải thích** ghi rõ `grounded_generation`, `deterministic_fallback`, lỗi hoặc chưa chạy. Các lượt dừng trước khi tìm để giá trị bước sau là `chưa chạy`.
4. Ghi cấu hình, dữ liệu dùng để chạy, trạng thái, bộ lọc áp dụng và thứ tự ID sản phẩm. Dùng fixture để xác minh biên giá đúng `2.000 INR` kể cả khi catalog thật thiếu sản phẩm đúng giá đó.

**Hoàn thành khi** bảng ca nghiệm thu bên dưới có kết quả kiểm chứng, gồm ca chính qua cả API và Telegram. Nếu xuất hiện `DETERMINISTIC_FALLBACK`, kết quả vẫn chỉ rõ phần hiểu yêu cầu, tìm sản phẩm và kiểu giải thích thực tế. [Kiểm thử API thật](../../tests/test_api_real_smoke.py) · [Kiểm thử Telegram giả lập](../../tests/test_bot_integration_mocked.py) · [Công cụ kiểm tra Telegram hiện có](../../scripts/validate_phase18_7_telegram.py)

### Stage 11 · Bật V2 mặc định và kiểm chứng đường quay lại V1

1. Đổi mặc định sang `langgraph` sau khi các ca bắt buộc qua API và Telegram đạt. Ghi lại cấu hình saver dùng trong môi trường chạy thử.
2. Kiểm thử cấu hình `legacy` và `langgraph` trên cùng endpoint. Ở `legacy`, kiểm tra lại client một lượt và hợp đồng response. Ở `langgraph`, chạy lại ca chính và một lần restart backend với PostgreSQL.
3. Ghi thao tác đổi cấu hình và khởi động lại backend. Trong đợt chạy thử, giữ luồng V1 để khôi phục nếu phát hiện sai bộ lọc, sai sản phẩm, mất context hay mất khả năng phục vụ truy vấn một lượt.

**Hoàn thành khi** cấu hình mặc định phục vụ V2, thao tác chuyển về V1 đã được chạy thử, và một lượt kiểm tra sau khi bật lại V2 vẫn hoàn tất đúng qua API.

## Bảng ca nghiệm thu

| Ca | Thao tác | Kết quả cần quan sát |
| --- | --- | --- |
| Hai lượt chính | `Tìm đồ thể thao dưới 2.000 INR` → `giày nam` | Một câu hỏi về loại sản phẩm. Lượt sau lọc `Footwear`, giày thể thao nam, `price < 2000 INR`. Sản phẩm giá đúng `2000` bị loại. |
| Sửa ngân sách | Sau ca chính, gửi `tăng lên 3.000 INR` | Cùng yêu cầu, trần thành `< 3000 INR`, giữ loại sản phẩm và đối tượng. |
| Đổi chủ đề | Đang hỏi về đồ thể thao, gửi `Thôi, tìm tai nghe` | ID yêu cầu và bộ đếm mới. Ngân sách từ yêu cầu cũ vắng mặt trong bộ lọc tai nghe. |
| Thiếu thương hiệu | Gửi yêu cầu có loại sản phẩm và điều kiện giá rõ ràng | Đi thẳng tới tìm kiếm với bộ lọc có căn cứ. |
| Catalog rỗng | Gửi yêu cầu hợp lệ nhưng fixture thiếu sản phẩm khớp | `NO_RESULTS`, danh sách rỗng, số câu hỏi mới bằng `0`. |
| Hết lượt hỏi | Đưa lần lượt câu trả lời còn mơ hồ cho hai câu hỏi | Trạng thái chờ, bộ đếm bằng `2`. Khi gửi thông tin đủ, tìm ngay trong cùng yêu cầu. |
| Retry | Gửi lại cùng phiên, `turn_id` và payload | Cùng phản hồi nghiệp vụ, tính một lần. Kiểm tra cả retry sau restart với PostgreSQL. |
| Tin ngắn lặp | Gửi lại cùng nội dung với `turn_id` mới | Lượt mới được đánh giá theo context hiện tại. Bộ đếm chỉ tăng nếu phát một câu hỏi hợp lệ. |
| Thứ tự và cách ly | Xen kẽ hai chat và gửi hai tin đến sát nhau trong một chat | Mỗi chat giữ đúng trạng thái của mình. Lượt thứ hai trong cùng chat đọc cập nhật của lượt đầu. |
| Reset hoặc hết hạn | `/reset` giữa hai tin Telegram. Với API, kiểm tra TTL bằng đồng hồ kiểm thử. | Tin tiếp theo sau reset dùng phiên mới. Phiên hết TTL bắt đầu với context trống. |
| Lỗi gõ tiếng Việt | `già thể thao nam` | Sửa thành yêu cầu giày thể thao nam và gọi tìm kiếm ngay. |
| Phụ kiện laptop | `laptop sleeve` | Chỉ giữ sản phẩm dạng sleeve trong fixture, loại ba lô. |
| Fallback khi sinh phản hồi | Giả lập lỗi sinh giải thích sau khi có ứng viên hợp lệ | `DETERMINISTIC_FALLBACK` theo hợp đồng hiện tại. Trace ghi đã hiểu yêu cầu, tìm được sản phẩm và đã dùng giải thích fallback. |
| Tương thích một lượt | Gửi request thiếu `session_id` qua cả hai cấu hình | Endpoint, trạng thái, bộ lọc và thứ tự kết quả khớp trên fixture hồi quy. |
