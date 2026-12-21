import React, { useEffect, useRef, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Compass,
  Edit3,
  Link2,
  Loader2,
  RefreshCw,
  ShieldOff,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../api';
import { refreshUnitSources, useUnitSources } from '../sourcesStore';
import type { Concept } from '../types';

interface Props {
  concept: Concept;
  onRefreshTopic: () => Promise<void>;
  onNotify?: (msg: string) => void;
  defaultOpen?: boolean;
  openSignal?: number;
}

function linesToArray(raw: string): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const line of raw.split('\n')) {
    const cleaned = line.replace(/^[\s\-*•\d.)、]+/, '').trim();
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      out.push(cleaned);
    }
  }
  return out;
}

/**
 * Collapsible right-drawer section showing & editing the 4-part Unit Blueprint:
 *   1. 15-min Scope & Exclusions (summary + scope_exclusions)
 *   2. 3-5 Core Backbone Modules (core_mechanisms)
 *   3. Prerequisites & Context Links (context_links)
 *   4. Common Misconceptions (common_misconceptions)
 */
export const UnitBlueprintPanel: React.FC<Props> = ({
  concept,
  onRefreshTopic,
  onNotify,
  defaultOpen = false,
  openSignal,
}) => {
  const { job } = useUnitSources(concept.id);
  const [open, setOpen] = useState(() => defaultOpen || Boolean(openSignal && openSignal > 0));
  const [editing, setEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState('');

  // Editable draft strings
  const [summaryDraft, setSummaryDraft] = useState(concept.summary || '');
  const [exclusionsDraft, setExclusionsDraft] = useState((concept.scope_exclusions || []).join('\n'));
  const [mechanismsDraft, setMechanismsDraft] = useState((concept.core_mechanisms || []).join('\n'));
  const [linksDraft, setLinksDraft] = useState((concept.context_links || []).join('\n'));
  const [misconceptionsDraft, setMisconceptionsDraft] = useState(
    (concept.common_misconceptions || []).join('\n')
  );

  const seenSignal = useRef(openSignal || 0);
  useEffect(() => {
    if (openSignal && openSignal !== seenSignal.current) {
      seenSignal.current = openSignal;
      setOpen(true);
    }
  }, [openSignal]);

  // Keep draft synchronized when unit updates from SSE (unless user is actively editing)
  useEffect(() => {
    if (editing) return;
    setSummaryDraft(concept.summary || '');
    setExclusionsDraft((concept.scope_exclusions || []).join('\n'));
    setMechanismsDraft((concept.core_mechanisms || []).join('\n'));
    setLinksDraft((concept.context_links || []).join('\n'));
    setMisconceptionsDraft((concept.common_misconceptions || []).join('\n'));
  }, [
    editing,
    concept.id,
    concept.summary,
    concept.scope_exclusions,
    concept.core_mechanisms,
    concept.context_links,
    concept.common_misconceptions,
  ]);

  const isAutoSpecifying = job?.status === 'specifying';
  const mechCount = (concept.core_mechanisms || []).length;
  const exclCount = (concept.scope_exclusions || []).length;
  const linkCount = (concept.context_links || []).length;
  const misCount = (concept.common_misconceptions || []).length;
  const hasAnyBlueprint = mechCount > 0 || exclCount > 0 || linkCount > 0 || misCount > 0;

  const statusMeta =
    concept.blueprint_status === 'edited'
      ? { label: '已自訂', bg: 'var(--tag-blue-bg)', color: 'var(--accent-cyan)' }
      : concept.blueprint_status === 'auto'
      ? { label: `${mechCount || 0} 模組`, bg: 'var(--tag-green-bg)', color: 'var(--accent-emerald)' }
      : mechCount > 0
      ? { label: `${mechCount} 模組`, bg: 'var(--tag-gray-bg)', color: 'var(--text-secondary)' }
      : { label: '待定義', bg: 'var(--tag-amber-bg)', color: 'var(--accent-amber)' };

  const enterEdit = () => {
    setError('');
    setSummaryDraft(concept.summary || '');
    setExclusionsDraft((concept.scope_exclusions || []).join('\n'));
    setMechanismsDraft((concept.core_mechanisms || []).join('\n'));
    setLinksDraft((concept.context_links || []).join('\n'));
    setMisconceptionsDraft((concept.common_misconceptions || []).join('\n'));
    setEditing(true);
    setOpen(true);
  };

  const handleSave = async (alsoResearch: boolean) => {
    if (saving || generating) return;
    setSaving(true);
    setError('');
    try {
      await api.updateConcept(concept.id, {
        summary: summaryDraft.trim(),
        scope_exclusions: linesToArray(exclusionsDraft),
        core_mechanisms: linesToArray(mechanismsDraft),
        context_links: linesToArray(linksDraft),
        common_misconceptions: linesToArray(misconceptionsDraft),
        blueprint_status: 'edited',
      });
      if (alsoResearch) {
        await api.researchUnit(concept.id);
        await refreshUnitSources(concept.id);
      }
      await onRefreshTopic();
      setEditing(false);
      onNotify?.(
        alsoResearch
          ? '已儲存單元規格，研究 Agent 正在依新規格重新搜尋來源'
          : '已儲存 4 欄單元規格（自動規格師不會覆寫你的微調）'
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : '儲存規格失敗');
    } finally {
      setSaving(false);
    }
  };

  const handleAiGenerate = async () => {
    if (generating || saving) return;
    if (
      concept.blueprint_status === 'edited' &&
      !confirm('此單元規格曾手動微調，確定讓 AI 單元規格師重新產生 4 欄規格覆寫嗎？')
    ) {
      return;
    }
    setGenerating(true);
    setError('');
    try {
      await api.generateBlueprint(concept.id, false);
      await onRefreshTopic();
      setEditing(false);
      onNotify?.('自動單元規格師已補齊 4 欄規格');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'AI 補齊規格失敗');
    } finally {
      setGenerating(false);
    }
  };

  return (
    <section className="pb-2 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="w-full flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
      >
        <span
          className="text-[12px] font-medium flex items-center gap-1.5 min-w-0"
          style={{ color: 'var(--text-secondary)' }}
        >
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <Compass size={12.5} className="shrink-0" style={{ color: 'var(--accent-cyan)' }} />
          <span className="truncate">單元規格</span>
          {(isAutoSpecifying || generating) && (
            <span
              className="inline-flex items-center gap-1 text-[10.5px] font-normal shrink-0"
              style={{ color: 'var(--accent-primary)' }}
            >
              <Loader2 size={10.5} className="animate-spin" />
              定義中
            </span>
          )}
        </span>
        <span
          className="text-[11px] font-mono-tech shrink-0"
          style={{ color: 'var(--text-muted)' }}
          title={
            concept.blueprint_status === 'edited'
              ? '已手動微調 4 欄規格'
              : concept.blueprint_status === 'auto'
              ? '由自動單元規格師補齊'
              : '學習單元 4 欄規格'
          }
        >
          {statusMeta.label}
        </span>
      </button>

      {open && (
        <div className="mt-1.5 px-1 space-y-2.5">
          {isAutoSpecifying && (
            <div
              className="px-2.5 py-2 rounded-[6px] text-[11.5px] flex items-center gap-2"
              style={{ background: 'var(--tag-blue-bg)', color: 'var(--text-primary)' }}
            >
              <Loader2 size={12.5} className="animate-spin shrink-0" style={{ color: 'var(--accent-cyan)' }} />
              <span className="leading-snug">
                自動單元規格師正在補齊 4 欄規格，完成後會立刻啟動來源搜尋…
              </span>
            </div>
          )}

          {error && (
            <div
              className="px-2.5 py-2 rounded-[6px] text-[11.5px] flex items-start justify-between gap-2"
              style={{ background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }}
            >
              <span className="leading-snug">{error}</span>
              <button
                type="button"
                onClick={() => setError('')}
                className="p-0.5 shrink-0 cursor-pointer"
                aria-label="關閉錯誤訊息"
              >
                <X size={12} />
              </button>
            </div>
          )}

          {editing ? (
            <div className="space-y-2.5 text-[11.5px]">
              <div className="space-y-1">
                <label className="block font-medium" style={{ color: 'var(--text-secondary)' }}>
                  1a. 15 分鐘要教什麼（定位與範圍）
                </label>
                <textarea
                  rows={3}
                  value={summaryDraft}
                  onChange={(e) => setSummaryDraft(e.target.value)}
                  placeholder="一到兩句說明本單元解決的核心問題與 15 分鐘涵蓋範圍…"
                  className="notion-input w-full text-[11.5px] leading-relaxed py-1.5 px-2 resize-y"
                />
              </div>

              <div className="space-y-1">
                <label className="block font-medium" style={{ color: 'var(--text-secondary)' }}>
                  1b. 刻意不教什麼（每行一項，防鑽牛角尖）
                </label>
                <textarea
                  rows={3}
                  value={exclusionsDraft}
                  onChange={(e) => setExclusionsDraft(e.target.value)}
                  placeholder="例如：不展開暫存器逐 bit 細表（留給子單元）"
                  className="notion-input w-full text-[11.5px] leading-relaxed py-1.5 px-2 resize-y"
                />
              </div>

              <div className="space-y-1">
                <label className="block font-medium" style={{ color: 'var(--text-secondary)' }}>
                  2. 核心骨幹模組（每行一項，建議 3～5 項）
                </label>
                <textarea
                  rows={4}
                  value={mechanismsDraft}
                  onChange={(e) => setMechanismsDraft(e.target.value)}
                  placeholder="模組名稱：一句話核心因果與機制"
                  className="notion-input w-full text-[11.5px] leading-relaxed py-1.5 px-2 resize-y"
                />
              </div>

              <div className="space-y-1">
                <label className="block font-medium" style={{ color: 'var(--text-secondary)' }}>
                  3. 前置與上下文關聯（每行一項）
                </label>
                <textarea
                  rows={2}
                  value={linksDraft}
                  onChange={(e) => setLinksDraft(e.target.value)}
                  placeholder="例如：承接母單元的 X 機制，與兄弟單元 Y 以 Z 介面交接"
                  className="notion-input w-full text-[11.5px] leading-relaxed py-1.5 px-2 resize-y"
                />
              </div>

              <div className="space-y-1">
                <label className="block font-medium" style={{ color: 'var(--text-secondary)' }}>
                  4. 常見誤區（每行一項）
                </label>
                <textarea
                  rows={3}
                  value={misconceptionsDraft}
                  onChange={(e) => setMisconceptionsDraft(e.target.value)}
                  placeholder="例如：誤以為 X 是軟體觸發，實際上是硬體同步訊號"
                  className="notion-input w-full text-[11.5px] leading-relaxed py-1.5 px-2 resize-y"
                />
              </div>

              <div className="flex flex-wrap items-center gap-1.5 pt-1">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => handleSave(false)}
                  className="notion-primary-btn px-2.5 py-1 text-[11.5px] inline-flex items-center gap-1 disabled:opacity-60"
                >
                  {saving ? <Loader2 size={11} className="animate-spin" /> : <Check size={11} />}
                  儲存規格
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => handleSave(true)}
                  className="notion-outline-btn px-2 py-1 text-[11.5px] inline-flex items-center gap-1 disabled:opacity-60"
                  style={{ color: 'var(--accent-emerald)' }}
                  title="儲存更新後的規格，並立即讓研究 Agent 依新規格重新搜尋來源"
                >
                  <RefreshCw size={11} />
                  儲存並重搜來源
                </button>
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => {
                    setEditing(false);
                    setError('');
                  }}
                  className="notion-ghost-btn px-2 py-1 text-[11.5px]"
                >
                  取消
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-2.5 text-[11.5px]">
              {/* Field 1: 15-min Scope & Boundaries */}
              <div
                className="p-2.5 rounded-[6px] space-y-1.5"
                style={{ background: 'var(--bg-elevated)' }}
              >
                <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>
                  1. 15 分鐘粒度與邊界
                </div>
                <p className="leading-relaxed" style={{ color: 'var(--text-primary)' }}>
                  {concept.summary || '（尚未定義涵蓋摘要）'}
                </p>
                {exclCount > 0 && (
                  <div className="pt-1 space-y-1">
                    <div
                      className="text-[10.5px] font-medium flex items-center gap-1"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      <ShieldOff size={10.5} /> 刻意不教（留給子／兄弟單元）
                    </div>
                    <ul className="space-y-0.5 pl-1">
                      {concept.scope_exclusions.map((item, i) => (
                        <li
                          key={i}
                          className="leading-snug flex items-start gap-1.5"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          <span style={{ color: 'var(--text-muted)' }}>−</span>
                          <span>{item}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>

              {/* Field 2: 3-5 Core Backbone Modules */}
              <div
                className="p-2.5 rounded-[6px] space-y-1.5"
                style={{ background: 'var(--bg-elevated)' }}
              >
                <div className="text-[11px] font-semibold" style={{ color: 'var(--text-muted)' }}>
                  2. 核心骨幹模組（{mechCount}）
                </div>
                {mechCount > 0 ? (
                  <ol className="space-y-1 pl-0.5">
                    {concept.core_mechanisms.map((m, i) => (
                      <li
                        key={i}
                        className="leading-snug flex items-start gap-1.5"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        <span
                          className="font-mono-tech text-[10.5px] shrink-0 mt-0.5"
                          style={{ color: 'var(--accent-cyan)' }}
                        >
                          {i + 1}.
                        </span>
                        <span>{m}</span>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p style={{ color: 'var(--text-muted)' }}>尚未定義骨幹模組（點擊下方 AI 補齊或手動填寫）。</p>
                )}
              </div>

              {/* Field 3: Prerequisites & Context Links */}
              {linkCount > 0 && (
                <div
                  className="p-2.5 rounded-[6px] space-y-1"
                  style={{ background: 'var(--bg-elevated)' }}
                >
                  <div
                    className="text-[11px] font-semibold flex items-center gap-1"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    <Link2 size={10.5} /> 3. 前置與上下文關聯
                  </div>
                  <ul className="space-y-1 pl-0.5">
                    {concept.context_links.map((item, i) => (
                      <li
                        key={i}
                        className="leading-snug flex items-start gap-1.5"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        <span style={{ color: 'var(--text-muted)' }}>·</span>
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Field 4: Common Misconceptions */}
              {misCount > 0 && (
                <div
                  className="p-2.5 rounded-[6px] space-y-1"
                  style={{ background: 'var(--bg-elevated)' }}
                >
                  <div
                    className="text-[11px] font-semibold flex items-center gap-1"
                    style={{ color: 'var(--accent-amber)' }}
                  >
                    <AlertTriangle size={10.5} /> 4. 常見誤區警戒
                  </div>
                  <ul className="space-y-1 pl-0.5">
                    {concept.common_misconceptions.map((item, i) => (
                      <li
                        key={i}
                        className="leading-snug flex items-start gap-1.5"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        <span style={{ color: 'var(--accent-amber)' }}>!</span>
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Actions */}
              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                <button
                  type="button"
                  onClick={enterEdit}
                  disabled={generating}
                  className="notion-outline-btn px-2 py-1 text-[11px] inline-flex items-center gap-1 disabled:opacity-60"
                >
                  <Edit3 size={11} />
                  編輯規格
                </button>
                <button
                  type="button"
                  onClick={handleAiGenerate}
                  disabled={generating || isAutoSpecifying}
                  className="notion-outline-btn px-2 py-1 text-[11px] inline-flex items-center gap-1 disabled:opacity-60"
                  style={{ color: 'var(--accent-cyan)' }}
                  title="呼叫自動單元規格師依上下文補齊或重寫 4 欄規格"
                >
                  {generating ? (
                    <Loader2 size={11} className="animate-spin" />
                  ) : (
                    <Sparkles size={11} />
                  )}
                  {hasAnyBlueprint ? 'AI 重寫規格' : 'AI 補齊規格'}
                </button>
              </div>
              <div className="text-[10.5px] leading-relaxed px-0.5" style={{ color: 'var(--text-muted)' }}>
                {concept.blueprint_status === 'edited'
                  ? '已手動微調：後續搜尋與 15 分鐘講解會嚴格對齊此規格，系統不會自動覆寫。'
                  : '這 4 欄規格直接驅動「來源搜尋 → 15 分鐘文章骨幹 → 費曼提問」。'}
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  );
};
