# Bài 01 — Kiến Trúc Tổng Thể ShopAssist & Luồng Dữ Liệu

FastAPI gọi cùng một mô hình Qwen2.5 1.5B qua Ollama tự host ở hai bước. Q1S trích xuất ý định mua sắm, còn R3 chọn bằng chứng để backend dựng câu trả lời. [Kiến trúc và trình tự xử lý](../architecture.md)

---

## 1. Khái Niệm Cốt Lõi: Kiến Trúc Phân Lớp Đa Tầng (Multi-Tier Pipeline)

Một trong những sai lầm phổ biến nhất của người mới xây dựng ứng dụng AI là đưa thẳng toàn bộ dữ liệu vào một prompt duy nhất và yêu cầu LLM "Hãy tìm sản phẩm phù hợp và trả lời khách hàng". Cách làm ngây thơ này gặp phải 3 vấn đề chí mạng:
1. **Chi phí token bùng nổ:** Catalog hàng nghìn sản phẩm sẽ làm tràn context window của LLM.
2. **Ảo giác (Hallucination):** LLM tự bịa ra sản phẩm, sai giá tiền hoặc sai thông số kỹ thuật.
3. **Không thể lọc chính xác (Hard Constraints):** LLM không giỏi so sánh số học (ví dụ: tìm sản phẩm có giá chính xác dưới 1,500,000 VND).

Để giải quyết triệt để, **ShopAssist** được thiết kế theo mô hình kiến trúc phân lớp (Multi-tier Pipeline):
- **Tách biệt thành phần Nhận thức (Perception) và Hành động (Action):** Dùng LLM ở đầu vào để hiểu ngôn ngữ tự nhiên, sau đó chuyển giao cho cơ sở dữ liệu và thuật toán toán học xử lý tìm kiếm, rồi mới dùng LLM ở đầu ra để diễn giải đề xuất.
- **Tách biệt Deterministic (Tất định) và Non-Deterministic (Bất định):** Những tác vụ cần độ chính xác 100% như kiểm tra khoảng giá, kiểm tra danh mục được giao cho SQL Database. Những tác vụ cần suy luận ngữ nghĩa mềm mại được giao cho Vector Search và LLM.

---

## 2. Sơ Đồ Kiến Trúc Hệ Thống (System Architecture Diagram)

Dưới đây là sơ đồ Mermaid thể hiện toàn bộ luồng dữ liệu của một yêu cầu mua sắm đi qua hệ thống ShopAssist:

```mermaid
flowchart TD
    UserQuery(["Truy vấn của người dùng<br/>Ví dụ: running shoes under 2000 INR"]) --> P8

    subgraph Tier1_NLU["Tầng 1: Hiểu Ý Định (NLU) — Non-deterministic"]
        P8["Q1S qua Ollama<br/>Trích xuất ý định theo JSON Schema"]
    end

    P8 -->|Invalid / Clarification| StopState["Dừng lại & Yêu cầu làm rõ\n(Safe Stop State)"]
    P8 -->|Hợp lệ: Intent + Constraints| P9

    subgraph Tier2_VectorPrep["Tầng 2: Biểu Diễn Ngữ Nghĩa — Deterministic Math"]
        P9["Phase 9: Preference Representation Service\nChuẩn hóa văn bản, ghép chuỗi truy vấn\nTạo vector 384D qua BGE-small-en-v1.5"]
    end

    P9 --> P10

    subgraph Tier3_Retrieval["Tầng 3: Truy Vấn Lai (Hybrid Retrieval) — Hybrid DB"]
        P10["Phase 10: Hybrid Retrieval Service"]
        P10 -->|1. Lọc cứng SQL + Vector Search| PG["Supabase PostgreSQL + pgvector\n(ORDER BY embedding <=> query_vector)"]
        P10 -->|2. Lọc cứng + Tìm kiếm từ khóa| TFIDF["Chỉ mục TF-IDF trong bộ nhớ<br/>Cosine similarity"]
        PG -->|Top-N Dense Candidates| RRF["Thuật toán Reciprocal Rank Fusion\nRRF_score = sum(1 / (60 + rank))"]
        TFIDF -->|Top-N Lexical Candidates| RRF
    end

    RRF -->|Top Candidates + Provenance| P11

    subgraph Tier4_Reranking["Tầng 4: Tái Xếp Hạng (Reranking) — Optimization"]
        P11["Phase 11: Candidate Verification & Reranking\n- RRF Pass-through (Baseline)\n- Multi-Signal Scoring (Heuristic)\n- Cross-Encoder (MiniLM-L2 CPU)"]
    end

    P11 -->|Top-K Sản phẩm tốt nhất| P12

    subgraph Tier5_Generation["Tầng 5: Sinh Đề Xuất Có Kiểm Soát — Grounded Generation"]
        P12["Phase 12: Recommendation Service"]
        P12 --> ECB["Tạo danh sách bằng chứng cho từng sản phẩm"]
        ECB --> LLMGen["R3 qua Ollama<br/>Chọn chỉ số bằng chứng theo JSON Schema"]
        LLMGen --> Val["Xác thực lựa chọn<br/>Dựng trích dẫn từ catalog"]
    end

    Val --> FinalResponse(["Phản hồi đề xuất<br/>Thông tin sản phẩm và trích dẫn nguồn"])
```

