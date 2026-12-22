# Open Context Memory

[项目官网](https://open-context-memory.github.io/) · [GitHub 仓库](https://github.com/open-context-memory/open-context-memory)

面向小规模自托管的 Agent Memory 兼容服务。使用 Python 3.12。REST 与 MCP 共享身份、会话、知识图和文件处理队列。设计及证据见 [spec](spec_agent_memory.md)。本项目独立实现，未获官方兼容认证。

## 浏览器账号

启动后打开 http://127.0.0.1:18120/ 。注册使用邮箱和两次密码，无邮件验证。邮箱仅作账号名。每个账号自动创建独立用户，Context 为 default，浏览器密钥为 writer。登录后可显示、复制或轮换密钥。轮换后旧密钥立即失效，其他独立密钥不变。浏览器会话持续 12 小时。

开放服务即开放注册。浏览器账号的 API Key 另存加密副本以供再次查看。请保护并备份身份库和相邻的 memory.db.fernet 文件。使用 HTTPS 反向代理时设置 MEMORY_SECURE_COOKIE=1。根路径在浏览器中显示页面，普通 JSON 请求仍返回服务状态。

## 我的记忆

登录后打开「我的记忆」，按内容、来源或实体搜索，点选属性、关系、事件、原文、实体或待确认记录。网页账号按主体权限访问自己的 default 分区，独立 API Key 的权限与网页会话分开。删除是软删除，相关旧版本和有明确依赖的派生记录也会退出当前检索。会话和文档原件仍保留。新上传文档可定位到提取片段，旧记录缺少定位信息时仅显示来源。见 [设计文档](docs/memory-browser.md)。

### 本机 Ollama

确保 Ollama 已运行并已有对应模型。启动应用前设置以下环境变量，关闭已有模型网关的密钥。Docker Desktop 连接宿主机时将 127.0.0.1 替换为 host.docker.internal。

```bash
export MEMORY_PROVIDER=ollama
export MEMORY_MODEL_URL=http://127.0.0.1:11434/v1
export MEMORY_MODEL=qwen3.5:2b
export MEMORY_EMBED_MODEL=bge-m3
unset MEMORY_MODEL_KEY
```

抽取请求使用 JSON 模式，聊天请求保持文本。浏览、筛选、删除无需模型在线。当前向量检索按请求计算候选向量。

## Docker Quickstart

只需要 Git 和带 Compose v2（支持 --wait）的 Docker。默认使用 SQLite 和离线检索。

```bash
git clone https://github.com/open-context-memory/open-context-memory.git
cd open-context-memory
./quickstart.sh
. ./.quickstart.env
```

出现 `Recall OK: The launch codename is Kingfisher.` 表示验证成功。首次启动会为 demo 用户的 quickstart Context 创建 writer 密钥，三个客户端变量保存在本机 .quickstart.env（权限 600，已忽略）。重复运行复用该密钥和示例记忆。修改监听地址后同步修改凭据文件中的 URL。若删除了卷或撤销了密钥，请移走旧凭据文件，并使用下方手动签发流程。停止用 `docker compose down`，再次启动用 `docker compose up -d --wait`。

也可单独使用 Docker，以下与 Compose 二选一，数据卷独立。

```bash
docker build -t open-context-memory:local .
docker run -d --name open-context-memory -p 127.0.0.1:18120:8080 -v open-context-data:/data open-context-memory:local
docker exec open-context-memory python auth.py create alice my_project laptop --role writer
```

## 手动部署与自定义用户

在本目录执行以下命令。默认监听本机 18120，先确认端口可用。远程客户端可通过 HTTPS 反向代理访问，代理需保留 Authorization，允许 /mcp 的 POST 与事件流。

```bash
cp .env.example .env
docker compose up -d --build
curl -fsS http://127.0.0.1:18120/api/v1/health
export SURREAL_MEMORY_URL=http://127.0.0.1:18120
export SURREAL_MEMORY_CONTEXT_ID=my_project
SURREAL_MEMORY_API_KEY="$(docker compose exec -T memory python auth.py create alice "$SURREAL_MEMORY_CONTEXT_ID" laptop)"
export SURREAL_MEMORY_API_KEY
```

首次签发仅显示一次明文，请保存到密钥管理器。命令替换将其放入当前 shell。第二个用户可在独立终端把 alice 换成 bob。Context 可自定义，建议使用字母、数字、下划线或短横线。同一用户和 Context 的不同键名共享一个分区。更换任一维度得到独立分区。重用完全相同的用户名、Context 和键名会报冲突。管理员仅管理本分区。签发普通客户端时在 create 命令最后加 --role writer 或 --role reader。writer 可写入、上传和聊天，删除与遗忘需要 memory:forget，替换文件还需 memory:write，维护需要 admin。reader 可搜索及读取原文。三档均可签发自身权限以内的新键。撤销单个键不会撤销它此前签发的其他键。

```bash
api="$SURREAL_MEMORY_URL/api/v1/$SURREAL_MEMORY_CONTEXT_ID"
curl -fsS -H "Authorization: Bearer $SURREAL_MEMORY_API_KEY" "$api/me"
curl -fsS -H "Authorization: Bearer $SURREAL_MEMORY_API_KEY" "$api/facts" --json '{"text":"Alice is the CTO.","infer":"full"}'
curl -fsS -H "Authorization: Bearer $SURREAL_MEMORY_API_KEY" "$api/query" --json '{"query":"Alice"}'
curl -fsS -H "Authorization: Bearer $SURREAL_MEMORY_API_KEY" -F file=@README.md "$api/documents"
```

POST /keys/{name}/rotate 返回新 key，旧键不能再发起请求。DELETE /keys/{name} 撤销。停机使用 docker compose down，保留 data 卷。升级前停机备份卷和外部数据库，回滚时恢复相同版本代码和对应快照。不要删除 data 卷，使用 SurrealDB 时密钥映射也在此卷。更改存储后端不会迁移旧记忆。

## 客户端

Python 安装 surrealdb[memory] 后按 [sdk_smoke.py](sdk_smoke.py) 的 connect() 使用三个变量。直接执行脚本会启动独立临时测试服务。MCP 使用 Streamable HTTP，URL 为 SURREAL_MEMORY_URL 后接 /mcp，Authorization 为 Bearer 加空格和 SURREAL_MEMORY_API_KEY。Context 由键确定，显式 context_id 必须匹配。若客户端不支持变量替换，请在客户端安全配置中填入实际值。示例适用于支持 env 插值的客户端。

```json
{"mcpServers":{"memory":{"type":"http","url":"${env:SURREAL_MEMORY_URL}/mcp","headers":{"Authorization":"Bearer ${env:SURREAL_MEMORY_API_KEY}"}}}}
```

工具包括 remember、recall、context、reflect、forget、upload、inspect。先 POST /scopes 提交 {"path":"org/team"}，写入带 scopes，读取带 lens。范围仅作分区内过滤，不能用于隔离互不信任的用户。文件通过 multipart 或 MCP bytes_base64 上传，支持 UTF-8 文本、HTML、PDF 文本层、DOCX、PPTX、ODT，最大 8 MiB。轮询 GET /documents/{id} 或 inspect 的 document: 加返回的 id，状态为 queued、ready 或 failed。失败可 PUT 替换。无 OCR。

## 数据库和模型

开箱使用 SQLite。若需 SurrealDB 图查询，先在持久化的专用 4.x 实例执行 [schema.surql](schema.surql)，再填写 .env 的 SURREALDB_URL、SURREALDB_USER、SURREALDB_PASS、SURREALDB_NS 和 SURREALDB_DB，重建服务。URL 为容器可访问的 HTTP 根地址。不要把内存实例当作长期存储。配置 SURREALDB_URL 后，SurrealDB 统一保存账号、凭证、授权、会话、记忆分区和图投影，服务运行不再读写 SQLite。浏览器密钥解密仍需卷中的 memory.db.fernet。升级前按下方迁移说明处理原有账号。可信管理员可用 schema 末尾的查询遍历关系。直接访问数据库可看到所有用户和历史值。检索在应用内执行，单分区整体读取和写回，大文件与大量记录会受到数据库请求大小及内存限制，建议单副本运行。并发版本冲突返回 409，重新读取后重试。

默认离线运行，中英文规则抽取、BM25、词频余弦和一跳图召回。配置 MEMORY_MODEL_URL（含 /v1）、MEMORY_MODEL_KEY 和 MEMORY_MODEL 启用兼容 Chat Completions 的事实抽取、反思与回答。配置 MEMORY_EMBED_MODEL 启用 embeddings，查询时会把候选文本和查询发送给该服务。无模型时回答是带来源的摘录。MEMORY_JUDGE_PATTERN 启用单条文本写入的正则审核。

## 兼容范围和验证

| 范围 | 实现与差异 |
|---|---|
| 记忆与检索 | 支持 facts、批量、会话、query、context、chat、lookup、实体历史和邻域。评分和冲突规则独立实现，未复现四层路由、重排序、完整时态和推理策略。SSE 在生成完成后分帧。 |
| 文档 | 异步分块、抽取、关键词、原文、查询和替换。关键词使用文本匹配，hybrid_graph 回退到 hybrid。队列按用户轮询，单进程串行处理。 |
| 维护 | 支持追踪、审核、遗忘、过期和衰减等操作。审计仅覆盖部分成功请求。清除按词匹配并清空该分区追踪，不保证清除所有语义相关数据及备份。先用 dryRun。 |
| 权限 | 用户分区、三档角色与 OAuth/API Key 权限。未实现跨主体委托、任意路径授权、Cloud 控制台或 gRPC。按路径的细粒度授权会拒绝。幂等缓存针对数据接口，密钥管理除外，删除时会失效。 |
| 测试边界 | 覆盖本地 HTTP、MCP、官方 Python SDK 常用操作和 SurrealDB 存储。未验证在线模型、全部官方客户端及逐字段一致性。 |

```bash
uv sync --frozen
uv run pytest -q
uv run --with 'surrealdb[memory]' python sdk_smoke.py
```

SurrealDB 测试需独立空测试库，先执行 schema.surql 并导出 TEST_SURREALDB_URL 和 SURREALDB_USER、SURREALDB_PASS。测试会写入随机隔离分区。无 Docker 时可用 uv run python auth.py create alice my_project laptop 和 uv run uvicorn service:app --port 18120，本地默认文件为 memory.db。

## OAuth 授权与撤销

在「访问管理」中切换 API 密钥和已授权应用。浏览器账号使用 default Context。轮换密钥时可更改权限。应用只能收窄已获权限，增加权限需重新走授权流程。撤销应用后其旧访问令牌和刷新令牌无法发起新请求，独立 API Key 不受影响。同一账号对同一客户端和资源再次同意会覆盖原授权。

- 默认服务来源为 `http://127.0.0.1:18120`。外部部署设置 `OCM_PUBLIC_URL=https://memory.example.org`，不带路径，同时设置 `MEMORY_SECURE_COOKIE=1`。使用 HTTPS 代理，转发 /.well-known/、/oauth/、/account/、/ui/、/、/mcp 和 /api/v1/，并限制注册请求速率。
- 支持公共客户端动态注册 POST /oauth/register，提供 client_name、redirect_uris 和 token_endpoint_auth_method=none。回调地址须为 HTTPS 或回环 HTTP。应用名称由客户端声明，授权前核对回调地址。
- 从 /.well-known/oauth-authorization-server 发现端点。授权码流程使用 S256 PKCE 和一次性 state。请求授权、换码和刷新时使用同一个 resource（服务来源加 /mcp 或 /api/v1）。授权码有效 90 秒，访问令牌最长一小时，授权最长 30 天，刷新时替换令牌。授权和令牌不跨资源通用。
- memory:read 必选，memory:write 用于写入、上传和持久化反思，memory:forget 用于遗忘和删除。管理权限不能通过 OAuth 获取。API Key 与 OAuth 共用权限检查，API Key 可通过 POST /keys 的 scopes 数组进一步限定。

## 从 SQLite 迁移到独立 SurrealDB 4.x

先停止所有写入并备份。准备空的目标库，执行 schema.surql。配置 SURREALDB_URL、SURREALDB_USER、SURREALDB_PASS、SURREALDB_NS、SURREALDB_DB 到进程环境，确保原密钥文件位于 MEMORY_DB 对应路径加 .fernet 的位置。以下命令在项目目录执行，按实际路径替换。

```sh
export MEMORY_DB=/data/memory.db
uv run python migration.py --source "$MEMORY_DB"
uv run python migration.py --source "$MEMORY_DB" --apply
```

预检只统计来源。应用时检查空目标、校验浏览器解密密钥，并读回比对。迁移期间勿启动服务，失败使用新的空目标重试。重启时保留同一套环境变量与解密密钥。回滚时停服，取消 SURREALDB_URL，再恢复原 SQLite 备份。切换后新增的写入需另行保留。若之前已经将记忆放在 SurrealDB 而身份仍在 SQLite，请先在隔离库验证并分别迁移，工具不合并已有目标。结构依据见 [设计说明](spec_agent_memory.md)。

### 模型抽取容错

系统从模型输出中识别唯一的 triples 数组，允许前后说明、Markdown 围栏、字符串中的换行和多余尾逗号。Pydantic 校验实体、属性、动作、关系、分类和时间。若输出截断、含多个候选或校验失败，重新发送原文及简短的格式错误提示。MEMORY_EXTRACTION_RETRIES 默认 1，范围 0 至 2，按每次抽取计算。重试可能增加模型费用和延迟。网络故障和调用方直接传入的 triples 不触发格式重试。最终失败返回 502，文档任务标记失败，日志仅记录尝试次数。有效的空数组仍沿用原文保存逻辑。
