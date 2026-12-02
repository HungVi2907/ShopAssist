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

**Baseline V1 đã chốt.** Fixture cố định `top_k=2` và `RRF`, giả lập đầu ra Q1S/R3 ở Gateway, vector truy vấn và dữ liệu catalog. API gọi orchestrator và các dịch vụ Python thật. Cả hai endpoint chạy cùng ma trận truy vấn một lượt. Giá trị bộ lọc giá được kiểm tra ở SQL sinh ra và ứng viên lexical được kiểm tra qua kết quả thực tế của pipeline. [Bộ hồi quy Stage 01](../../tests/test_v2_single_turn_baseline.py)

| Ca | Kết quả V1 cần đối chiếu ở Stage 02 |
| --- | --- |
| `Puma running shoes under 2000 INR` | `SUCCESS`, bộ lọc `< 2000`, thứ tự `puma-z`, `puma-a`. |
| `Puma running shoes up to 2000 INR` | `SUCCESS`, bộ lọc `<= 2000`, thứ tự `puma-z`, `puma-boundary`. |
| `Tìm đồ thể thao dưới 2.000 INR` | `CLARIFICATION_REQUIRED` ở bước hiểu truy vấn, số lần tìm catalog bằng `0`. |
| `running shoes around 2000 INR` | `CLARIFICATION_REQUIRED` ở bước hiểu truy vấn vì ngân sách mơ hồ. |
| `running shoes under 500 USD` | Luồng Q1S native trả `CLARIFICATION_REQUIRED` trước bước kiểm tra tiền tệ trong orchestrator. |
| `Nike running shoes under 1000 INR` | `NO_RESULTS` ở retrieval sau khi áp dụng danh mục, thương hiệu và `< 1000`. |
| Catalog lỗi | `RETRIEVAL_FAILURE`, dừng ở retrieval. |
| Lỗi sinh phản hồi | `DETERMINISTIC_FALLBACK` với thứ tự `puma-z`, `puma-a` và dẫn chứng catalog. |
| Hết deadline chung ở Gateway | HTTP `504` với payload `Gateway Timeout`. |
| `già thể thao nam` | Chuẩn hóa thành `giày thể thao nam` trước Q1S, tìm thẳng và trả `nike-men`, `puma-boundary`. |
| `laptop sleeve` | Catalog xếp ba lô lên trước sleeve. Kết quả cuối chỉ có `sleeve`. |

**Lỗi phát hiện trong V1.** Parser đọc `2.000 INR` thành `2.0 INR`. Stage 04 đã sửa lỗi và chuyển ca `xfail` thành kiểm thử bắt buộc. `applied_constraints` của V1 thiếu toán tử và giá trị trần, nên baseline xác minh giá ở biên retrieval. [Parser ngân sách](../../src/shopassist/llm/constraints.py) · [Hybrid retrieval](../../src/shopassist/retrieval/hybrid.py)

```powershell
python -m pytest -q -rx tests/test_v2_single_turn_baseline.py
```

Đợt chạy Stage 01 có 22 kiểm thử baseline đạt và 1 `xfail`. Khi chạy cùng bộ hồi quy offline Phase 18.7, tổng cộng có 830 ca đạt, 1 `xfail` và 1 cảnh báo `AsyncMock` đã có trong kiểm thử orchestrator.

### Stage 02 · Đưa pipeline hiện tại vào graph

1. Dùng `StateGraph` khai báo các node kiểm tra đầu vào, hiểu truy vấn qua Gateway, xác minh điều kiện, biểu diễn sở thích, hybrid retrieval, reranking và dựng phản hồi có dẫn chứng. Nối nhánh dừng sớm theo kết quả của từng bước.
2. Dùng lại các dịch vụ, hàm dựng phản hồi và hợp đồng đầu vào giữa các bước. Giữ deadline chung, xử lý lỗi Gateway và các đoạn chạy CPU ngoài event loop như luồng hiện tại. Khởi tạo graph và phụ thuộc dùng chung trong vòng đời FastAPI.
3. Thêm cấu hình đề xuất `API_ORCHESTRATION=legacy|langgraph`. Giai đoạn này mặc định `legacy`. Luồng `langgraph` chạy một lượt với cùng hợp đồng endpoint.

**Hoàn thành khi** hai cấu hình cho cùng trạng thái, bộ lọc và thứ tự ID sản phẩm trên fixture. Client gửi truy vấn thiếu `session_id` vẫn nhận phản hồi một lượt. Trace của graph cho biết node chạy và lý do dừng. [Orchestrator](../../src/shopassist/api/services/orchestrator.py) · [FastAPI lifespan](../../src/shopassist/api/main.py) · [Route](../../src/shopassist/api/routes/recommendations.py)

