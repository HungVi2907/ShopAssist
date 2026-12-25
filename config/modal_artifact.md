# ShopAssist Modal vLLM Verification Artifact

- Model: `Qwen/Qwen2.5-7B-Instruct`
- Server: Modal vLLM (`D:\Project\Qwen2.5-7B-Instruct-modal-hosting\qwen_server.py`)
- Endpoint: `https://workspaces2--qwen25-7b-service-qwenserver-serve.us-east.modal.run/v1`
- Structured Output Mode: `json_schema` (OpenAI-compatible `response_format` with `strict: true`)
- Verified Schemas:
  - `advisory.turn-understanding.v1` (`TurnUnderstandingOutput`)
  - `advisory.grounded-advice.v1` (`GroundedAdviceOutput`)
  - `advisory.grounded-comparison.v1` (`GroundedComparisonOutput`)
- Max Model Length: `16384`
