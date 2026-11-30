# Bài 02 — Nền Tảng LLM Trong Thực Chiến ShopAssist

---

## 1. Khái Niệm Cốt Lõi Về Large Language Models (LLMs)

Một **Mô hình Ngôn ngữ Lớn (LLM)** về bản chất là một mạng nơ-ron Transformer khổng lồ được huấn luyện để dự đoán từ tiếp theo (Next Token Prediction) dựa trên ngữ cảnh văn bản trước đó. Khi được mở rộng lên hàng tỷ tham số (Parameters) và hàng nghìn tỷ từ (Tokens), mô hình bộc lộ khả năng suy luận ngữ nghĩa (In-context Reasoning), hiểu ngữ pháp và tuân theo chỉ dẫn (Instruction Following).

Tuy nhiên, trong kỹ thuật phần mềm, chúng ta cần nắm vững các khái niệm vận hành sau:

### 1.1. Tokens & Tokenization
- Máy tính không đọc trực tiếp từng chữ cái hay từ ngữ của con người, mà chia nhỏ văn bản thành các mẩu gọi là **Tokens** (1 token xấp xỉ 3/4 từ tiếng Anh, hoặc 1 chữ cái/ký tự tiếng Việt có dấu).
- **Ý nghĩa kỹ thuật.** Số token giúp đo kích thước ngữ cảnh và mức sử dụng mô hình tự host. Khi Ollama báo đủ hai số đếm, tổng token được tính theo công thức sau.
  $$\text{Tổng Token} = \text{Input/Prompt Tokens} + \text{Output/Completion Tokens}$$

### 1.2. Context Window (Cửa sổ ngữ cảnh)
- Là giới hạn số lượng token tối đa mà một mô hình có thể "nhìn thấy" trong một lần gọi (bao gồm System Prompt + User Message + Model Response).
- Cấu hình Ollama đã kiểm thử dùng cửa sổ 4.096 token, với ngân sách đầu ra tối đa 512 token cho Q1S và 256 cho R3. Backend kiểm tra kích thước yêu cầu trước khi gửi.

### 1.3. Temperature (Nhiệt độ ngẫu nhiên)
- **Temperature = 0.0:** Mô hình luôn chọn token có xác suất cao nhất (Greedy Decoding / Deterministic). Câu trả lời có tính lặp lại cao, ổn định nhất.
- **Temperature > 0.7:** Mô hình lấy mẫu ngẫu nhiên từ các token có xác suất thấp hơn, tạo ra câu trả lời phong phú, sáng tạo hơn nhưng dễ gây ảo giác.
- **Quy tắc vàng trong ShopAssist:** Với các tác vụ trích xuất dữ liệu có cấu trúc (Phase 8), **bắt buộc đặt `temperature = 0.0`** để đảm bảo tính ổn định và kiểm thử được.

---

## 2. Structured Outputs & Tại Sao Cần Pydantic?

Khi viết phần mềm truyền thống, nếu một hàm trả về chuỗi văn bản tự do, backend sẽ không thể xử lý tiếp. Chúng ta cần dữ liệu có kiểu rõ ràng (Typed Objects).

Trước đây, lập trình viên thường dùng prompt: *"Hãy trả về JSON, không nói gì thêm"*. Nhưng cách này thường xuyên bị lỗi:
- Mô hình thêm lời mở đầu: *"Here is your JSON:"* làm lỗi hàm `json.loads()`.
- Thiếu các trường bắt buộc, hoặc sai kiểu dữ liệu (trả về chuỗi `"2000"` thay vì số thực `2000.0`).

### Giải pháp của ShopAssist: Schema-Constrained Generation
Trong Phase 8 và Phase 12, ShopAssist sử dụng cơ chế **Structured Outputs** dựa trên Pydantic v2:
1. Định nghĩa schema bằng class Python kế thừa `pydantic.BaseModel`.
2. Truyền JSON Schema qua trường `format` của native `POST /api/chat` trên Ollama.
3. Gateway kiểm tra JSON trả về bằng Pydantic. Backend tiếp tục kiểm tra ý nghĩa của các trường trích xuất và quyền sở hữu bằng chứng theo từng sản phẩm.

```python
# Trích đoạn từ src/shopassist/llm/schemas.py
class HardConstraints(BaseModel):
    category: str | None = None
    brand: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    min_rating: float | None = None
    currency: str | None = "INR"

class QueryUnderstandingOutput(BaseModel):
    semantic_query: str
    hard_constraints: HardConstraints
    soft_preferences: list[str] = Field(default_factory=list)
    needs_clarification: bool = False
    clarification_reason: str | None = None
```

---

## 3. Phân Vai Hai Điểm Chạm LLM: Phase 8 vs. Phase 12

Trong ShopAssist, LLM chỉ xuất hiện ở đúng 2 điểm trong pipeline, nhưng đảm nhận 2 nhiệm vụ hoàn toàn khác biệt:

