# ShopAssist V3 Modal vLLM Verification Artifact

- Model: `Qwen/Qwen2.5-7B-Instruct`
- Server: Modal vLLM (`D:\Project\Qwen2.5-7B-Instruct-modal-hosting\qwen_server.py`)
- Endpoint: `https://workspaces2--qwen25-7b-service-qwenserver-serve.us-east.modal.run/v1`
- Structured Output Mode: `json_schema` (OpenAI-compatible `response_format` with `strict: true`)
- Verified Schemas:
  - `v3.turn-understanding.v1` (`TurnUnderstandingOutput`)
  - `v3.grounded-advice.v1` (`GroundedAdviceOutput`)
  - `v3.grounded-comparison.v1` (`GroundedComparisonOutput`)
- Max Model Length: `16384`
