import React, { useEffect, useState } from 'react';
import { CheckCircle2, Download, KeyRound, Mic, RefreshCw, ShieldCheck, Smartphone, X } from 'lucide-react';
import { api } from '../api';
import type { PwaInstallState } from '../hooks/usePwaInstall';
import type { AgyModel, MetaInfo } from '../types';

interface Props {
  meta: MetaInfo;
  theme: 'dark' | 'light';
  pwa?: PwaInstallState;
  onToggleTheme: () => void;
  onUpdatedMeta: () => Promise<void>;
  onClose: () => void;
}

export const SettingsModal: React.FC<Props> = ({
  meta,
  theme,
  pwa,
  onToggleTheme,
  onUpdatedMeta,
  onClose,
}) => {
  const [models, setModels] = useState<AgyModel[]>([]);
  const [teacherModel, setTeacherModel] = useState(meta.settings.teacher_model);
  const [assessorModel, setAssessorModel] = useState(meta.settings.assessor_model);
  const [voiceMode, setVoiceMode] = useState(meta.settings.voice_mode);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState('');

  const [curPw, setCurPw] = useState('');
  const [newPw, setNewPw] = useState('');
  const [pwMsg, setPwMsg] = useState('');

  const loadModels = async (refresh = false) => {
    try {
      const res = await api.getModels(refresh);
      setModels(res.models);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadModels(false);
  }, []);

  const handleSaveSettings = async () => {
    setSaving(true);
    setMsg('');
    try {
      await api.updateSettings({
        teacher_model: teacherModel,
        assessor_model: assessorModel,
        voice_mode: voiceMode,
      });
      await onUpdatedMeta();
      setMsg('設定已儲存');
    } catch (err) {
      setMsg(err instanceof Error ? err.message : '儲存失敗');
    } finally {
      setSaving(false);
    }
  };

  const handleChangePw = async (e: React.FormEvent) => {
    e.preventDefault();
    setPwMsg('');
    try {
      await api.changePassword(curPw, newPw);
      setCurPw('');
      setNewPw('');
      setPwMsg('密碼已更新並刷新 Session');
    } catch (err) {
      setPwMsg(err instanceof Error ? err.message : '修改失敗');
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="notion-modal w-full max-w-xl max-h-[90vh] overflow-y-auto p-6 space-y-5">
        <div className="flex items-center justify-between">
          <h2 className="text-[17px] font-semibold">工作區與模型設定</h2>
          <button
            onClick={onClose}
            aria-label="關閉設定視窗"
            className="notion-ghost-btn p-1.5"
          >
            <X size={16} />
          </button>
        </div>

        {/* Security Status */}
        <div
          className="rounded-[8px] p-3.5 text-[12.5px] space-y-1"
          style={{ background: 'var(--bg-sidebar)' }}
        >
          <div
            className="font-medium flex items-center gap-1.5"
            style={{ color: 'var(--accent-emerald)' }}
          >
            <ShieldCheck size={14} /> Sandboxed ACP 隔離保護運作中
          </div>
          <div style={{ color: 'var(--text-secondary)' }}>
            空工作目錄 · 權限策略 <code className="font-mono-tech">deny_all</code> · 已攔截請求{' '}
            <span className="font-mono-tech">{meta.security.denied_permission_count}</span> 次
          </div>
          <div style={{ color: 'var(--text-muted)' }}>
            本機語音引擎：{meta.whisper_available ? 'faster-whisper (zh-TW/en) 可用' : '僅瀏覽器 Web Speech'}
          </div>
        </div>

        {/* PWA Desktop / Mobile App Install Status */}
        {pwa && (
          <div
            className="rounded-[8px] p-3.5 text-[12.5px] flex items-center justify-between gap-3"
            style={{ background: 'var(--bg-sidebar)' }}
          >
            <div className="space-y-0.5 min-w-0">
              <div
                className="font-medium flex items-center gap-1.5"
                style={{ color: 'var(--text-primary)' }}
              >
                <Smartphone size={14} style={{ color: 'var(--accent-cyan)' }} />
                <span>PWA 桌面與手機獨立應用程式</span>
              </div>
              <div style={{ color: 'var(--text-secondary)' }}>
                {pwa.isStandalone
                  ? '目前已以獨立 App 視窗模式執行（支援全螢幕與安全邊距）'
                  : pwa.canPromptInstall
                  ? '支援一鍵安裝至桌面或手機主畫面，隱藏瀏覽器網址列'
                  : pwa.isIosManualInstall
                  ? 'iPhone / iPad 可透過 Safari「分享 → 加入主畫面」安裝為全螢幕 App'
                  : '可從瀏覽器網址列右側安裝圖示或選單「安裝應用程式／加入主畫面」啟動獨立視窗'}
              </div>
            </div>
            {pwa.isStandalone ? (
              <span
                className="notion-pill shrink-0"
                style={{ background: 'var(--tag-green-bg)', color: 'var(--accent-emerald)' }}
              >
                <CheckCircle2 size={12} /> 已安裝啟用
              </span>
            ) : (pwa.canPromptInstall || pwa.isIosManualInstall) ? (
              <button
                type="button"
                onClick={() => pwa.triggerInstall()}
                className="notion-primary-btn px-3 py-1.5 text-[12.5px] shrink-0"
              >
                <Download size={13} /> 安裝 App
              </button>
            ) : null}
          </div>
        )}

        {/* Models & Appearance */}
        <div className="space-y-3.5">
          <div className="flex items-center justify-between">
            <h3 className="text-[12.5px] font-medium" style={{ color: 'var(--text-secondary)' }}>
              Teacher / Assessor 雙模型分工
            </h3>
            <button
              onClick={() => loadModels(true)}
              className="notion-ghost-btn px-2 py-0.5 text-[12px]"
            >
              <RefreshCw size={11.5} /> 重新整理清單
            </button>
          </div>

          <div>
            <label
              htmlFor="setting-teacher-model"
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              Teacher 教學模型（即時串流）
            </label>
            <select
              id="setting-teacher-model"
              name="teacher_model"
              value={teacherModel}
              onChange={(e) => setTeacherModel(e.target.value)}
              className="notion-input w-full px-3 py-2 text-[13px]"
            >
              {models.length === 0 && <option value={teacherModel}>{teacherModel}</option>}
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.id})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="setting-assessor-model"
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              Assessor 背景評分模型（原話證據核對＋±1 限幅）
            </label>
            <select
              id="setting-assessor-model"
              name="assessor_model"
              value={assessorModel}
              onChange={(e) => setAssessorModel(e.target.value)}
              className="notion-input w-full px-3 py-2 text-[13px]"
            >
              {models.length === 0 && <option value={assessorModel}>{assessorModel}</option>}
              {models.map((m) => (
                <option key={m.id} value={m.id}>
                  {m.name} ({m.id})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label
              htmlFor="setting-voice-mode"
              className="block text-[12px] font-medium mb-1 flex items-center gap-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              <Mic size={12} /> 語音口述引擎
            </label>
            <select
              id="setting-voice-mode"
              name="voice_mode"
              value={voiceMode}
              onChange={(e) => setVoiceMode(e.target.value as MetaInfo['settings']['voice_mode'])}
              className="notion-input w-full px-3 py-2 text-[13px]"
            >
              <option value="auto">自動（優先本機 faster-whisper，退回 Web Speech）</option>
              <option value="whisper">強制本機 faster-whisper（離線隱私、專有名詞強化）</option>
              <option value="webspeech">瀏覽器原生 Web Speech API</option>
            </select>
          </div>

          <div className="flex items-center justify-between pt-1">
            <button
              type="button"
              onClick={onToggleTheme}
              className="notion-outline-btn px-3 py-1.5 text-[12.5px]"
            >
              外觀：{theme === 'dark' ? 'Notion Dark' : 'Notion Light'}（點擊切換）
            </button>
            <button
              type="button"
              onClick={handleSaveSettings}
              disabled={saving}
              className="notion-primary-btn px-4 py-1.5 text-[13px]"
            >
              {saving ? '儲存中...' : '儲存設定'}
            </button>
          </div>
          {msg && <div className="text-[12.5px]" style={{ color: 'var(--accent-emerald)' }}>{msg}</div>}
        </div>

        {/* Password Change */}
        <form
          onSubmit={handleChangePw}
          className="pt-4 border-t space-y-2.5"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <h3
            className="text-[12.5px] font-medium flex items-center gap-1.5"
            style={{ color: 'var(--text-secondary)' }}
          >
            <KeyRound size={13} /> 修改登入密碼
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <input
              id="setting-current-password"
              name="current_password"
              aria-label="目前密碼"
              autoComplete="current-password"
              type="password"
              required
              placeholder="目前密碼"
              value={curPw}
              onChange={(e) => setCurPw(e.target.value)}
              className="notion-input px-3 py-2 text-[13px]"
            />
            <input
              id="setting-new-password"
              name="new_password"
              aria-label="新密碼"
              autoComplete="new-password"
              type="password"
              required
              minLength={6}
              placeholder="新密碼（至少 6 碼）"
              value={newPw}
              onChange={(e) => setNewPw(e.target.value)}
              className="notion-input px-3 py-2 text-[13px]"
            />
          </div>
          <div className="flex items-center justify-between">
            <span className="text-[12.5px]" style={{ color: 'var(--accent-emerald)' }}>
              {pwMsg}
            </span>
            <button type="submit" className="notion-outline-btn px-3 py-1.5 text-[12.5px] font-medium">
              更新密碼
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
