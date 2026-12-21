import React, { useEffect, useRef, useState } from 'react';
import { BookOpen, Bot, ChevronDown, ChevronRight, Loader2, RefreshCw } from 'lucide-react';
import { api } from '../api';
import type { Concept, UnitSource } from '../types';
import {
  RESEARCH_STATUS_LABEL,
  isResearchActive,
  refreshUnitSources,
  useUnitSources,
} from '../sourcesStore';
import { SourceViewerModal, TierBadge } from './SourceViewerModal';

interface Props {
  concept: Concept;
  onNotify?: (msg: string) => void;
  defaultOpen?: boolean;
  openSignal?: number;
}

/** NotebookLM-style source notebook of ONE learning unit (right-side drawer section). */
export const UnitSourcesPanel: React.FC<Props> = ({ concept, onNotify, defaultOpen = false, openSignal }) => {
  const { sources, job, loaded } = useUnitSources(concept.id);
  const [open, setOpen] = useState(() => defaultOpen || Boolean(openSignal && openSignal > 0));
  const [viewing, setViewing] = useState<UnitSource | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const seenSignal = useRef(openSignal || 0);
  useEffect(() => {
    if (openSignal && openSignal !== seenSignal.current) {
      seenSignal.current = openSignal;
      setOpen(true);
    }
  }, [openSignal]);

  const active = isResearchActive(job?.status);
  // Agent-only curation: show what the research agent adopted; rejected ones are summarised.
  const adopted = sources.filter((s) => s.status === 'ready' && s.enabled);
  const rejected = sources.filter((s) => s.status === 'ready' && !s.enabled);
  const [showRejected, setShowRejected] = useState(false);
  const enabledCount = adopted.length;

  const run = async (fn: () => Promise<unknown>, okMsg?: string) => {
    setBusy(true);
    setError('');
    try {
      await fn();
      await refreshUnitSources(concept.id);
      if (okMsg) onNotify?.(okMsg);
      return true;
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const handleResearch = () => run(() => api.researchUnit(concept.id), '研究 Agent 已開始搜尋本單元來源');

  return (
    <section className="pb-2 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        className="w-full flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
      >
        <span className="text-[12px] font-medium flex items-center gap-1.5 min-w-0" style={{ color: 'var(--text-secondary)' }}>
          {open ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <BookOpen size={12.5} className="shrink-0" style={{ color: 'var(--accent-emerald)' }} />
          <span className="truncate">來源</span>
          {active && (
            <span className="inline-flex items-center gap-1 text-[10.5px] font-normal" style={{ color: 'var(--accent-primary)' }}>
              <Loader2 size={10.5} className="animate-spin" />
              {RESEARCH_STATUS_LABEL[job?.status || ''] || '研究中'}
            </span>
          )}
        </span>
        <span
          className="text-[11px] font-mono-tech shrink-0"
          style={{ color: 'var(--text-muted)' }}
          title={`研究 Agent 採用 ${enabledCount} 份來源`}
        >
          {enabledCount}
        </span>
      </button>

      {open && (
        <div className="mt-1.5 space-y-1.5 px-0.5">
          {job && (
            <div
              className="text-[11px] leading-relaxed px-1.5"
              style={{ color: job.status === 'failed' ? 'var(--accent-coral)' : 'var(--text-muted)' }}
            >
              {job.message}
            </div>
          )}
          {loaded && adopted.length === 0 && !active && (
            <div className="text-[11.5px] leading-relaxed px-1.5" style={{ color: 'var(--text-muted)' }}>
              研究 Agent 尚未找到可用來源。導師目前只能依模型自身知識教學（會標註「模型補充」）。
            </div>
          )}

          {adopted.map((s) => (
            <SourceRow key={s.id} source={s} onOpen={() => setViewing(s)} />
          ))}

          {rejected.length > 0 && (
            <div className="px-1.5">
              <button
                type="button"
                className="text-[10.5px] inline-flex items-center gap-1 cursor-pointer hover:underline"
                style={{ color: 'var(--text-muted)' }}
                onClick={() => setShowRejected((v) => !v)}
              >
                {showRejected ? <ChevronDown size={10} /> : <ChevronRight size={10} />}
                Agent 評估後未採用 {rejected.length} 份
              </button>
              {showRejected && (
                <div className="mt-1 space-y-0.5" style={{ opacity: 0.6 }}>
                  {rejected.map((s) => (
                    <SourceRow key={s.id} source={s} onOpen={() => setViewing(s)} />
                  ))}
                </div>
              )}
            </div>
          )}

          {error && (
            <div className="text-[11.5px] px-1.5" style={{ color: 'var(--accent-coral)' }}>
              {error}
            </div>
          )}

          <div className="flex flex-wrap items-center gap-1.5 px-1 pt-0.5">
            <button
              type="button"
              className="notion-outline-btn px-2 py-1 text-[11px] inline-flex items-center gap-1 disabled:opacity-60"
              disabled={busy || active}
              onClick={handleResearch}
              title="讓研究 Agent 重新上網搜尋本單元需要的原文來源"
            >
              {active ? <Loader2 size={11} className="animate-spin" /> : <RefreshCw size={11} />}
              {sources.length ? '重新搜尋' : '搜尋來源'}
            </button>
            <span className="text-[10.5px] inline-flex items-center gap-1" style={{ color: 'var(--text-muted)' }}>
              <Bot size={10.5} /> 來源由研究 Agent 自動決定
            </span>
          </div>
        </div>
      )}

      {viewing && <SourceViewerModal source={viewing} onClose={() => setViewing(null)} />}
    </section>
  );
};

const SourceRow: React.FC<{ source: UnitSource; onOpen: () => void }> = ({ source: s, onOpen }) => (
  <button
    type="button"
    onClick={onOpen}
    className="w-full text-left flex flex-col px-1.5 py-1.5 rounded-[6px] hover:bg-[var(--bg-hover)] cursor-pointer"
  >
    <div className="flex items-center gap-1.5 min-w-0">
      <span className="font-mono-tech text-[10.5px] shrink-0" style={{ color: 'var(--accent-primary)' }}>
        {s.label}
      </span>
      <TierBadge tier={s.tier} />
      <span className="text-[12px] truncate" style={{ color: 'var(--text-primary)' }}>
        {s.title || s.domain}
      </span>
    </div>
    <div className="text-[10.5px] truncate mt-0.5" style={{ color: 'var(--text-muted)' }}>
      {s.domain}
      {s.note ? ` · ${s.note}` : ''}
    </div>
  </button>
);
