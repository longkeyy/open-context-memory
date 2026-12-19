# 自托管 Agent Memory 接口实现

按用户提供的 REST（2026-12-02）、MCP（2026-11-26）及 [Agent guide](https://surrealdb.com/docs/agent-memory/reference/agents) 实现。目标为客户端更换连接配置后在本机使用。对照 [showcase](https://github.com/surrealdb/datasets/tree/main/public/datasets/agent-memory) 只能确定输出模型。以下为独立设计。

- 身份由服务端从密钥摘要解析为用户、Context、角色和键名。所有读写先解析身份，REST 校验路径，MCP 校验显式上下文。跨用户共享默认关闭。
- 用户与 Context 组成独立分区。会话包含有序发言，发言和文件块提供来源。事实记录含实体、属性、关系、已知时间、有效期和替代关系。关系引用主体与目标，矛盾单列。文档保存原文和片段，追踪保存请求类型和结果引用。
- REST 和 MCP 共享调度和存储。单分区按版本提交，失败不写入。SQLite 保存密钥，分区可放 SurrealDB。小规模部署优先，整分区读写存在容量限制。
- 验收包含双用户同名 Context、错误密钥与上下文、换钥、幂等和冲突、会话与文档、MCP 协议、持久化和重启。闭源模型输出及托管平台后台行为无法由接口推定。
