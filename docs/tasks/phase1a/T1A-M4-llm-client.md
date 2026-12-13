# 任务书：T1A-M4 统一 LLM 封装层（双适配器、L0 重试、预算熔断与提示词管理）

- **目标**：在 `src/aimud/llm/` 实现 M4 LLM 薄封装层，内置 OpenAI-compatible 与 Anthropic 原生双适配器（纯标准库 HTTP，零新依赖）、L0 Pydantic 错误回喂重试（≤3 次）、单次/批量预算熔断、本地 JSONL 调用日志、版本化提示词加载器及供下游测试复用的 `FakeLLMClient`。
- **范围（只允许改动）**：
  - `src/aimud/llm/**`（新建）
  - `tests/llm/**`（新建）
  - `prompts/README.md`（新建）
- **输入 / 输出契约**：`docs/design/C0-v2-pipeline.md` 第 1–2 节、`src/aimud/contracts/llm.py`。
- **依赖**：T1A-C0。
- **禁区**：
  - 不得修改 `src/aimud/contracts/**`；不得引入新第三方依赖（使用 Python 3.12 `urllib.request` + `json`）。
  - 严禁在代码、测试、配置文件或日志中出现真实 API 密钥；单测严禁发起公网请求（用本地 `http.server` 或 stub 测双适配器协议层）。

## 1. 核心规格清单

1. **配置加载与双适配器**：
   - `load_llm_config(path: Path) -> LLMConfig`；从 `os.environ[endpoint.api_key_env]` 读取密钥（缺失时在真实发起调用前抛明确错误，且报错信息不含任何密钥值）。
   - `OpenAICompatibleAdapter`：对接 `/chat/completions`，支持 JSON Schema / function tool-call 结构化输出，解析 `usage`（含 cached tokens），按 `ProviderEndpoint` 单价估算 `cost_usd`。
   - `AnthropicAdapter`：对接 `/v1/messages`，使用原生 `tools` + `tool_choice` 强制返回目标 schema JSON，解析 `usage`（含 `cache_read_input_tokens`）与费用。
   - 网络请求与响应解析分层解耦，支持注入自定义 transport 函数便于离线协议测试。
2. **统一客户端 `DefaultLLMClient`（实现 `LLMClient` Protocol）**：
   - **L0 校验与重试**：将模型返回 JSON 送入 `schema.model_validate`；失败时把精简后的 Pydantic 错误路径与错误码回喂给下一轮 user message，最多重试 `max_retries`（默认 3）次；耗尽后抛 `StructuredOutputError`（附所有尝试日志）。
   - **预算熔断**：按 `run_id` 累计费用（并支持共享批量累加器检验 `batch_budget_usd`）；每次发起请求前若已 ≥ 预算上限，写一条 `status="budget_abort"` 日志并立即抛 `BudgetLimitExceeded`。
   - **本地 JSONL 日志**：每次尝试追加一行 `LLMCallLog`（经 JCS/JSON 序列化），自动建目录，保证不含密钥或鉴权头。
3. **版本化提示词加载器**（`src/aimud/llm/prompts.py` + `prompts/README.md`）：
   - 约定路径 `prompts/<layer>/<name>.v<N>.md`，提供 `load_prompt(layer, name, version) -> tuple[str, str]` 返回 `(prompt_version_id, content)`，例如 `("G1/truth.v1", "...")`；缺失文件直接报错。
4. **测试专用 `FakeLLMClient`**（`src/aimud/llm/fake.py`）：
   - 支持按 `(layer, prompt_version)` 或回调队列返回确定性结构化对象（或模拟坏 JSON 触发 L0 重试、或模拟费用触发 `BudgetLimitExceeded`），完整走通 `schema.model_validate`、L0 重试、预算熔断与 JSONL 日志记录，供后续 M12a / M7 / M8 / M9 / M10 全部单元测试复用。

## 2. 验收标准
1. **双适配器协议单测**（离线 stub / 本地回环）：验证 OpenAI-compatible 与 Anthropic 请求头、payload 结构（含 JSON Schema 工具定义）、token/cache_read 费用计算、非 2xx 错误处理，确认日志与异常中零密钥泄漏。
2. **L0 重试单测**：第 1、2 次返回缺字段/非法类型 JSON，第 3 次返回合法对象 → 验证错误路径回喂且最终成功、记录 3 条 `LLMCallLog`；连续 4 次失败 → 抛 `StructuredOutputError`。
3. **预算熔断单测**：单次 `run_budget_usd` 与批量 `batch_budget_usd` 超限时在发起调用前即抛 `BudgetLimitExceeded` 并写 `budget_abort` 日志。
4. **提示词加载与 `FakeLLMClient` 单测**：覆盖版本解析、缺文件报错、回调队列与日志落盘。
5. `uv run pytest tests/contracts tests/llm -q`、`uv run ruff check`、`uv run ruff format --check`、`uv run mypy --strict src/aimud/llm` 全部通过。

## 3. 交付物
代码 + 离线协议/重试/熔断单测 + `prompts/README.md` + 简短说明。
