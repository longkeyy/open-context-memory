# 我的记忆与本地推理设计

2026-12-23 · 第一版。面向已登录网页用户，目标是在自己的 default Context 查找、核对、移除已保存的记忆。参考本地黑紫色原型，界面沿用现有账户导航。全局图谱和策略编辑暂不纳入。

## 浏览路径

桌面使用左侧按时间倒序的列表和右侧详情，窄屏从详情返回时保留筛选。搜索正文、实体和来源，按真实记录类型筛选。详情显示内容、类别、时间、来源、同属性历史和一跳关系；缺少来源时明确说明，不编造原文。搜索采用本地文本匹配，不调用模型、不强化权重。列表有分页、空态和失败重试。所有用户内容作为文本渲染。

## 接口与边界

同源 Cookie 会话与 X-OCM: 1。服务端从登录身份确定 uid 和 default，检查主体权限，忽略客户端身份声明。GET /account/memories?q=&kind=&limit=&cursor= 返回 {items,page}。每项 {id,kind,text,createdAt,memoryCategory,source}，source 为显示字符串。kind 为 attribute、relation、action、memory_chunk、entity、uncertainty。GET /account/memories/{id} 返回上述字段及 original（字符串或 null）、history（{id,text,createdAt} 数组）、relations（{from,label,to} 数组）。不返回密钥、文件二进制、向量。跨用户与找不到统一 404。

DELETE /account/memories/{id} 需要 memory:forget，二次确认后仅软删除当前记录和依赖它的派生记忆，属性同时关闭同一作用域下旧版本避免重新出现。保留会话和原始文档，明确提示原文仍可能被检索。并发变更遵循现有分区版本冲突处理。

## 本地 Ollama

Mac 直接通过 http://127.0.0.1:11434/v1 调用兼容接口，先用 qwen3.5:2b 抽取和问答，bge-m3 做中英文向量检索。现有 MEMORY_MODEL_URL、MEMORY_MODEL、MEMORY_EMBED_MODEL 生效，不需要网关密钥。浏览和删除独立于推理。向量仍按查询批量生成，适合小规模验证。公开 Demo 独立使用其现有网关，本机模型不向公网暴露。

## 验收与回退

验证真实注册登录、跨用户隔离、筛选、来源和历史、删除及重新召回，桌面和手机检查布局。用合成样例验证中文抽取与向量检索，避免用户数据进入测试。回退应用到上一个版本并恢复本机服务环境，不回滚用户数据。
