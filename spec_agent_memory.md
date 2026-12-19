# 自托管 Agent Memory 接口实现

按用户提供的 REST（2026-12-02）、MCP（2026-11-26）及 [Agent guide](https://surrealdb.com/docs/agent-memory/reference/agents) 实现。目标为客户端更换连接配置后在本机使用。对照 [showcase](https://github.com/surrealdb/datasets/tree/main/public/datasets/agent-memory) 只能确定输出模型。以下为独立设计。

- 服务端根据 API Key 摘要或 OAuth 令牌摘要确认用户、Context 和有效权限。所有读写先解析身份，REST 校验路径，MCP 校验显式上下文。跨用户共享默认关闭。
- 用户与 Context 组成独立分区。会话包含有序发言，发言和文件块提供来源。事实记录含实体、属性、关系、已知时间、有效期和替代关系。关系引用主体与目标，矛盾单列。文档保存原文和片段，追踪保存请求类型和结果引用。
- REST 和 MCP 共享调度和存储。单分区按版本提交，失败不写入。配置 SURREALDB_URL 时身份和记忆统一使用 SurrealDB，浏览器解密密钥文件独立存放。小规模部署优先，整分区读写存在容量限制。
- 验收包含双用户同名 Context、错误密钥与上下文、换钥、幂等和冲突、会话与文档、MCP 协议、持久化和重启。闭源模型输出及托管平台后台行为无法由接口推定。

## 存储依据与边界

| 设计 | 依据与取舍 |
|---|---|
| 实体、属性、关系 | [官方样例说明](https://github.com/surrealdb/datasets/blob/main/public/datasets/agent-memory/readme.md) 描述 API 快照，Pompeii 展示带来源的图边，Robin Hood 展示有时限的属性。样例没有披露内部表。 |
| 会话、文件、追踪 | 来自 [REST 接口](https://surrealdb.com/docs/agent-memory/reference/rest-api) 的输入输出。MCP 和 REST 经同一 dispatch 处理。 |
| 身份与授权 | 本项目设计。iam_web_accounts 用邮箱定位随机 uid。iam_web_sessions 和 iam_keys 保存凭证摘要。iam_principals 限制权限上限，iam_oauth_clients、iam_oauth_pending、iam_oauth_grants 和 iam_oauth_tokens 分别记录客户端、待确认请求、授权和令牌。浏览器密钥的另一个副本使用独立文件中的密钥加密。 |
| 身份写入 | identity.py 直接查询 SurrealDB 各表的 entry 字段，每条记录使用自然键的摘要作 ID。iam_meta:version 用于事务提交时检测竞争。并发写入可能收到 409，适合小规模使用。 |
| 记忆与图 | user_id 和 context_id 映射到 memory_partition 的记录 ID，payload 是 Base64 编码的 JSON，不提供加密。memory_entity、memory_attribute、memory_relation 为同一事务生成的查询投影。记忆列表和评分仍在 Python 执行，单条变更可能触发全分区写回及图重建。直接修改投影会被覆盖。 |
| 部署 | 配置 SURREALDB_URL 后，账号和记忆共用一个 SurrealDB。未配置时仅用 SQLite 便于离线演示。不要在两个后端并行写入。 |

## 如何选择记忆

[官方分类](https://surrealdb.com/docs/agent-memory/learn/mental-model/memory-categories) 区分会话原文、身份、知识、临时上下文、指令和不确定信息。[Ingest judge](https://surrealdb.com/docs/agent-memory/learn/operations/ingest-judge) 可选检查输入和抽取结果。[记忆生命周期](https://surrealdb.com/docs/agent-memory/learn/mental-model/memory-lifecycle) 将事实替代、重要性衰减和遗忘分开。[配置](https://surrealdb.com/docs/agent-memory/reference/configuration) 支持为抽取和审核阶段追加指导。

当前 MCP 由调用方选择何时 remember。infer=none 仍会保存原文，preview 仅预览，full 会保存会话内容并尝试抽取。chat 自动写入双方发言。MEMORY_JUDGE_PATTERN 仅对单条 facts 的 full/none 执行正则暂存，暂存含原文。不可用它代替全链路脱敏。当前没有自动判断长期价值的独立步骤。

建议后续在任何持久化及向模型发送前执行明确拒记和敏感信息过滤，然后按用户指令、跨会话复用价值、来源可靠性、有效期限决定去留。临时任务只进入短期记忆，明确更正关闭旧值，不确定推测等待确认。只在需要时保留来源，避免会话、审计和派生结果绕过拒记。这部分为建议，尚未实现。
