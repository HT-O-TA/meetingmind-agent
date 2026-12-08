# MeetingMind API 边界

业务接口前缀为 `/api/v1`。进程存活检查为`/live`，依赖就绪检查为`/ready`，`/health`仅作为`/ready`的兼容别名。除注册和登录外，主业务接口应携带：

```http
Authorization: Bearer <token>
```

## 生产主链

| 前缀 | 端点 | 用途 |
|---|---|---|
| `/users` | `POST /register`、`POST /login`、`POST /logout`、`GET /me`、`GET /admin`、`PATCH /admin/{user_id}` | 会话及管理员账号维护 |
| `/meetings` | 列表、CRUD、状态、发言 CRUD/批量写入、`GET /{meeting_id}/export` | 会议事实数据与成果导出 |
| `/documents` | 列表、上传、内容更新、元数据更新、删除、批量上传 | RAG 文档入口 |
| `/todos` | 列表、CRUD、批量创建、摘要 | 会议行动项 |
| `/rag` | `POST /ask`、`POST /ask-stream` | ACL 前置的检索、引用、生成与降级 |
| `/agents` | `POST /query`、`/query-stream`、`/batch` | Agent 普通/SSE/批量入口 |
| `/agents/confirmations` | pending、history、查询、respond、resume | 高风险工具 HITL |
| `/tool-audits` | `GET`，支持 `offset` 和 `limit` | 默认浏览本人的最近审计，也可按运行 ID 查询 |
| `/feedback` | 反馈、Bad Case、分析、改进、验证、模式 | AI 反馈闭环 |
| `/tasks` | 文档/音频任务、查询、取消、清理、重发、等待 | RabbitMQ 任务生命周期 |

## 认证与限流边界

- 除注册、登录和健康检查外，业务接口需要 Bearer JWT；后端会回查 PostgreSQL 用户状态，不只相信令牌中的历史信息。
- `POST /users/logout` 将当前 JWT 对应的摘要与到期时间写入 PostgreSQL。各 API 实例在认证时回查，退出后的凭据再次使用会返回 401，其他会话继续有效。刷新令牌和退出全部设备属于单独的会话升级。
- 服务启动的数据库初始化会创建 `revoked_sessions` 表。多实例部署时应先让新版本完成数据库初始化，再将业务流量切到同一版本。
- 管理员可通过 `GET /users/admin` 按用户名、姓名或邮箱查询，通过 `PATCH /users/admin/{user_id}` 修改部门、角色和启用状态。改动与 `user_admin_audits` 记录一起提交，且必须保留至少一个启用的管理员。该表由服务启动时初始化。
- 注册按客户端 IP 限流；登录同时按客户端 IP 和用户名摘要限流。
- RAG、Agent普通/流式/批量查询、文档和音频任务创建、文档批量上传、失败任务人工重发以及任务长轮询按用户分别限流。管理员也不会绕过资源限流。
- 超出限制返回 `429`，并携带 `Retry-After`、`X-RateLimit-Limit`、`X-RateLimit-Remaining` 和 `X-RateLimit-Reset`。
- Redis 无法完成限流检查时，上述高风险或高成本入口返回 `503`；普通读取接口不受该限流门禁影响。

本机双 API 已验证同一账号跨实例共用 Redis 限流额度，超额返回 429。

Agent内部并行任务会在执行波次结束后检查累计失败率，默认达到30%时停止后续波次，并明确标记未执行任务。该机制限制单次运行中的失败扩散，但不等同于跨请求的状态型熔断器。

## 任务列表与文档重新处理