**Đã triển khai.** Hai chế độ dùng chung các hàm xử lý và dựng phản hồi. FastAPI biên dịch graph khi khởi động ở chế độ `langgraph`. Mỗi lần gọi có trạng thái riêng. Các nhánh dừng sớm đi tới node `build_response`, ví dụ `node=validate_constraints next=build_response reason=CLARIFICATION_REQUIRED` ở mức `DEBUG`. [Graph điều phối](../../src/shopassist/api/services/recommendation_graph.py)

Chạy thử từ PowerShell với môi trường Python của dự án.

```powershell
python -m pip install -e .
$env:API_ORCHESTRATION = "langgraph"
$env:API_LOG_LEVEL = "DEBUG"
python -m shopassist.api.main
```

Để quay lại V1, đặt `API_ORCHESTRATION=legacy` và khởi động lại backend. Bộ hồi quy offline chạy 11 ca trên hai endpoint và hai chế độ, tổng cộng 44 lượt đối chiếu. Kiểm thử bổ sung xác nhận graph dùng chung xử lý hai request đồng thời với trạng thái riêng. Kết quả toàn bộ đợt chạy có 855 ca đạt, 1 `xfail` cho lỗi `2.000 INR` và 1 cảnh báo `AsyncMock` đã có. [Bộ hồi quy đối chiếu](../../tests/test_v2_single_turn_baseline.py)

## V2.2 — Hội thoại nhiều lượt trong RAM

### Stage 03 · Lưu yêu cầu đang xử lý theo phiên

1. Định nghĩa schema trạng thái theo bảng trên. Tách dữ liệu yêu cầu giữa các lượt khỏi dữ liệu xử lý riêng của từng lần gọi. Đặt điểm đọc yêu cầu ở đầu graph và điểm ghi trạng thái đã xác nhận ở cuối lượt.
2. Dùng `InMemorySaver` khi client gửi `session_id`. Áp dụng cùng `API_SESSION_TTL_SECONDS` cho context và kết quả dùng để xử lý retry. Chọn luồng một lượt khi thiếu `session_id`.
3. Định nghĩa chuyển trạng thái khi mở yêu cầu, phát câu hỏi, sẵn sàng tìm kiếm và chờ bổ sung. Khi bắt đầu yêu cầu mới, tạo ID yêu cầu mới và khởi tạo lại câu hỏi cùng bộ đếm.

**Hoàn thành khi** test đọc lại được giá trị và căn cứ ở lượt sau, hai ID có context riêng và phiên hết hạn bắt đầu với trạng thái trống. [Cấu hình phiên](../../src/shopassist/api/config.py) · [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers)

**Đã triển khai.** Với `API_ORCHESTRATION=langgraph`, request có `session_id` dùng ID đó làm `thread_id` của `InMemorySaver`. Graph đọc yêu cầu ở `load_request` và ghi ở `save_request` sau khi dựng xong phản hồi. Checkpoint chỉ chứa yêu cầu đã xác nhận và căn cứ. Giá lưu cùng đơn vị, toán tử và lượt nguồn. Request thiếu `session_id` dùng graph một lượt. [Graph và TTL](../../src/shopassist/api/services/recommendation_graph.py) · [Schema yêu cầu](../../src/shopassist/api/services/shopping_request.py)

Ở mốc này, một truy vấn độc lập đã qua kiểm tra tạo ID yêu cầu mới. Lượt mơ hồ giữ yêu cầu đã lưu hoặc tạo bản nháp `clarifying` nếu phiên chưa có yêu cầu. Checkpoint hết hạn theo `API_SESSION_TTL_SECONDS` tính từ lần xử lý gần nhất và được dọn ở lần gọi graph kế tiếp. Việc ghép câu trả lời ngắn bắt đầu ở Stage 04. Chính sách phát và đếm câu hỏi thuộc Stage 06, còn kết quả phục vụ retry sẽ dùng TTL của phiên ở Stage 07.

Bộ hồi quy offline có 863 ca đạt, 1 `xfail` đã biết về `2.000 INR` và 1 cảnh báo `AsyncMock` có sẵn. Các ca mới xác minh đọc lại căn cứ, cách ly phiên, gia hạn TTL khi có lượt mới, gọi thiếu `session_id` và giữ checkpoint hoàn tất khi gặp HTTP `504`. [Kiểm thử checkpoint](../../tests/test_v2_single_turn_baseline.py)

### Stage 04 · Chạy ca hai lượt bằng đầu ra Ollama giả lập

