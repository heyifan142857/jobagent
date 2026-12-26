import { lazy, Suspense, useEffect } from 'react';
import { Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom';
import { Brain, FileText, Loader2, LogOut, MessageSquare, Settings, Sparkles, Target, Zap } from 'lucide-react';

import { ChatProvider } from './lib/chatContext';
import { AuthProvider, useAuth } from './lib/authContext';
import { SettingsProvider } from './lib/settings';
import { cn } from './lib/utils';

const ChatPage = lazy(() => import('./pages/ChatPage').then((m) => ({ default: m.ChatPage })));
const LoginPage = lazy(() => import('./pages/LoginPage').then((m) => ({ default: m.LoginPage })));
const SettingsPage = lazy(() => import('./pages/SettingsPage').then((m) => ({ default: m.SettingsPage })));
const HomePage = lazy(() => import('./pages/HomePage').then((m) => ({ default: m.HomePage })));
const InterviewPage = lazy(() => import('./pages/InterviewPage').then((m) => ({ default: m.InterviewPage })));
const JobMatchPage = lazy(() => import('./pages/JobMatchPage').then((m) => ({ default: m.JobMatchPage })));
const MemoryPage = lazy(() => import('./pages/MemoryPage').then((m) => ({ default: m.MemoryPage })));
const ResumePage = lazy(() => import('./pages/ResumePage').then((m) => ({ default: m.ResumePage })));
const navItems = [
  { to: '/chat', label: '智能对话', icon: MessageSquare },
  { to: '/start', label: '一键开始', icon: Zap },
  { to: '/match', label: '岗位匹配', icon: Target },
  { to: '/resume', label: '简历优化', icon: FileText },
  { to: '/interview', label: '模拟面试', icon: Sparkles },
  { to: '/memory', label: '记忆管理', icon: Brain },
  { to: '/settings', label: '系统设置', icon: Settings },
];

function isInsideDropzone(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && Boolean(target.closest('[data-dropzone]'));
}

export function App() {
  return (
    <AuthProvider>
      <AuthenticatedShell />
    </AuthProvider>
  );
}

function AuthenticatedShell() {
  const location = useLocation();
  const { user, loading, logout } = useAuth();

  useEffect(() => {
    function preventOutsideDrop(event: DragEvent) {
      if (!isInsideDropzone(event.target)) {
        event.preventDefault();
      }
    }
    document.addEventListener('dragover', preventOutsideDrop);
    document.addEventListener('drop', preventOutsideDrop);
    return () => {
      document.removeEventListener('dragover', preventOutsideDrop);
      document.removeEventListener('drop', preventOutsideDrop);
    };
  }, []);

  if (loading) {
    return (
      <div
        className="desk-canvas flex min-h-screen items-center justify-center gap-2 text-sm text-[var(--ink-muted)]"
        role="status"
      >
        <Loader2 className="size-4 animate-spin text-brand-500" />
        正在恢复登录状态…
      </div>
    );
  }

  if (!user) {
    return (
      <Suspense fallback={null}>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route
            path="*"
            element={<Navigate to="/login" replace state={{ from: location.pathname + location.search }} />}
          />
        </Routes>
      </Suspense>
    );
  }

  return (
    <SettingsProvider key={user.id}>
      <ChatProvider>
        <div className="desk-canvas min-h-screen">
          <header className="sticky top-0 z-30 border-b border-[var(--paper-border-strong)] bg-[var(--paper-bg)] shadow-[0_2px_0_var(--paper-border)]">
            <div className="mx-auto w-full max-w-7xl px-4 md:px-6">
              <div className="flex items-center justify-between gap-4 py-3 lg:h-16 lg:py-0">
                <NavLink to="/chat" className="group flex shrink-0 items-center gap-2.5">
                  <img
                    src="/jobagent-logo.png"
                    alt="JobAgent logo"
                    className="size-10 object-contain transition-transform duration-300 ease-out group-hover:-translate-y-0.5 group-hover:rotate-[-4deg]"
                  />
                  <div className="flex flex-col">
                    <span className="desk-serif text-lg leading-tight font-bold text-[var(--ink)]">JobAgent</span>
                    <span className="text-xs leading-tight text-[var(--ink-muted)]">面向计算机学生的求职练习助手</span>
                  </div>
                </NavLink>

                <nav aria-label="主导航" className="hidden items-center gap-1 lg:flex">
                  {navItems.map((item) => (
                    <NavLink
                      key={item.to}
                      to={item.to}
                      className={({ isActive }) =>
                        cn(
                          'group flex items-center gap-1.5 rounded-[3px] px-3 py-2 text-sm font-medium transition-colors duration-150',
                          isActive
                            ? 'bg-[var(--paper-subtle)] text-[var(--ink)] ring-1 ring-inset ring-[var(--paper-border-strong)] shadow-[inset_0_-2px_0_var(--color-brand-500)]'
                            : 'text-[var(--ink-soft)] hover:bg-[var(--paper-subtle)] hover:text-[var(--ink)]',
                        )
                      }
                    >
                      <item.icon className="size-4" />
                      {item.label}
                    </NavLink>
                  ))}
                </nav>

                <div className="ml-auto flex shrink-0 items-center gap-2 lg:ml-0">
                  <span className="max-w-28 truncate text-xs font-medium text-[var(--ink-soft)]" title={user.username}>
                    {user.displayName || user.username}
                  </span>
                  <button
                    type="button"
                    onClick={() => void logout()}
                    className="flex items-center gap-1 rounded-[3px] border border-[var(--paper-border)] px-2.5 py-1.5 text-xs text-[var(--ink-muted)] transition-colors hover:border-[var(--paper-border-strong)] hover:bg-[var(--paper-subtle)] hover:text-[var(--ink)]"
                    title="退出登录"
                  >
                    <LogOut className="size-3.5" />
                    退出
                  </button>
                </div>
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
                        'group flex shrink-0 items-center gap-1.5 rounded-[3px] px-3 py-2 text-sm font-medium transition-colors',
                        isActive
                          ? 'bg-[var(--paper-subtle)] text-[var(--ink)] ring-1 ring-inset ring-[var(--paper-border-strong)]'
                          : 'text-[var(--ink-soft)] hover:bg-[var(--paper-subtle)]',
                      )
                    }
                  >
                    <item.icon className="size-4 transition-transform duration-200 group-hover:-translate-y-0.5" />
                    {item.label}
                  </NavLink>
                ))}
              </nav>
            </div>
          </header>

          <main
            className={
              location.pathname === '/resume'
                ? 'mx-auto w-full max-w-[1680px] px-4 py-5 md:px-6 md:py-6 xl:px-8'
                : 'mx-auto w-full max-w-7xl px-4 py-5 md:px-6 md:py-6'
            }
          >
            <div key={location.pathname} className="ja-page-enter">
              <Suspense
                fallback={
                  <div
                    className="flex items-center justify-center gap-2 py-24 text-sm text-[var(--ink-muted)]"
                    role="status"
                  >
                    <Loader2 className="size-4 animate-spin text-brand-500" />
                    页面加载中…
                  </div>
                }
              >
                <Routes>
                  <Route path="/" element={<Navigate to="/chat" replace />} />
                  <Route path="/login" element={<Navigate to="/chat" replace />} />
                  <Route path="/start" element={<HomePage />} />
                  <Route path="/match" element={<JobMatchPage />} />
                  <Route path="/resume" element={<ResumePage />} />
                  <Route path="/interview" element={<InterviewPage />} />
                  <Route path="/memory" element={<MemoryPage />} />
                  <Route path="/chat" element={<ChatPage />} />
                  <Route path="/settings" element={<SettingsPage />} />
                  <Route path="/tools" element={<Navigate to="/settings?tab=tools" replace />} />
                </Routes>
              </Suspense>
            </div>
          </main>
        </div>
      </ChatProvider>
    </SettingsProvider>
  );
}
