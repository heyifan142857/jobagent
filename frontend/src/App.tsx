import { Navigate, NavLink, Route, Routes } from 'react-router-dom';
import {
  Brain,
  FileText,
  MessageSquare,
  Sparkles,
  Target,
  Wrench,
  Zap,
} from 'lucide-react';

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
  { to: '/chat', label: '智能对话', icon: MessageSquare },
  { to: '/start', label: '一键开始', icon: Zap },
  { to: '/match', label: '岗位匹配', icon: Target },
  { to: '/resume', label: '简历优化', icon: FileText },
  { to: '/interview', label: '模拟面试', icon: Sparkles },
  { to: '/memory', label: '记忆管理', icon: Brain },
  { to: '/tools', label: '工具管理', icon: Wrench },
];

export function App() {
  return (
    <ChatProvider>
      <div className="min-h-screen bg-slate-50">
        <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur">
          <div className="mx-auto w-full max-w-7xl px-4 md:px-6">
            <div className="flex items-center justify-between gap-4 py-3 lg:py-0 lg:h-16">
              <NavLink to="/chat" className="flex shrink-0 items-center gap-2.5">
                <img
                  src="/jobagent-logo.png"
                  alt="JobAgent logo"
                  className="size-9 rounded-xl bg-slate-900 object-cover p-1"
                />
                <div className="flex flex-col">
                  <span className="text-base font-semibold leading-tight tracking-tight text-slate-900">JobAgent</span>
                  <span className="text-xs leading-tight text-slate-500">面向计算机学生的求职练习助手</span>
                </div>
              </NavLink>

              <nav
                aria-label="主导航"
                className="hidden items-center gap-1 lg:flex"
              >
                {navItems.map((item) => (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    className={({ isActive }) =>
                      cn(
                        'flex items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors',
                        isActive
                          ? 'bg-brand-50 text-brand-700'
                          : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
                      )
                    }
                  >
                    <item.icon className="size-4" />
                    {item.label}
                  </NavLink>
                ))}
              </nav>
            </div>

            <nav
              aria-label="移动端主导航"
              className="flex items-center gap-1 overflow-x-auto pb-3 lg:hidden [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
            >
              {navItems.map((item) => (
                <NavLink
                  key={item.to}
                  to={item.to}
                  className={({ isActive }) =>
                    cn(
                      'flex shrink-0 items-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition-colors',
                      isActive
                        ? 'bg-brand-50 text-brand-700'
                        : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900',
                    )
                  }
                >
                  <item.icon className="size-4" />
                  {item.label}
                </NavLink>
              ))}
            </nav>
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl px-4 py-5 md:px-6 md:py-6">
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
    </ChatProvider>
  );
}