1. Xử lý định dạng phân nhóm hàng nghìn tiếng Việt trong `2.000 INR` và chuyển ca `xfail` Stage 01 thành test phải đạt. Với `Tìm đồ thể thao dưới 2.000 INR`, dùng parser và bộ kiểm tra giá để xác nhận trần `2000 INR` với toán tử `<`. Lưu mục đích thể thao và đánh dấu loại sản phẩm là trường cần làm rõ. Phát một câu, ví dụ “Bạn muốn tìm loại đồ thể thao nào, chẳng hạn giày hay dụng cụ tập?”
2. Với `giày nam`, xác minh `giày` và `nam` từ lượt hai. Ánh xạ sang `Footwear`. Kết hợp mục đích thể thao từ lượt một để tạo truy vấn tìm kiếm tương ứng với giày thể thao nam, theo cách bộ kiểm tra hiện có nhận diện được, ví dụ `men's sports shoes`. Truyền `max_price=2000` và `max_inclusive=false` xuống bước lọc giá từ trạng thái đã hợp nhất.
3. Kiểm tra catalog nhận đúng bộ lọc và truy vấn. Fixture nên có giày thể thao nam giá `1.999 INR`, giày cùng loại đúng `2.000 INR`, giày thể thao nữ, giày nam dùng cho mục đích khác và dụng cụ thể thao giá thấp. Kiểm tra điều kiện trên cả nhánh dense và TF-IDF theo hợp đồng retrieval, rồi kiểm tra lại sản phẩm đầu ra.

**Hoàn thành khi** lượt đầu trả `CLARIFICATION_REQUIRED`, phát đúng một câu hỏi và số lượt gọi catalog là `0`. Lượt hai tìm đúng sản phẩm phù hợp và loại ứng viên sai loại, sai đối tượng hoặc chạm ngưỡng giá. Nguồn của `< 2000 INR` vẫn là lượt đầu. [Price adapter](../../src/shopassist/api/price_adapter.py) · [Kiểm tra loại sản phẩm](../../src/shopassist/retrieval/product_matching.py) · [Hybrid retrieval](../../src/shopassist/retrieval/hybrid.py)

**Đã triển khai và kiểm chứng qua API với Ollama giả lập.** Lượt đầu lưu mục đích thể thao và trần `< 2000 INR`, rồi hỏi loại sản phẩm. Khi cùng phiên gửi `giày nam`, Python xác minh loại sản phẩm và đối tượng từ lượt mới, giữ cùng ID yêu cầu và dùng `men's sports shoes` với danh mục `Footwear`. Retrieval nhận toán tử cùng giá trị trần từ checkpoint. Căn cứ của ngân sách và mục đích vẫn ở lượt đầu. [Ghép hai lượt](../../src/shopassist/api/services/shopping_followup.py)

Fixture kiểm tra SQL của dense retrieval dùng `discounted_price < :max_price` với `max_price=2000`. Nhánh TF-IDF loại giày giá đúng `2.000 INR` và dụng cụ thể thao. Reranking loại giày thể thao nữ và giày nam đi chơi, giữ giày thể thao nam giá `1.999 INR`. Ca độc lập ở phiên khác xác nhận chỉ phiên đang chờ loại sản phẩm mới dùng ngân sách đã lưu. [Kiểm thử hai lượt](../../tests/test_v2_single_turn_baseline.py)

Bộ hồi quy offline có 869 ca đạt và 1 cảnh báo `AsyncMock` có sẵn. Kiểm thử định dạng giá xác nhận dấu chấm phân nhóm trong cụm điều kiện tiếng Việt và giữ cách đọc số thập phân của các ca hồi quy.

### Stage 05 · Đọc đề xuất có cấu trúc qua Ollama Gateway

1. Định nghĩa đầu ra cho ba thao tác `supplement`, `revise` và `new_request`. Mỗi cập nhật mang trường, giá trị đề xuất và căn cứ từ lượt hiện tại. Cung cấp cho Ollama yêu cầu đã xác nhận, câu hỏi đang chờ và tin nhắn mới.
2. Đăng ký binding, profile và schema ID phù hợp với cơ chế Gateway. Trình nạp cấu hình native hiện liệt kê cố định schema ID và giới hạn token cho từng route. Thêm schema hội thoại và giới hạn tương ứng vào danh sách hợp lệ, rồi tạo route evidence khớp fingerprint, model digest và tùy chọn inference. Giữ profile hiện có cho hồi quy một lượt và quay lại V1.
3. Python kiểm tra schema, căn cứ và quy tắc của từng trường trước khi ghi state. Khi `tăng lên 3.000 INR` rõ ràng chỉ sửa giá trị của trần hiện tại, giữ toán tử cũ và ghi nguồn mới cho giá trị. Nếu người dùng chỉ định toán tử mới, xác minh từ chính lượt cập nhật. Nếu tin nhắn mở chủ đề rõ ràng, như `Thôi, tìm tai nghe`, khởi tạo yêu cầu mới với điều kiện có căn cứ trong lượt đó.
4. Bao phủ lỗi schema, timeout và đề xuất thiếu căn cứ. Giữ trạng thái đã xác nhận khi Gateway lỗi. Dùng các trạng thái lỗi hiện có cho trường hợp tương ứng. Số câu hỏi chỉ tăng khi backend phát một câu hỏi nghiệp vụ.