---

## 3. Bảng Phân Vai Các Thành Phần Trong Hệ Thống

Để hiểu rõ thiết kế của hệ thống, hãy phân tích vai trò và công nghệ của từng Phase:

| Module | Nhiệm vụ chính | Bản chất xử lý | Công nghệ sử dụng | File mã nguồn chính |
|---|---|---|---|---|
| **Phase 8 / Q1S** | Trích xuất ý định, điều kiện bắt buộc và sở thích | **LLM + Validation** | Ollama Native API, Qwen2.5 1.5B, Pydantic v2 | [query_understanding.py](../../src/shopassist/llm/query_understanding.py) |
| **Phase 9** | Biến sở thích mềm thành vector số thực 384 chiều | **Deterministic Math** | Mô hình `BAAI/bge-small-en-v1.5`, PyTorch | [service.py](file:///d:/Project/ShopAssist/src/shopassist/preferences/service.py) |
| **Phase 10** | Tìm kiếm sản phẩm thỏa mãn điều kiện lọc và tương đồng | **Hybrid (SQL + Vector + Math)** | Supabase PostgreSQL, extension `pgvector`, scikit-learn TF-IDF | [hybrid.py](file:///d:/Project/ShopAssist/src/shopassist/retrieval/hybrid.py) |
| **Phase 11** | Thẩm định ứng viên và tái sắp xếp theo mức độ liên quan | **Heuristic / Neural Cross-Attention** | `sentence-transformers`, `ms-marco-MiniLM-L2-v2` | [core.py](file:///d:/Project/ShopAssist/src/shopassist/reranking/core.py) |
| **Phase 12 / R3** | Chọn bằng chứng cho từng sản phẩm để backend dựng câu trả lời | **Grounded LLM + Validation** | Ollama Native API, Qwen2.5 1.5B, JSON Schema | [local.py](../../src/shopassist/recommendation/local.py) |
| **Phase 13–14** | Đo lường và đánh giá chất lượng toàn diện | **Scientific Evaluation** | Precision, MRR, nDCG, LLM Judge | [phase14_evaluator.py](file:///d:/Project/ShopAssist/src/shopassist/evaluation/phase14_evaluator.py) |

---

## 4. Tại Sao Có Thành Phần Dùng LLM, Có Thành Phần Dùng Thuật Toán Tất Định?

Đây là quyết định kiến trúc quan trọng nhất mà mọi AI Engineer cần ghi nhớ:

### Khi nào NÊN dùng LLM?
- **Khi dữ liệu đầu vào là ngôn ngữ tự nhiên không có cấu trúc cố định:** Ví dụ: Người dùng gõ *"tìm cho mình đôi giày sneaker màu trắng đi chơi tiệc cuối tuần tầm củ rưỡi"*. Chỉ có LLM mới hiểu được "củ rưỡi" là 1,500,000 VND và "tiệc cuối tuần" là phong cách thời trang dự tiệc (Party occasion).
- **Khi cần tổng hợp và giải thích bằng ngôn ngữ tự nhiên:** Soạn câu đề xuất thân thiện, chỉ ra ưu nhược điểm so sánh giữa 2 sản phẩm.

### Khi nào TUYỆT ĐỐI KHÔNG dùng LLM?
- **Khi lọc điều kiện số học và danh mục:** `giá <= 2000000` hoặc `category = 'Footwear'`. Dùng SQL WHERE clause chạy trong 1 mili-giây với độ chính xác tuyệt đối 100%, không tốn token, không sợ ảo giác.
- **Khi tính toán độ tương đồng:** Tính cosine similarity giữa 2 vector $A \cdot B$. Dùng phép nhân ma trận (BLAS/CUDA) thay vì hỏi LLM "Vector này có gần vector kia không?".
- **Khi kiểm tra tính hợp lệ của mã sản phẩm:** Kiểm tra xem `product_id` trong câu trả lời có nằm trong danh sách được cấp phép hay không. Dùng lệnh `if pid in candidate_pool:` trong Python.

---

## 5. Ví Dụ Cụ Thể Trong ShopAssist

Giả sử người dùng nhập:  
`"Puma running shoes under 2000 rupees"`

1. **Q1S trích xuất ý định qua Ollama.** FastAPI chuyển kết quả sang hợp đồng v1. Ví dụ rút gọn dưới đây minh họa các trường truy xuất.
   ```json
   {
     "semantic_query": "Puma running shoes",
     "hard_constraints": {
       "category": "Footwear",
       "brand": "Puma",
       "max_price": 2000.0,
       "min_rating": null,
       "currency": "INR"
     },
     "soft_preferences": []
   }
   ```
2. **Phase 10 lọc và tìm kiếm qua pgvector.** Bộ xử lý giá diễn giải `under` thành cận trên nghiêm ngặt. Câu SQL rút gọn minh họa kết quả.
   ```sql
   SELECT product_id, product_name, discounted_price,
          embedding <=> CAST(:query_vector AS vector) AS cosine_distance
   FROM public.products
   WHERE category ILIKE '%Footwear%' 
     AND brand ILIKE 'Puma' 
     AND discounted_price < 2000.0
   ORDER BY embedding <=> CAST(:query_vector AS vector)
   LIMIT 10;
   ```
3. **R3 chọn bằng chứng từ các ứng viên đã xếp hạng.** Với một ứng viên, JSON `{"p1": [1, 2]}` chọn hai mục bằng chứng của sản phẩm đầu tiên. Backend kiểm tra các chỉ số, lấy tên, giá và trích dẫn từ catalog rồi dựng phản hồi.

---

## 6. Cạm Bẫy Thường Gặp (Common Mistakes)
- **Sai lầm 1: Để LLM truy vấn cơ sở dữ liệu tùy tiện (Text-to-SQL tự do).** Nếu để LLM tự viết SQL query mà không có whitelist bảng hoặc tham số hóa, hệ thống rất dễ bị SQL Injection hoặc sinh câu lệnh làm treo database. ShopAssist biên dịch bộ lọc từ Pydantic Schema an toàn qua [compile_hard_constraint_filters](file:///d:/Project/ShopAssist/src/shopassist/retrieval/hybrid.py#L225).
- **Sai lầm 2: Bỏ qua lớp kiểm tra hợp lệ ở đầu ra.** Tin tưởng tuyệt đối vào JSON sinh ra từ LLM mà không validate lại qua Pydantic hoặc regex sẽ dẫn đến lỗi crash hệ thống ở frontend.

---

## 7. Bài Học Cốt Lõi (Key Takeaways)
1. **Kiến trúc tốt là kiến trúc phân tầng rõ ràng:** Mỗi tầng chỉ giải quyết một bài toán duy nhất và có đầu ra có kiểu dữ liệu chặt chẽ (Strongly-typed schemas).
2. **Tối ưu hóa chi phí và độ trễ:** Đẩy phần lớn tác vụ lọc nặng cho cơ sở dữ liệu quan hệ (PostgreSQL) và bộ nhớ cache, chỉ gọi LLM ở những điểm nút thực sự cần khả năng hiểu ngôn ngữ.
