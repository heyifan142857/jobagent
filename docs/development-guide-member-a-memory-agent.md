# 记忆模块开发指南

页面操作、请求示例和清空范围见[记忆管理与用户画像](memory-agent-implementation-guide.md)。以下路径相对 `agent-service/app/`。

## 跟踪一次请求

1. `api/routes/runtime.py` 注册记忆路由，`backend_api.py` 处理 HTTP 请求。管理接口由 `_memory_owner` 根据聊天会话解析归属。新接口需要覆盖会话不存在、默认画像和切换画像三种情况。
2. `backend_store.py::load_memory_snapshot` 读取会话、简历、配置和长期画像。`profile_identity.py` 负责归属解析。聊天由 `services/context_factory.py` 恢复上下文，已确认的姓名、技能、城市和岗位可以覆盖旧候选人字段。会话临时目标单独保留。
3. `agent/cross_session_retrieval.py` 按触发条件检索历史，过滤当前会话、其他画像、关闭共享的来源和清空边界之前的记录。未关联会话的面试只进入默认画像检索。结果先按相关度降序，同分时优先较新的更新时间。
4. `agent/context_composer.py` 按阶段组装模型上下文。独立记忆在每次聊天时加载到 `AgentContext.memory_notes`，不进入 `to_dict()` 会话快照。普通聊天保存对话和会话画像，避免用旧快照覆盖长期资料。

## 更新入口

| 来源 | 路径 | 需要保持的行为 |
| --- | --- | --- |
| 简历上传 | `services/upload_service.py` → `services/profile_service.py::apply_resume_updates` | 识别新文件归属、保存资产；开启沉淀时按差异自动写入画像，证据引用 `resume_asset:{id}`。 |
| 聊天 | `agent/multi_agent/memory.py` → `agent/tools/__init__.py` | `profile_update` 阶段只允许 `propose_profile_update`（运行时行为为校验后自动写入）。检查全局与会话 `profile_write` 开关、字段白名单、置信度与内容质量。 |
| 面试复盘 | `backend_api.py::_apply_interview_profile_updates`、`profile_update_quality.py` | 根据关联聊天会话选择画像；开关开启时自动更新结构化薄弱点与摘要，按 `interview_session:{id}` 去重。 |
| 自动写入与去重 | `BackendStore.commit_profile_update_if_changed` | 在同一事务中应用操作、比较结果，值无变化不提交；提交画像与 `user_profile_event` 审计记录。 |
| 历史遗留建议 | `BackendStore.accept_all_pending_profile_updates` / `accept_pending_profile_update` | 仅用于处理升级前的 pending 数据；一键全部写入或逐条处理，旧值冲突时跳过并保留。 |
| 手动编辑 | `BackendStore.edit_profile_fields` | 按字段校验 `expectedValue`，整批提交或回滚。更新 `sourceMap`、`updatedAt` 和审计记录。 |
| 独立记忆与清空 | `memory_notes`、`change_memory_note`、`clear_long_term_memory` | 按画像操作。独立记忆不复制进摘要，清空时保留原始记录并更新检索边界。 |

注意同名函数的区别。聊天工具 `_run_propose_profile_update` 在通过质量门且开关开启时会直接调用 `commit_profile_update_if_changed` 写入；存储层 `BackendStore.propose_profile_update` 只构建事件对象，不单独落 pending。`create_pending_profile_update` 与 accept/reject 接口保留用于兼容历史数据。

## 新增画像字段

- 检查 `BackendStore` 的默认值、合并、清洗、允许路径和批量编辑类型校验。兼容没有该字段的历史记录。
- 同时检查用户手动编辑、助手建议和上下文展示的权限范围。聊天建议还有 `CHAT_PROFILE_UPDATE_PATHS` 等限制。工具输出的线索不能直接当成用户确认。
- 涉及派生字段时，检查两个方向。写入 `memorySummaryStructured` 会生成文本摘要；替换文本摘要会更新结构化版本。写入 `interviewWeakPointItems` 会刷新活动薄弱点标签。
- 前端检查 `frontend/src/lib/types.ts`、`lib/api.ts`、`pages/MemoryPage.tsx`、`components/PendingUpdateCard.tsx`。独立记忆使用 `components/MemoryNotes.tsx`。
- 新增缓存时明确它是否应该被清空、是否允许跨会话使用，以及如何处理已在运行的请求。

## 回归验证

从仓库根目录运行。下面的命令使用已安装依赖的环境。关闭模型密钥可避免使用项目本地配置的模型服务。

```bash
(cd agent-service && LLM_API_KEY='' python -m pytest -q \
  tests/test_memory_profile.py tests/test_services_layer.py \
  tests/test_profile_identity.py tests/test_profile_isolation.py \
  tests/test_chat_profile_update.py tests/test_memory_context_agent.py \
  tests/test_cross_session_profile_filter.py tests/test_cross_session_retrieval.py \
  tests/test_working_memory.py tests/test_multi_agent.py)
(cd frontend && npm run typecheck && npm test -- src/pages/MemoryPage.test.tsx)
```

使用临时数据库验证清空。检查同一人的新会话能读到已确认字段，其他人读不到；旧建议不能覆盖手动改动；批量保存冲突后没有部分事件；清空后原始会话仍在，新会话检索不到旧记录。不要用真实用户资料做破坏性测试。