**Hoàn thành khi** ca stage 04 chạy được qua Gateway với Ollama thật, cả ba thao tác có test và đầu ra sai schema hoặc sai căn cứ giữ nguyên các trường đã xác nhận. [Query understanding](../../src/shopassist/llm/query_understanding.py) · [Schema bindings](../../src/shopassist/llm_gateway/experiment_factory.py) · [Cấu hình Gateway](../../src/shopassist/llm_gateway/config.py) · [Kiểm tra fingerprint](../../src/shopassist/llm_gateway/registry.py)

**Đã triển khai.** Profile `shopping_turn` dùng schema `v2.shopping-turn.v1` với runtime Ollama native. FastAPI dùng profile này khi cấu hình LangGraph, route đã bật và lượt có phiên đang xử lý hoặc bắt đầu ca đồ thể thao. Các truy vấn một lượt tiếp tục dùng profile `default`. [Schema đề xuất](../../src/shopassist/llm/shopping_turn.py) · [Mẫu cấu hình native](../../config/llm_gateway_ollama_experimental.yaml)

Python xác minh từng đề xuất dựa trên tin nhắn mới. Đề xuất chép lại dữ liệu từ lượt cũ bị loại. Lượt `giày nam` bổ sung loại sản phẩm và đối tượng. `tăng lên 3.000 INR` thay giá trị trần và giữ toán tử `<` cùng căn cứ của toán tử. Khi người dùng ghi rõ `tối đa`, Python xác minh và chuyển sang `<=`. `Thôi, tìm tai nghe` mở yêu cầu mới, giữ cụm `tai nghe` đã được xác minh khi xử lý một lượt. Đầu ra sai schema, sai giá, sai căn cứ hoặc timeout giữ nguyên checkpoint đã xác nhận. [Xác minh đề xuất](../../src/shopassist/api/services/shopping_followup.py)

Route mới cần evidence của đúng schema, model digest và tùy chọn inference. Lệnh dưới đây dùng cấu hình native đã có evidence còn hạn để tạo một cấu hình thử nghiệm riêng. Kết quả kiểm thử API sử dụng catalog fixture và Ollama cục bộ qua Gateway. [Tạo evidence Stage 05](../../scripts/validate_v2_shopping_turn.py) · [Kiểm thử Gateway](../../tests/test_v2_shopping_turn_gateway.py)

```powershell
$baseConfig = "path/to/verified/native/gateway.yaml"
python scripts/validate_v2_shopping_turn.py --base-config $baseConfig --out .deps/v2-stage05-verify
$env:SHOPASSIST_V2_LIVE_GATEWAY_CONFIG = ".deps/v2-stage05-verify/gateway.yaml"
python -m pytest -q -m live_api tests/test_v2_shopping_turn_gateway.py
```

Đợt chạy Stage 05 có 870 ca offline đạt và một cảnh báo `AsyncMock` có sẵn. Kiểm thử API qua Ollama thật xác nhận cả ba thao tác. Ca chính trả giày fixture giá `1.999 INR` với trần `< 2000 INR`. Lượt tăng ngân sách giữ trần `< 3000 INR`. Lượt đổi chủ đề tạo ID yêu cầu mới cho `tai nghe` và trả `NO_RESULTS` trên fixture giày. Telemetry ghi bảy lần gọi Ollama thành công qua các schema dự kiến, gồm cả hai lần sinh phản hồi có dẫn chứng.

### Stage 06 · Chốt chính sách hỏi lại

1. Chọn hỏi khi thông tin thiếu làm thay đổi loại sản phẩm hoặc điều kiện lọc. Ví dụ hỏi loại sản phẩm khi `đồ thể thao` còn quá rộng. Thiếu thương hiệu thì tìm kiếm với các điều kiện đã có.
2. Python tạo tối đa một câu hỏi mỗi lượt và hai câu cho mỗi yêu cầu. Dùng trường đã hỏi và câu hỏi trước để quyết định câu thứ hai có thu hẹp lựa chọn hoặc giải quyết một điểm mơ hồ khác hay không. Một câu trả lời lặp và chưa bổ sung gì chỉ dẫn đến câu hỏi thứ hai nếu có câu hỏi cụ thể hơn phù hợp với yêu cầu.
3. Khi đã hỏi hai lần mà thông tin vẫn thiếu, lưu `waiting_for_input`. Đề xuất duy trì trạng thái API `CLARIFICATION_REQUIRED` và thêm dữ liệu tùy chọn để client phân biệt `ask` với `waiting_for_input`. Ở chế độ chờ, `question` để trống và `overview` cho biết thông tin cần bổ sung. Nếu người dùng bổ sung đủ trong TTL, chuyển sang tìm kiếm ngay.
4. Khi điều kiện hợp lệ nhưng catalog thiếu sản phẩm, trả `NO_RESULTS`. Giữ yêu cầu trong phiên để người dùng có thể chỉnh điều kiện đã xác nhận ở lượt tiếp theo.

