import { useEffect, useState, type FormEvent } from 'react';
import { Eye, EyeOff, Loader2 } from 'lucide-react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';

import { useAuth } from '../lib/authContext';
import { applyAppearanceToDocument, loadSettings } from '../lib/settings';
import { cn } from '../lib/utils';

export function LoginPage() {
  const { user, login, register } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [mode, setMode] = useState<'login' | 'register'>('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const fromState = (location.state as { from?: string } | null)?.from;
  const params = new URLSearchParams(location.search);
  const target = fromState || params.get('redirect') || '/chat';

  useEffect(() => {
    const applySavedAppearance = () => {
      const systemDark =
        typeof window.matchMedia === 'function' && window.matchMedia('(prefers-color-scheme: dark)').matches;
      applyAppearanceToDocument(loadSettings(), systemDark);
    };
    applySavedAppearance();

    if (typeof window.matchMedia !== 'function') return undefined;
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    media.addEventListener?.('change', applySavedAppearance);
    return () => media.removeEventListener?.('change', applySavedAppearance);
  }, []);

  if (user) {
    return <Navigate to={target} replace />;
  }

  async function onSubmit(event: FormEvent) {
    event.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      if (mode === 'login') {
        await login(username.trim(), password);
      } else {
        await register(username.trim(), password, displayName.trim() || undefined);
      }
      void navigate(target, { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="desk-bg flex min-h-dvh flex-col">
      <header className="desk-topbar flex items-center justify-between px-5 py-3.5 sm:px-8">
        <div className="flex items-center gap-2.5">
          <img src="/jobagent-logo.png" alt="JobAgent logo" className="size-7 object-contain" />
          <span className="desk-topbar-brand text-base font-bold">JobAgent</span>
          <span className="desk-pencil-rule ml-1.5 border-l pl-2.5 text-xs">求职练习工作台</span>
        </div>
        <span className="desk-mono desk-muted hidden text-xs sm:inline">简历 / 岗位 / 面试</span>
      </header>

      <main className="flex flex-1 items-center justify-center px-4 py-10 sm:px-8 lg:py-14">
        <div className="grid w-full max-w-[960px] items-center gap-12 lg:grid-cols-[1.1fr_0.9fr] lg:gap-16">
          <section aria-label="简历批改示例" className="desk-resume-sheet hidden px-8 py-9 pl-14 lg:block">
            <span className="desk-paperclip" aria-hidden="true" />
            <span className="desk-pencil-pen" aria-hidden="true" />

            <div className="desk-mono desk-muted flex items-center justify-between text-[11px]">
              <span>简历修改稿.txt</span>
              <span>第 3 次修改</span>
            </div>

            <h2 className="desk-serif mt-7 text-[32px] leading-[1.35] font-semibold">
              把经历写具体，
              <br />
              把优势说清楚。
            </h2>

            <div className="mt-7">
              <p className="desk-mono desk-muted text-[11px]">项目经历 · 修改示例</p>
              <p className="desk-strike mt-3 text-[13px] leading-7">
                负责校园二手交易平台的接口开发，使用 Spring Boot 和 Redis，提升了系统性能。
              </p>
              <p className="mt-2 text-[13.5px] leading-7">
                独立实现 <span className="desk-mark">12 个核心接口</span>，用 Redis 缓存商品列表，平均查询耗时
                <span className="desk-mark">从 180ms 降至 25ms</span>。
              </p>
              <p className="desk-scribble desk-pencil mt-3 ml-8 text-[15px]">有数字，重点一下就清楚了</p>
            </div>

            <div className="desk-pencil-rule mt-8 flex items-end justify-between gap-4 border-t pt-5">
              <ul className="space-y-3 text-xs">
                <li className="flex items-center gap-2.5">
                  <span className="desk-pencil flex size-3.5 shrink-0 items-center justify-center border border-current">
                    <svg viewBox="0 0 12 10" className="size-3" fill="none" aria-hidden="true">
                      <path d="M1 5.2 4.2 8.4 11 1" stroke="currentColor" strokeWidth="1.8" />
                    </svg>
                  </span>
                  <span>简历逐句修改与岗位匹配</span>
                </li>
                <li className="flex items-center gap-2.5">
                  <span className="desk-pencil flex size-3.5 shrink-0 items-center justify-center border border-current">
                    <svg viewBox="0 0 12 10" className="size-3" fill="none" aria-hidden="true">
                      <path d="M1 5.2 4.2 8.4 11 1" stroke="currentColor" strokeWidth="1.8" />
                    </svg>
                  </span>
                  <span>模拟面试追问与复盘记录</span>
                </li>
                <li className="desk-muted flex items-center gap-2.5">
                  <span className="size-3.5 shrink-0 border border-current" aria-hidden="true" />
                  <span>你的下一份 Offer 草稿</span>
                </li>
              </ul>

              <div className="desk-sticker shrink-0 p-1.5 pb-4">
                <span className="desk-tape" aria-hidden="true" />
                <img src="/jobagent-logo.png" alt="" aria-hidden="true" className="size-[72px] object-contain" />
              </div>
            </div>
          </section>

          <section
            aria-label="账号登录"
            className="desk-form-sheet mx-auto w-full max-w-[420px] px-7 py-7 sm:px-9 sm:py-8"
          >
            <div className="relative">
              <div className="desk-form-top flex items-baseline justify-between pb-3">
                <span className="desk-serif text-lg font-bold">JobAgent</span>
                <span className="desk-mono desk-muted text-[11px]">账号通行证</span>
              </div>

              <div className="mt-6">
                <h1 className="desk-serif text-[28px] leading-tight font-semibold">
                  {mode === 'login' ? '登录 JobAgent' : '注册新账号'}
                </h1>
                <p className="desk-muted mt-2 text-xs leading-5 text-pretty">
                  每个账号拥有独立的会话、简历、面试和记忆空间
                </p>
              </div>

              <div className="desk-tabs mt-6 flex gap-7" role="tablist">
                {(['login', 'register'] as const).map((item) => (
                  <button
                    key={item}
                    type="button"
                    role="tab"
                    aria-selected={mode === item}
                    onClick={() => {
                      setMode(item);
                      setError('');
                    }}
                    className="desk-tab cursor-pointer py-2.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-4"
                  >
                    {item === 'login' ? '登录' : '注册'}
                  </button>
                ))}
              </div>

              <form onSubmit={onSubmit} className="mt-6 space-y-5">
                <div>
                  <label htmlFor="auth-username" className="desk-muted mb-1 block text-xs font-medium">
                    用户名
                  </label>
                  <input
                    id="auth-username"
                    type="text"
                    autoComplete="username"
                    value={username}
                    onChange={(e) => setUsername(e.target.value)}
                    required
                    minLength={3}
                    placeholder="3~32 位字母、数字或下划线"
                    className="desk-input py-2 text-[15px]"
                  />
                </div>

                {mode === 'register' ? (
                  <div className="ja-detail-in">
                    <label htmlFor="auth-display-name" className="desk-muted mb-1 block text-xs font-medium">
                      昵称（可选）
                    </label>
                    <input
                      id="auth-display-name"
                      type="text"
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      maxLength={40}
                      placeholder="默认使用用户名"
                      className="desk-input py-2 text-[15px]"
                    />
                  </div>
                ) : null}

                <div>
                  <label htmlFor="auth-password" className="desk-muted mb-1 block text-xs font-medium">
                    密码
                  </label>
                  <div className="relative">
                    <input
                      id="auth-password"
                      type={showPassword ? 'text' : 'password'}
                      autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
                      value={password}
                      onChange={(e) => setPassword(e.target.value)}
                      required
                      minLength={8}
                      placeholder="至少 8 个字符"
                      className="desk-input py-2 pr-10 text-[15px]"
                    />
                    <button
                      type="button"
                      onClick={() => setShowPassword((prev) => !prev)}
                      aria-label={showPassword ? '隐藏密码' : '显示密码'}
                      className="desk-eye-btn absolute top-1/2 right-0 -translate-y-1/2 cursor-pointer p-1.5 focus-visible:outline-2 focus-visible:outline-offset-2"
                    >
                      {showPassword ? (
                        <EyeOff className="size-4" aria-hidden="true" />
                      ) : (
                        <Eye className="size-4" aria-hidden="true" />
                      )}
                    </button>
                  </div>
                </div>

                {error ? (
                  <div role="alert" className="desk-error px-3 py-2.5 text-xs leading-5">
                    {error}
                  </div>
                ) : null}

                <button
                  type="submit"
                  disabled={submitting}
                  className={cn(
                    'desk-submit flex w-full items-center justify-center gap-2 px-4 py-3 text-sm font-semibold',
                    'focus-visible:outline-2 focus-visible:outline-offset-4',
                  )}
                >
                  {submitting ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
                  <span>{mode === 'login' ? '登录' : '注册并登录'}</span>
                </button>
              </form>
            </div>
          </section>
        </div>
      </main>
    </div>
  );
}
