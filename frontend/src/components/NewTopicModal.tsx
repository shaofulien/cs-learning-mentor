import React, { useState } from 'react';
import { FileText, Sparkles, X } from 'lucide-react';
import { api } from '../api';
import type { MetaInfo, TopicDetail } from '../types';

interface Props {
  meta: MetaInfo;
  onClose: () => void;
  onCreated: (topic: TopicDetail, warning?: string) => void;
}

export const NewTopicModal: React.FC<Props> = ({ meta, onClose, onCreated }) => {
  const [mode, setMode] = useState<'ai' | 'outline'>('ai');
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState(meta.domains[0] || 'Computer Science Fundamentals');
  const [chars, setChars] = useState<string[]>(['Conceptual', 'Mechanistic']);
  const [difficulty, setDifficulty] = useState('beginner');
  const [description, setDescription] = useState('');
  const [outline, setOutline] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const toggleChar = (c: string) => {
    setChars((prev) =>
      prev.includes(c) ? (prev.length > 1 ? prev.filter((x) => x !== c) : prev) : [...prev, c]
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim()) return;
    setLoading(true);
    setError('');
    try {
      const res = await api.createTopic({
        title: title.trim(),
        domain,
        characteristics: chars,
        difficulty,
        description: description.trim(),
        outline_markdown: mode === 'outline' ? outline : '',
        use_ai_roadmap: mode === 'ai',
      });
      onCreated(res.topic, res.warning);
    } catch (err) {
      setError(err instanceof Error ? err.message : '建立失敗');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="notion-modal w-full max-w-2xl max-h-[90vh] overflow-y-auto p-6">
        <div className="flex items-start justify-between gap-2 mb-5">
          <div>
            <h2 className="text-[17px] font-semibold">開啟新學習主題</h2>
            <p className="text-[12.5px] mt-0.5" style={{ color: 'var(--text-secondary)' }}>
              支援 18 大電腦科學領域：由 AI 建立可編修知識樹草稿，或貼上既有 Markdown 大綱
            </p>
          </div>
          <button onClick={onClose} className="notion-ghost-btn p-1.5">
            <X size={16} />
          </button>
        </div>

        {/* Notion Segmented Mode Switch */}
        <div
          className="grid grid-cols-2 gap-1 p-1 rounded-[8px] mb-5"
          style={{ background: 'var(--bg-sidebar)' }}
        >
          <button
            type="button"
            onClick={() => setMode('ai')}
            className="py-1.5 px-3 rounded-[6px] text-[12.5px] font-medium flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
            style={{
              background: mode === 'ai' ? 'var(--bg-active)' : 'transparent',
              color: mode === 'ai' ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <Sparkles size={13.5} /> AI 生成學習路線草稿
          </button>
          <button
            type="button"
            onClick={() => setMode('outline')}
            className="py-1.5 px-3 rounded-[6px] text-[12.5px] font-medium flex items-center justify-center gap-1.5 cursor-pointer transition-colors"
            style={{
              background: mode === 'outline' ? 'var(--bg-active)' : 'transparent',
              color: mode === 'outline' ? 'var(--text-primary)' : 'var(--text-secondary)',
            }}
          >
            <FileText size={13.5} /> 貼上 Markdown 大綱
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              主題名稱 *
            </label>
            <input
              type="text"
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="例如：Raft 共識演算法、ARM SMMUv3、Linux CFS 排程器、Red-Black Tree"
              className="notion-input w-full px-3 py-2 text-[14px]"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label
                className="block text-[12px] font-medium mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                CS 領域
              </label>
              <select
                value={domain}
                onChange={(e) => setDomain(e.target.value)}
                className="notion-input w-full px-3 py-2 text-[13px]"
              >
                {meta.domains.map((d) => (
                  <option key={d} value={d}>
                    {d}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label
                className="block text-[12px] font-medium mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                起始難度
              </label>
              <select
                value={difficulty}
                onChange={(e) => setDifficulty(e.target.value)}
                className="notion-input w-full px-3 py-2 text-[13px]"
              >
                <option value="beginner">Beginner（直覺建立）</option>
                <option value="intermediate">Intermediate（底層機制與關聯）</option>
                <option value="advanced">Advanced（邊界案例與推導）</option>
                <option value="expert">Expert（陌生問題與架構權衡）</option>
              </select>
            </div>
          </div>

          <div>
            <label
              className="block text-[12px] font-medium mb-1.5"
              style={{ color: 'var(--text-secondary)' }}
            >
              主題知識特性（動態配權六維度評分）
            </label>
            <div className="flex flex-wrap gap-1.5">
              {meta.characteristics.map((c) => {
                const active = chars.includes(c);
                return (
                  <button
                    key={c}
                    type="button"
                    onClick={() => toggleChar(c)}
                    className="notion-pill cursor-pointer transition-colors"
                    style={{
                      background: active ? 'var(--tag-blue-bg)' : 'var(--tag-gray-bg)',
                      color: active ? 'var(--accent-cyan)' : 'var(--text-muted)',
                    }}
                  >
                    {c}
                  </button>
                );
              })}
            </div>
          </div>

          <div>
            <label
              className="block text-[12px] font-medium mb-1"
              style={{ color: 'var(--text-secondary)' }}
            >
              學習目標與範圍邊界（選填）
            </label>
            <input
              type="text"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="例如：專注硬體狀態機與匯流排邏輯，先不看驅動程式碼"
              className="notion-input w-full px-3 py-2 text-[13px]"
            />
          </div>

          {mode === 'outline' && (
            <div>
              <label
                className="block text-[12px] font-medium mb-1"
                style={{ color: 'var(--text-secondary)' }}
              >
                Markdown 大綱（每一層標題或條列皆會轉為可獨立上課的學習單元）
              </label>
              <textarea
                rows={8}
                value={outline}
                onChange={(e) => setOutline(e.target.value)}
                placeholder={'第 1 章：核心架構總覽\n* 子單元 A：說明...\n* 子單元 B：說明...'}
                className="notion-input w-full px-3 py-2 text-[12.5px] font-mono-tech"
              />
            </div>
          )}

          {mode === 'ai' && (
            <div
              className="text-[12.5px] px-3 py-2 rounded-[6px]"
              style={{
                background: 'var(--bg-sidebar)',
                color: 'var(--text-secondary)',
              }}
            >
              AI 產出的學習單元樹將標記為「草稿・可編修」，每個頂層單元（Ch1、Ch2…）與子單元皆可獨立上課、增刪與遞迴展開。
            </div>
          )}

          {error && (
            <div className="text-[12.5px]" style={{ color: 'var(--accent-coral)' }}>
              {error}
            </div>
          )}

          <div className="flex justify-end gap-2 pt-2">
            <button
              type="button"
              onClick={onClose}
              className="notion-ghost-btn px-3.5 py-1.5 text-[13px]"
            >
              取消
            </button>
            <button
              type="submit"
              disabled={loading}
              className="notion-primary-btn px-4 py-1.5 text-[13px]"
            >
              {loading
                ? mode === 'ai'
                  ? '正在生成知識架構（約 5–15 秒）...'
                  : '匯入中...'
                : '建立學習主題'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
