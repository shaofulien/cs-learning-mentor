import React, { useState } from 'react';
import { Brain, Download, Moon, ShieldCheck, Sun } from 'lucide-react';
import { api } from '../api';

interface Props {
  theme: 'dark' | 'light';
  onToggleTheme: () => void;
  onSuccess: (username: string) => void;
  canInstallPwa?: boolean;
  onInstallPwa?: () => void;
}

export const LoginView: React.FC<Props> = ({
  theme,
  onToggleTheme,
  onSuccess,
  canInstallPwa,
  onInstallPwa,
}) => {
  const [username, setUsername] = useState('shaofu');
  const [password, setPassword] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const res = await api.login(username.trim(), password);
      onSuccess(res.username);
    } catch (err) {
      setError(err instanceof Error ? err.message : '登入失敗');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="min-h-full flex flex-col items-center justify-center p-6 relative"
      style={{ background: 'var(--bg-canvas)' }}
    >
      <div className="fixed top-4 right-4 flex items-center gap-1.5 pwa-safe-top">
        {canInstallPwa && onInstallPwa && (
          <button
            type="button"
            onClick={onInstallPwa}
            className="notion-outline-btn px-2.5 py-1.5 text-[12px]"
            title="安裝 CS Mentor 為獨立 App"
          >
            <Download size={13.5} />
            <span>安裝 App</span>
          </button>
        )}
        <button
          onClick={onToggleTheme}
          className="notion-ghost-btn p-2"
          title="切換深／淺色外觀"
        >
          {theme === 'dark' ? <Sun size={17} /> : <Moon size={17} />}
        </button>
      </div>

      <div className="w-full max-w-[340px]">
        <div className="flex flex-col items-start mb-7">
          <div
            className="w-10 h-10 rounded-[8px] flex items-center justify-center mb-4 border"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-subtle)',
              color: 'var(--accent-cyan)',
            }}
          >
            <Brain size={20} strokeWidth={1.85} />
          </div>
          <h1
            className="text-[22px] font-semibold tracking-tight"
            style={{ color: 'var(--text-primary)' }}
          >
            登入 CS Learning Mentor
          </h1>
          <p className="text-[13px] mt-1" style={{ color: 'var(--text-secondary)' }}>
            心智模型建構、費曼檢驗與長期記憶工作區
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-3.5">
          <div>
            <label
              htmlFor="login-username"
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              帳號
            </label>
            <input
              id="login-username"
              name="username"
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              autoComplete="username"
              required
              className="notion-input w-full px-3 py-2 text-[14px]"
            />
          </div>

          <div>
            <label
              htmlFor="login-password"
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              密碼
            </label>
            <input
              id="login-password"
              name="password"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
              required
              placeholder="輸入登入密碼..."
              className="notion-input w-full px-3 py-2 text-[14px]"
            />
          </div>

          {error && (
            <div
              className="text-[12.5px] px-3 py-2 rounded-[6px]"
              style={{
                background: 'var(--tag-red-bg)',
                color: 'var(--accent-coral)',
              }}
            >
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={loading}
            className="notion-primary-btn w-full py-2 text-[14px] mt-1"
          >
            {loading ? '驗證中...' : '繼續進入工作區'}
          </button>
        </form>

        <div
          className="mt-7 pt-4 border-t flex items-center gap-2 text-[12px]"
          style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-muted)' }}
        >
          <ShieldCheck size={14} style={{ color: 'var(--accent-emerald)' }} className="shrink-0" />
          <span>HttpOnly Session · Sandboxed ACP 隔離保護</span>
        </div>
      </div>
    </div>
  );
};