```
[User Input] ---> [Phase 8: LLM NLU] ---> [Search & Database] ---> [Phase 12: LLM NLG] ---> [Response]
                  (Trích xuất cấu trúc)                            (Sinh đề xuất có dẫn chứng)
```

| Tiêu chí | Phase 8: Query Understanding | Phase 12: Grounded Recommendation |
|---|---|---|
| **Mục đích** | Trích xuất ý định, điều kiện bắt buộc và sở thích. | Chọn bằng chứng liên quan cho mỗi sản phẩm để backend dựng phản hồi. |
| **Mô hình triển khai** | Q1S qua Ollama với `qwen2.5:1.5b-instruct-local`. | R3 dùng cùng mô hình và Gateway. |
| **Đầu vào** | Truy vấn mua sắm của người dùng. | Truy vấn và danh sách bằng chứng của các ứng viên đã lọc và xếp hạng. |
| **Đầu ra** | `ExtractedShoppingIntent`, sau đó được chuyển thành `QueryUnderstandingOutput` v1. | Các chỉ số bằng chứng theo từng sản phẩm, dùng để dựng câu trả lời có trích dẫn. |
| **Kiểm tra** | Backend xử lý kết quả cần làm rõ và điều kiện mua sắm chưa hỗ trợ trước khi truy xuất. | Backend xác thực từng lựa chọn và trích dẫn đúng nguồn trong catalog. |

---

## 4. Mã Nguồn Tham Chiếu Trong Repository

- YAML khai báo endpoint, tag, digest và các tham số suy luận. [Cấu hình Ollama](../../config/llm_gateway_ollama_experimental.yaml)
- Gateway dùng chung một HTTP client cho hai tác vụ. [Ollama adapter](../../src/shopassist/llm_gateway/adapters/ollama.py)
- Q1S định nghĩa lời nhắc và định dạng trích xuất ý định. [Trích xuất](../../src/shopassist/llm/extraction.py) · [Chuyển đổi kết quả](../../src/shopassist/llm/transformation.py)
- R3 tạo schema lựa chọn theo bằng chứng của từng ứng viên. [Tạo đề xuất](../../src/shopassist/recommendation/local.py)

---

## 5. Quan Sát Từ Thực Nghiệm Phase 14

Khi thực thi `scripts/run_phase14_evaluation.py --run-live-judge`, mô hình `gemini-3.1-flash-lite` đã chạy thẩm định trực tiếp một đoạn đề xuất:
- **Thời gian phản hồi:** 1,496.34 ms (xấp xỉ 1.5 giây).
- **Kiểm soát định dạng:** 100% phản hồi trả về tuân thủ cấu trúc Pydantic `LLMJudgeResponseSchema`, không gặp bất kỳ lỗi parse JSON nào.
- **Độ nhạy ngữ nghĩa:** Mô hình phát hiện được sự chênh lệch nhỏ giữa *"designed specifically for jogging"* (câu LLM đề xuất) và *"lightweight EVA midsole for running"* (bằng chứng thực tế trong catalog).

---

## 6. Cạm Bẫy Thường Gặp (Common Mistakes)

1. **Đặt Temperature cao cho tác vụ trích xuất:** Đặt `temperature = 0.7` cho Phase 8 sẽ dẫn đến việc cùng một câu truy vấn của người dùng, mỗi lần chạy lại trích xuất ra một JSON khác nhau, khiến hệ thống không thể kiểm thử hồi quy (Regression Testing).
2. **Quên đặt giới hạn thời gian.** Ollama tự host vẫn có thể quá tải hoặc chậm phản hồi. Cấu hình hiện tại giới hạn một lần suy luận cho mỗi tác vụ và xử lý lỗi theo giai đoạn. [Vòng đời và xử lý lỗi](../phase18_5/architecture_and_integration.md#lifecycle-deadlines-and-failures)
3. **Prompt quá dài và thừa thãi:** Nhồi nhét hàng nghìn từ vào System Prompt khiến chi phí token tăng vọt và mô hình dễ bị lẫn lộn giữa các quy tắc. Hãy giữ prompt ngắn gọn, ví dụ cụ thể (Few-shot) và dùng JSON Schema để định hình cấu trúc.

---

## 7. Bài Học Cốt Lõi (Key Takeaways)
1. **Pydantic là người bạn thân thiết nhất của AI Engineer:** Luôn định nghĩa hợp đồng dữ liệu rõ ràng bằng Pydantic trước khi kết nối với LLM.
2. **Nhiệt độ 0.0 cho tính toán, sáng tạo cho đối thoại:** Luôn dùng `temperature = 0.0` khi cần độ chính xác cao và cấu trúc dữ liệu ổn định.
3. **Phân tách nhiệm vụ:** Không bao giờ bắt một lần gọi LLM làm tất cả mọi thứ; hãy chia nhỏ thành pipeline gồm các bước đơn giản, kiểm soát được.