**Hoàn thành khi** test bao phủ câu hỏi thứ nhất, câu thứ hai cụ thể hơn hoặc hỏi trường khác, giới hạn hai câu, bổ sung muộn, thiếu thương hiệu và catalog rỗng. Response ở trạng thái chờ có bộ đếm `2` và số câu hỏi mới là `0`. [Schema API](../../src/shopassist/api/schemas.py) · [Formatter Telegram hiện tại](../../src/shopassist/bot/formatters/products.py)

**Đã triển khai chính sách hỏi lại dùng chung cho LangGraph có phiên.** Python chọn câu hỏi theo trường còn thiếu, gồm loại sản phẩm hoặc toán tử trần giá. Câu thứ hai đưa ra lựa chọn cụ thể hơn hoặc hỏi trường tiếp theo. Khi vẫn thiếu thông tin sau hai câu, checkpoint chuyển sang `waiting_for_input` và giữ ID yêu cầu, các điều kiện đã xác nhận, căn cứ và trường còn thiếu. Nhắc lại yêu cầu hoặc chuyển từ làm rõ sản phẩm sang làm rõ giá vẫn dùng cùng bộ đếm. [Chính sách hỏi lại](../../src/shopassist/api/services/clarification.py)

| Trạng thái | `clarification.mode` | `question` | `questions_asked` | `questions_this_turn` |
| --- | --- | --- | --- | --- |
| Câu thứ nhất | `ask` | Câu hỏi về trường còn thiếu | 1 | 1 |
| Câu thứ hai | `ask` | Câu hỏi có lựa chọn cụ thể hơn | 2 | 1 |
| Chờ bổ sung | `waiting_for_input` | `null` | 2 | 0 |

Cả hai chế độ trả `CLARIFICATION_REQUIRED`. Khi người dùng bổ sung `giày nam` hoặc `tạ tay`, hệ thống tìm trong `Footwear` hoặc `Sports & Fitness` với ngân sách đã xác nhận. Nhóm điện tử, phụ kiện, đồ gia dụng và tên danh mục chuẩn trong catalog dùng chung giới hạn hai câu. Ví dụ, `Tìm đồ điện tử dưới 2.000 INR` → `tai nghe` giữ điều kiện `< 2000 INR`. Với `laptop sleeve khoảng 2.000 INR`, trả lời `tối đa` xác nhận `<= 2000 INR` với số tiền lấy từ lượt trước. [Nhận diện trường cần làm rõ](../../src/shopassist/api/services/catalog_clarification.py) · [Kiểm thử các nhóm sản phẩm](../../tests/test_v2_catalog_clarification.py)

Thiếu thương hiệu vẫn tìm. Catalog rỗng trả `NO_RESULTS` và giữ yêu cầu để người dùng có thể chỉnh điều kiện sau. Formatter Telegram hiển thị câu hỏi hoặc thông báo chờ từ API. [Kiểm thử API và fixture](../../tests/test_v2_single_turn_baseline.py) · [Kiểm thử Ollama thật](../../tests/test_v2_shopping_turn_gateway.py)

Bộ hồi quy offline có 880 ca đạt và một cảnh báo `AsyncMock` có sẵn. Sáu ca mới kiểm tra điện tử, phụ kiện, nội thất, hai toán tử trần giá và lượt chuyển từ làm rõ sản phẩm sang làm rõ giá. Ca API với Ollama thật và catalog fixture xác nhận `giày nam` tiếp tục tìm sau khi chờ, còn `tạ tay` chuyển danh mục và giữ trần `< 2000 INR`.

### Stage 07 · Xử lý retry, timeout và thứ tự lượt

1. Thêm `turn_id` tùy chọn cho client có `session_id`. Schema nhận trường này ở cả hai chế độ cấu hình để bot có thể gửi cùng một payload khi backend chuyển về V1. Client dùng cùng ID khi retry cùng payload. `request_id` tiếp tục dùng để theo dõi mỗi HTTP request. Khi nhận lại `(session_id, turn_id)` đã hoàn tất trong V2, trả cùng kết quả nghiệp vụ và giữ tracing phù hợp cho lần gọi HTTP hiện tại. Nếu ID được dùng lại với payload khác, trả lỗi hợp đồng rõ ràng.
2. Xử lý lần lượt các lượt được tiếp nhận trong cùng phiên. Bảo vệ toàn bộ đoạn kiểm tra trùng, đọc trạng thái, chạy graph, lưu trạng thái và ghi kết quả. Các phiên khác vẫn có thể chạy đồng thời.
3. Ghi phản hồi hoàn tất và số câu đã phát như cùng một lần cập nhật logic. Chỉ trả phản hồi sau khi dữ liệu cần cho retry đã được ghi. Với lỗi giữa chừng, dùng trạng thái đã hoàn tất gần nhất làm điểm khôi phục và kiểm tra việc xử lý lại trong giới hạn deadline. Bao phủ retry đến khi lượt gốc đang chạy, sau khi client mất phản hồi và sau khi một lượt sau đó đã hoàn tất.

