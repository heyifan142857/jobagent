# JobAgent 前端

React 19、TypeScript、Vite 和 Tailwind CSS。后端运行在 FastAPI 上，安装与启动见[仓库 README](../README.md)。

## 本地启动

先启动后端，再从仓库根目录运行：

```bash
cd frontend
npm ci
npm run dev
```

打开 Vite 输出的地址，通常是 `http://localhost:5173`。根路径跳转至 `/chat`。若聊天请求失败，先访问 `http://127.0.0.1:8000/health` 检查后端。

- 开发模式使用相对路径 `/api`。在 `frontend/.env` 设置 `VITE_PROXY_TARGET` 可以更改 Vite 的代理目标，默认值为 `http://127.0.0.1:8000`。
- 生产构建默认使用同源 `/api`。分开部署时设置 `VITE_API_BASE_URL` 为后端地址，不要再追加 `/api`。修改环境变量后重启开发服务器或重新构建。
- 可选语音配置见 [.env.example](.env.example)。`VITE_*` 值会进入浏览器，不能用来保管服务端密钥。

## 页面与请求

| 入口 | 调试位置 |
| --- | --- |
| `/chat` | `src/pages/ChatPage.tsx` 处理消息和流式事件，`src/features/chat/components/AgentTraceBlock.tsx` 展示执行过程。 |
| `/memory` | `src/pages/MemoryPage.tsx` 管理画像、建议与历史，`src/components/MemoryNotes.tsx` 管理独立记忆。 |
| `/start`、`/match`、`/resume`、`/interview` | 一键流程和各业务页面。 |
| `/tools` | 工具和知识库管理入口。设置页版本会将该路径重定向到 `/settings?tab=tools`。 |

路由注册见 [App.tsx](src/App.tsx)。请求封装在 [api.ts](src/lib/api.ts)，类型在 [types.ts](src/lib/types.ts)。聊天状态由 [chatContext.tsx](src/lib/chatContext.tsx) 维护。聊天会话编号和面试编号用途不同，管理长期画像时应传聊天会话编号。

## 验证

在 `frontend/` 执行：

```bash
npm run typecheck
npm test
npm run build
```

只检查记忆页可运行 `npm test -- src/pages/MemoryPage.test.tsx`。手动验证时，先使用测试简历创建会话，检查待确认建议、保存冲突和切换会话后的归属。清空操作不可撤销，范围见[记忆管理说明](../docs/memory-agent-implementation-guide.md)。
