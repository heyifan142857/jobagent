import { Navigate, NavLink, Route, Routes } from 'react-router-dom';

import { ChatProvider } from './lib/chatContext';
import { cn } from './lib/utils';
import { ChatPage } from './pages/ChatPage';
import { HomePage } from './pages/HomePage';
import { InterviewPage } from './pages/InterviewPage';
import { JobMatchPage } from './pages/JobMatchPage';
import { MemoryPage } from './pages/MemoryPage';
import { ResumePage } from './pages/ResumePage';
import { ToolManagementPage } from './pages/ToolManagementPage';

const navItems = [
  { to: '/chat', label: '智能对话' },
  { to: '/start', label: '一键开始' },
  { to: '/match', label: '岗位匹配' },
  { to: '/resume', label: '简历优化' },
  { to: '/interview', label: '模拟面试' },
  { to: '/memory', label: '记忆管理' },
  { to: '/tools', label: '工具管理' },
];

export function App() {
  return (
    <ChatProvider>
      <div className="min-h-screen">
        <div className="mx-auto flex w-full max-w-7xl flex-col gap-6 px-4 py-6 md:px-6 md:py-8">
        <header className="rounded-[36px] border border-white/70 bg-white/75 p-6 shadow-[0_30px_100px_rgba(15,23,42,0.08)] backdrop-blur-xl md:p-8">
          <div className="flex flex-col gap-8 lg:flex-row lg:items-end lg:justify-between">
            <div className="max-w-3xl">
              <div className="mb-5 inline-flex items-center gap-3 rounded-full bg-slate-950 px-4 py-2 text-sm font-medium text-white">
                <img src="/jobagent-logo.png" alt="JobAgent logo" className="size-9 rounded-full bg-white/10 object-cover p-1" />
                JobAgent
              </div>
              <h1 className="text-4xl font-semibold tracking-[-0.06em] text-slate-950 md:text-6xl">
                面向计算机学生的
                <span className="block text-amber-500">求职练习助手</span>
              </h1>
              <p className="mt-4 max-w-2xl text-base leading-7 text-slate-600 md:text-lg">
                直接告诉 Agent 你想做什么，它会自动选择岗位匹配、简历优化或模拟面试，帮你逐步完成求职准备。
              </p>
            </div>

            <div className="grid gap-3 rounded-[28px] bg-slate-950 p-5 text-white shadow-xl shadow-slate-950/15 md:min-w-[280px]">
              <span className="text-xs uppercase tracking-[0.3em] text-white/60">Agent Powered</span>
              <strong className="text-2xl font-semibold">和求职助手聊一聊</strong>
              <p className="text-sm leading-6 text-white/72">
                不需要手动选择流程，Agent 会根据你的描述自动判断并执行最合适的操作。
              </p>
            </div>
          </div>
        </header>

        <nav className="sticky top-3 z-20 flex flex-wrap gap-2 rounded-full border border-white/70 bg-white/85 p-2 shadow-lg shadow-slate-200/60 backdrop-blur-xl">
          {navItems.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === '/'}
              className={({ isActive }) =>
                cn(
                  'rounded-full px-4 py-2.5 text-sm font-medium transition',
                  isActive && item.to === '/chat'
                    ? 'bg-amber-500 !text-white shadow-lg shadow-amber-500/30 hover:!text-white'
                    : isActive
                      ? 'bg-slate-950 !text-white shadow-lg shadow-slate-950/15 hover:!text-white'
                      : 'text-slate-500 hover:bg-slate-100 hover:text-slate-950',
                )
              }
            >
              {item.label}
            </NavLink>
          ))}
        </nav>

        <main>
          <Routes>
            <Route path="/" element={<Navigate to="/chat" replace />} />
            <Route path="/start" element={<HomePage />} />
            <Route path="/match" element={<JobMatchPage />} />
            <Route path="/resume" element={<ResumePage />} />
            <Route path="/interview" element={<InterviewPage />} />
            <Route path="/memory" element={<MemoryPage />} />
            <Route path="/chat" element={<ChatPage />} />
            <Route path="/tools" element={<ToolManagementPage />} />
          </Routes>
        </main>
        </div>
      </div>
    </ChatProvider>
  );
}