**Hoàn thành khi** cùng một `turn_id` hoàn tất chỉ tăng bộ đếm một lần. Hai tin nhắn có nội dung giống nhau nhưng ID khác nhau vẫn được xét như hai lượt. Một lỗi giữa chừng giữ được trạng thái đã hoàn tất gần nhất. Tin nhắn thứ hai trong cùng phiên đọc được cập nhật từ tin thứ nhất.

#### Kết quả triển khai Stage 07

Cả `POST /api/v1/recommend` và `POST /recommend` nhận `turn_id` khi payload có `session_id`. Ví dụ, gửi `{"query":"giày nam","session_id":"chat-1","turn_id":"msg-2","top_k":2}` để trả lời câu hỏi đang chờ trong phiên `chat-1`. Khi retry, gửi lại cùng payload. Luồng LangGraph trả lại nội dung phản hồi đã lưu, với `request_id` và `X-Request-ID` của lần gửi HTTP hiện tại. Nếu một ID đã được ghi nhận trong phiên, gửi lại ID đó với truy vấn, `top_k` hoặc ngôn ngữ khác trả HTTP 409 với mã `TURN_ID_CONFLICT`. Luồng `legacy` chấp nhận trường này để tương thích payload trong đợt chạy thử.

LangGraph xử lý các lượt của mỗi phiên theo thứ tự tiếp nhận tại bộ điều phối. Các phiên khác có thể chạy song song. Thời gian chờ xử lý tuần tự tính vào deadline của request. Checkpoint ghi phản hồi đã hoàn tất và cập nhật yêu cầu mua sắm trong cùng một bước. Lượt bị timeout trước khi ghi hoặc lỗi truy xuất giữ checkpoint trước đó và có thể retry. Nếu client mất phản hồi sau khi ghi, retry dùng bản đã lưu. [Kiểm thử Stage 07](../../tests/test_v2_turn_idempotency.py)

Ở Stage 07, checkpoint, dữ liệu retry và hàng đợi theo phiên nằm trong RAM của một tiến trình API. Dữ liệu hết hạn theo `API_SESSION_TTL_SECONDS`. Stage 08 tiếp tục với PostgreSQL và khôi phục qua restart. Stage 09 gắn ID tin nhắn Telegram vào `turn_id`.

Bộ hồi quy offline có 886 ca đạt, gồm 10 ca Stage 07, và một cảnh báo `AsyncMock` có sẵn. Ca Ollama thật được chạy riêng ở Stage 06.

## V2.3 — PostgreSQL và Telegram

### Stage 08 · Chuyển checkpoint sang PostgreSQL

1. Thêm tùy chọn chọn checkpointer RAM hoặc PostgreSQL. Dùng `AsyncPostgresSaver` trong vòng đời FastAPI, có bước thiết lập schema riêng và kiểm tra kết nối khi khởi động chế độ PostgreSQL. Chạy kiểm thử trên database dành cho test.
2. Giữ dữ liệu nhận diện lượt và phản hồi cần cho retry qua restart. Áp dụng TTL khi đọc và dọn checkpoint cùng dữ liệu retry đã hết hạn. Kiểm tra khôi phục trạng thái hoàn tất trước khi có lượt lỗi.
3. Nếu cấu hình chạy nhiều worker, chuyển cơ chế bảo vệ theo phiên sang cơ chế dùng chung và kiểm thử thứ tự giữa worker. Tiêu chí thứ tự của API dựa trên thứ tự lượt được backend tiếp nhận cho phiên. Kiểm tra bảo vệ theo phiên trong cả tình huống hai request trùng đến đồng thời.