- `GET /tasks/` 支持 `limit`、`offset`、`task_type` 和 `status`；`total` 是当前账号在这些条件下匹配的全部保留任务数。传入 `document_id` 后，还会检查文档的访问权限。
- 文档详情的「重新处理」调用 `POST /tasks/documents`，请求包含 `document_id` 和 `reprocess: true`。需要写权限，且调用者是上传者或管理员。文档或向量处理仍在进行时返回 409。音频证据请在会议详情重新转写。
- Agent 页面在同一浏览器标签页恢复当前账号最近的会话消息、查询范围、引用入口和运行 ID，历史回答可补交反馈。打开引用时重新校验资源权限。新建会话、退出或会话失效会清除页面快照。跨实例追问使用服务端的 Redis 历史。
- 会议详情按页展示待办。「查看全部」打开限定到当前会议的待办页。列表、统计和新建待办均沿用该会议范围。
- Agent 的会议和文档范围支持按关键词逐页查询。`GET /documents` 的 `keyword` 按原始文件名搜索，只返回当前账号有权查看的文档。
- 文档库的会议筛选同样支持关键词和分页；上传和编辑文档关联时使用 `GET /meetings?editable_only=true`，只列当前账号可编辑的会议。
- 会议编辑者可调用 `POST /meetings/{meeting_id}/transcript-index/retry` 恢复索引，与任务创建共享限流。正在执行的任务不会重复提交。已有音频证据使用已保存的安全转写内容重建。
- 管理员可用 `POST /feedback/{feedback_id}/bad-case` 将反馈转成案例。重复提交返回已有案例，案例详情保留反馈、回答和运行 ID。
- 管理员可在转换反馈时附上期望回答，也可通过 `PUT /bad-cases/{bad_case_id}` 的 JSON 字段 `expected_output` 修改或清空。批量 Agent 的反馈按单条结果携带其问题和运行 ID。
- 有编辑权限的用户可用 `PATCH /meetings/{meeting_id}/result` 修订已保存的纪要、约束和争议。提交时检查会议版本，版本变化返回 409。待办由原待办入口管理。
- `GET /meetings/{meeting_id}/export?format=markdown` 下载已保存的纪要、约束和争议，`format=csv` 下载当前账号可见的全部会议待办。接口先检查会议读取权限，再按待办权限筛选。原始转写、音频和附件不进入导出。

## 健康检查与请求关联

| 方法 | 路径 | 状态语义 |
|---|---|---|
| GET | `/live` | 只确认FastAPI进程可以响应，不访问PostgreSQL、Redis或RabbitMQ |
| GET | `/ready` | PostgreSQL或Redis失败返回503；RabbitMQ失败返回200并标记`degraded` |
| GET | `/health` | 兼容旧客户端，状态码和依赖检查与`/ready`一致 |

三项依赖并行检查，单项默认硬超时2秒。公开响应只返回依赖名称、`ok/error/degraded`状态和`latency_ms`，不返回异常原文、连接字符串或密钥。

后端为每次HTTP请求生成唯一的32位十六进制`X-Request-ID`，正常和异常响应会返回该响应头，浏览器也可通过CORS读取。客户端传入的合法ID只作为`correlation_id`。任务响应的`origin_request_id`保留最初创建任务时的服务端ID，重试和派生任务可沿用该ID。

## 输入文件契约