**Hoàn thành khi** gửi lượt đầu, restart backend, rồi dùng cùng `session_id` gửi `giày nam` vẫn tìm đúng với `< 2000 INR`. Retry sau restart trả cùng kết quả nghiệp vụ. Hai phiên chạy xen kẽ giữ đúng context riêng. [LangGraph checkpointers](https://docs.langchain.com/oss/python/langgraph/checkpointers) · [Vòng đời FastAPI](../../src/shopassist/api/main.py)

#### Cấu hình và kiểm thử Stage 08

Để chạy LangGraph với PostgreSQL, đặt các giá trị sau trong `.env` hoặc môi trường của API. DSN checkpoint có thể trỏ đến database riêng. Khi dùng pooler, chọn chế độ session để PostgreSQL giữ khóa của kết nối trong suốt lượt.

```dotenv
API_ORCHESTRATION=langgraph
API_CHECKPOINT_BACKEND=postgres
API_CHECKPOINT_POSTGRES_DSN=postgresql://shopassist:password@127.0.0.1:5432/shopassist_checkpoints
API_CHECKPOINT_POSTGRES_SCHEMA=shopassist_v2
```

Chạy lệnh thiết lập dưới đây trước lần khởi động đầu tiên và sau khi nâng cấp thư viện checkpoint. Lệnh có thể chạy lại để áp dụng các migration còn thiếu. FastAPI kiểm tra kết nối và schema khi khởi động. `API_CHECKPOINT_BACKEND=memory` tiếp tục dùng checkpoint RAM. [Cấu hình mẫu](../../.env.example) · [AsyncPostgresSaver.setup](https://reference.langchain.com/python/langgraph.checkpoint.postgres/aio/AsyncPostgresSaver/setup)

```powershell
python -m shopassist.api.services.postgres_checkpoint
```

Các worker lấy khóa theo `session_id` trên PostgreSQL. Thứ tự giữa các worker dựa trên thời điểm mỗi lượt vào hàng chờ khóa của phiên tại PostgreSQL. Mỗi lượt đang giữ hoặc chờ khóa sử dụng một kết nối trong pool của worker. `API_CHECKPOINT_POSTGRES_POOL_SIZE` mặc định là 8. Khi một lượt hoàn tất, checkpoint và phản hồi phục vụ retry được commit cùng nhau. Nếu lượt lỗi, lần chạy sau tiếp tục từ checkpoint trước đó. TTL dùng đồng hồ PostgreSQL và được kiểm tra khi đọc phiên. Tác vụ dọn định kỳ xóa cả checkpoint và các lượt retry của phiên hết hạn. [Mã checkpoint PostgreSQL](../../src/shopassist/api/services/postgres_checkpoint.py) · [PostgreSQL advisory locks](https://www.postgresql.org/docs/16/explicit-locking.html#ADVISORY-LOCKS)

Kiểm thử tích hợp dùng database dành cho test cùng catalog và Gateway giả lập. Mỗi ca tạo một schema riêng để kiểm tra restart, retry, thứ tự giữa worker, rollback và TTL. [Kiểm thử PostgreSQL](../../tests/test_v2_postgres_checkpoint.py)

```powershell
$env:SHOPASSIST_TEST_POSTGRES_DSN = 'postgresql://shopassist_test:password@127.0.0.1:5432/shopassist_test'
python -m pytest tests/test_v2_postgres_checkpoint.py -m postgres -q
```

Bộ hồi quy có 894 ca đạt, gồm 8 ca chạy trên PostgreSQL 16.14 với database riêng, và một cảnh báo `AsyncMock` có sẵn. Lệnh thiết lập schema chạy thành công hai lần liên tiếp.

### Stage 09 · Tích hợp Telegram

1. Dùng `BotSessionManager` để lấy phiên và khóa hiện có theo chat. Gửi `turn_id` ổn định của tin nhắn qua HTTP client sau khi triển khai schema API ở stage 07. Giữ thứ tự Telegram nhận được cho từng chat, kể cả khi `/reset` đến sát một tin nhắn thường.
2. Đưa `/reset` vào cùng luồng tuần tự theo chat. Sau khi xoay `session_id`, tin tiếp theo bắt đầu phiên mới. Nếu yêu cầu vận hành bao gồm restart bot, lưu bền ánh xạ chat → phiên và việc xoay phiên.
3. Hiển thị câu hỏi backend gửi ở chế độ `ask`. Ở chế độ chờ, chỉ hiển thị thông báo cần bổ sung. Tiếp tục dựng thẻ sản phẩm từ `SUCCESS` và `DETERMINISTIC_FALLBACK` khi phản hồi có sản phẩm.

**Hoàn thành khi** ca chính chạy trên Telegram bằng đúng hai tin nhắn. Hai chat có thể trả lời xen kẽ mà vẫn nhận đúng kết quả của mình. `/reset` giữa hai tin chuyển tin sau sang session mới. Nếu bật lưu ánh xạ, restart bot giữa hai lượt vẫn giữ phiên. [Session manager](../../src/shopassist/bot/session.py) · [Handler tin nhắn](../../src/shopassist/bot/handlers/messages.py) · [Lệnh `/reset`](../../src/shopassist/bot/handlers/commands.py) · [HTTP client](../../src/shopassist/bot/clients/recommendation.py)

#### Cấu hình và kiểm thử Stage 09

Bot gửi `turn_id` dạng `tg:<message_id>` cùng `session_id`. Khi cùng một tin nhắn được gửi lại trong phiên, LangGraph có thể trả phản hồi đã lưu với mã theo dõi HTTP mới. Gửi một tin nhắn mới với cùng nội dung tạo một lượt riêng. [Telegram Bot API](https://core.telegram.org/bots/api#message) · [HTTP client](../../src/shopassist/bot/clients/recommendation.py)

Bot xử lý các cập nhật cùng chat theo thứ tự vào hàng chờ, bao gồm `/reset`, và cho các chat khác chạy song song. Tin ngay sau `/reset` dùng phiên mới. Bản gửi lại của lệnh reset và cập nhật cũ trước mốc reset được bỏ qua. Bot hiển thị đúng câu hỏi từ API ở chế độ `ask` và chỉ gửi thông báo của API ở chế độ `waiting_for_input`. [Điều phối update](../../src/shopassist/bot/application.py) · [python-telegram-bot](https://docs.python-telegram-bot.org/en/v21.11.1/telegram.ext.applicationbuilder.html#telegram.ext.ApplicationBuilder.concurrent_updates)

Để giữ ánh xạ chat → phiên và mốc `/reset` khi khởi động lại bot, đặt cấu hình dưới đây. Bot dùng lại cùng file SQLite giữa các lần chạy và xử lý các cập nhật còn chờ trên Telegram khi khởi động. Để giữ cả hội thoại qua lần khởi động lại API, bật checkpoint PostgreSQL theo Stage 08. [Cấu hình mẫu](../../.env.example) · [Lưu phiên Telegram](../../src/shopassist/bot/session.py)

```dotenv
BOT_SESSION_DB_PATH=data/bot/sessions.sqlite3
```

Kiểm thử gửi các update giả lập vào hàng chờ của ứng dụng Telegram và gọi FastAPI với LangGraph thật. Ca khởi động lại cả bot lẫn API dùng SQLite và PostgreSQL thật cùng catalog và Gateway giả lập. [Kiểm thử Stage 09](../../tests/test_v2_telegram.py)

Bộ hồi quy có 899 ca đạt, gồm 5 ca tích hợp Stage 09, và một cảnh báo `AsyncMock` có sẵn. Nghiệm thu qua dịch vụ Telegram thật thuộc Stage 10.

## V2.4 — Chạy thử và chuyển mặc định

### Stage 10 · Chạy nghiệm thu qua API rồi Telegram

1. Chạy hồi quy cố định sau đó chạy API với Ollama và catalog thật. Dùng phiên mới cho từng kịch bản độc lập. Chạy Telegram sau khi ca chính và các ca chuyển trạng thái đạt qua API.
2. Ghi nhánh đã đi, lý do chọn nhánh, trường đang hỏi, số câu đã phát, nhánh retry và độ trễ theo bước. Dùng ID tương quan trong log để nối các bước của cùng lượt. Ghi riêng thời gian chờ xử lý tuần tự và thời gian chạy graph khi cần phân tích độ trễ.
3. Ghi ba kết quả riêng cho mỗi lượt. **Hiểu yêu cầu** được xác nhận khi Python đã xác minh đủ điều kiện để tìm. **Tìm được sản phẩm** được xác nhận khi còn ứng viên hợp lệ sau lọc và xếp hạng. **Sinh được giải thích** ghi rõ `grounded_generation`, `deterministic_fallback`, lỗi hoặc chưa chạy. Các lượt dừng trước khi tìm để giá trị bước sau là `chưa chạy`.
4. Ghi cấu hình, dữ liệu dùng để chạy, trạng thái, bộ lọc áp dụng và thứ tự ID sản phẩm. Dùng fixture để xác minh biên giá đúng `2.000 INR` kể cả khi catalog thật thiếu sản phẩm đúng giá đó.

**Hoàn thành khi** bảng ca nghiệm thu bên dưới có kết quả kiểm chứng, gồm ca chính qua cả API và Telegram. Nếu xuất hiện `DETERMINISTIC_FALLBACK`, kết quả vẫn chỉ rõ phần hiểu yêu cầu, tìm sản phẩm và kiểu giải thích thực tế. [Kiểm thử API thật](../../tests/test_api_real_smoke.py) · [Kiểm thử Telegram giả lập](../../tests/test_bot_integration_mocked.py) · [Công cụ kiểm tra Telegram hiện có](../../scripts/validate_phase18_7_telegram.py)

Đợt chạy ngày 01/12/2026 đạt 900 ca hồi quy và 14 lượt qua API với Ollama và catalog thật. Kết quả từng lượt và tiến độ Telegram được ghi trong báo cáo nghiệm thu. [Báo cáo Stage 10](stage10_acceptance.md)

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