- 文档入口只接受 `txt/md/pdf/docx/csv/xlsx/xlsm`，并联合校验扩展名、Content-Type、大小和实际内容结构；旧版 `.doc`、图片、视频、传感器文件及伪装文件不属于接口能力。
- 音频入口为 `POST /tasks/audio`，表单字段是 `meeting_id` 与 `file`，只接受可由标准库验证的 WAV MIME/RIFF 内容；支持 `Idempotency-Key`。
- 已有证据的会议可用 `GET /meetings/{meeting_id}/audio-candidate` 预览候选，再用 `POST /meetings/{meeting_id}/audio-candidate/{task_id}/apply` 确认替换。确认前继续使用原证据。
- 可用 `DELETE /meetings/{meeting_id}/audio-candidate/{task_id}` 丢弃候选，当前会议证据保持原样。正在正常转写的候选不可丢弃。
- RAG、单条及批量 Agent 的「查看原文」会重新读取授权文档或会议。文档片段通过 `GET /documents/{doc_id}/chunks/{chunk_id}` 获取。原文改动、片段失效或无法唯一定位时，页面显示当前原文预览。
- 文档或 WAV 为空返回 422，超过限制返回 413，扩展名/MIME 不支持返回 415；失败文件不会进入解析或 RabbitMQ。
- 音频证据状态通过会议详情中的 `transcript_status` 返回：`pending/processing/completed/failed`。`transcript_revision` 表示当前证据版本，`transcript_metadata` 保存溯源、安全、复核和索引状态。
- `completed` 只表示转写工作结束，不等于准确率达标或人工审核通过；空转写或全部片段被安全隔离时不会生成可检索文档。
- 发言记录的 `security_status` 为 `passed/warning/quarantined`。授权用户仍可看到 quarantined 片段以便修订，但该片段不进入 Agent/RAG。

## 开发环境 Trace

`trace` Router 仅在 `APP_ENV=development` 或 `test` 注册：

| 方法 | 路径 | 返回 |
|---|---|---|
| GET | `/trace/spans?limit=100` | 最近真实 Agent 节点 Span |
| GET | `/trace/spans/{span_id}` | 单个 Span |
| GET | `/trace/summary` | 有界进程存储的数量、成功率、平均耗时 |

Trace 不持久化，服务重启后清空，当前 Trace Token/成本字段没有真实采集值时仍保持 `0`。Agent 响应中的 `budget_ledger` 是独立的运行级预算快照：供应商返回 usage 时记录真实输入/输出 Token，否则明确保留最坏情况预留值；项目不把估算值伪装成真实成本。

## RAG 请求示例

```http
POST /api/v1/rag/ask
Content-Type: application/json
Authorization: Bearer <token>

{
  "question": "上次评审会议决定了什么？",
  "meeting_id": 12,
  "top_k": 5,
  "use_llm": true
}
```

响应的 `data` 使用 `rag.v1` 契约，重点字段包括：

- `answer`、`chunks`、`citations`；
- `citations` 列出检索证据，`answer_citations` 列出答案实际展示的引用。生成输出引用了未纳入本轮上下文的编号时，返回检索摘录，并在降级原因中标记 `invalid_answer_citations`。
- `retrieval_strategy`、`retrieval_sources`；
- `retrieval_latency_ms`、`generation_latency_ms`、`total_latency_ms`；
- `degradation` 与 `provenance`。

文档上传或重新解析后，如果正文已保存但索引未建成，文档状态为 `index_failed`。授权用户仍可读取文档，也可以通过文档任务入口重新处理。

## Agent 请求示例

```http
POST /api/v1/agents/query
Content-Type: application/json
Authorization: Bearer <token>

{
  "question": "根据会议结论创建 Jira 任务",
  "meeting_id": 12,
  "session_id": "sess_browser_tab",
  "enable_human_in_the_loop": true
}
```

若写工具需要确认，响应会包含 `requires_confirmation`、`confirmation_status` 和 `pending_action`。客户端通过 confirmation 接口批准或拒绝；批准后使用 `/confirmations/resume` 从后端保存的确认快照继续执行。

普通、SSE 最终事件和批量响应都返回 `budget_ledger` 与 `context_manifest`。前者包含模型/节点计数方法、调用前估算、输出预留、供应商实际 usage、累计值与拒绝原因；后者包含上下文来源引用、哈希、优先级、原始/纳入长度、截断与丢弃原因。两者都不包含 Prompt 或证据正文。确认恢复沿用快照中的原 Agent Run 累计预算；预算快照缺失或损坏时拒绝恢复。

## API 暴露原则

生产环境只暴露上面列出的会议业务接口。评估使用离线命令，Embedding、向量存储和内部工作流不单独提供公网调试接口。
