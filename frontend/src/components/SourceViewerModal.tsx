import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ExternalLink, FileText, Globe, Loader2, X } from 'lucide-react';
import { api } from '../api';
import type { SourceChunk, UnitSource } from '../types';

export const TIER_META: Record<number, { label: string; color: string; bg: string }> = {
  1: { label: '官方', color: 'var(--accent-emerald)', bg: 'var(--tag-green-bg)' },
  2: { label: '學術', color: 'var(--accent-primary)', bg: 'var(--tag-blue-bg)' },
  3: { label: '技術文', color: 'var(--accent-amber)', bg: 'var(--tag-amber-bg)' },
  4: { label: '社群', color: 'var(--text-muted)', bg: 'var(--tag-gray-bg)' },
};

export const TierBadge: React.FC<{ tier: number }> = ({ tier }) => {
  const m = TIER_META[tier] || TIER_META[3];
  return (
    <span
      className="text-[10px] px-1.5 py-[1px] rounded-[4px] shrink-0 font-medium"
      style={{ color: m.color, background: m.bg }}
      title={`可信度 ${tier} 級`}
    >
      {m.label}
    </span>
  );
};

interface Props {
  source: UnitSource;
  onClose: () => void;
}

/** Shows the verbatim stored excerpts of one source (selected teaching excerpts first). */
export const SourceViewerModal: React.FC<Props> = ({ source, onClose }) => {
  const [chunks, setChunks] = useState<SourceChunk[] | null>(null);
  const [error, setError] = useState('');
  const [showAll, setShowAll] = useState(false);
  const bodyRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let alive = true;
    api
      .getSourceDetail(source.id)
      .then((r) => alive && setChunks(r.chunks))
      .catch((e) => alive && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      alive = false;
    };
  }, [source.id]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const selected = useMemo(() => (chunks || []).filter((c) => c.selected), [chunks]);
  const visible = showAll || selected.length === 0 ? chunks || [] : selected;

  return createPortal(
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/60 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="notion-modal w-full max-w-2xl flex flex-col max-h-[85vh] overflow-hidden" role="dialog" aria-modal="true">
        <div className="px-5 py-3.5 border-b flex items-start justify-between gap-3 shrink-0" style={{ borderColor: 'var(--border-subtle)' }}>
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 mb-1">
              <span
                className="font-mono-tech text-[11px] px-1.5 py-[1px] rounded-[4px] shrink-0"
                style={{ background: 'var(--tag-blue-bg)', color: 'var(--accent-primary)' }}
              >
                {source.label}
              </span>
              <TierBadge tier={source.tier} />
              {source.kind === 'pdf' ? (
                <FileText size={13} style={{ color: 'var(--text-muted)' }} />
              ) : (
                <Globe size={13} style={{ color: 'var(--text-muted)' }} />
              )}
              <span className="text-[11.5px] truncate" style={{ color: 'var(--text-muted)' }}>
                {source.domain}
              </span>
            </div>
            <div className="text-[14px] font-semibold leading-snug" style={{ color: 'var(--text-primary)' }}>
              {source.title || source.domain}
            </div>
            {source.note && (
              <div className="text-[12px] mt-1 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                {source.note}
              </div>
            )}
            {source.url && (
              <a
                href={source.url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-[11.5px] mt-1.5 hover:underline break-all"
                style={{ color: 'var(--accent-primary)' }}
              >
                <ExternalLink size={11} className="shrink-0" />
                {source.url.length > 90 ? source.url.slice(0, 90) + '…' : source.url}
              </a>
            )}
          </div>
          <button type="button" onClick={onClose} className="notion-ghost-btn p-1.5 shrink-0" title="關閉 (Esc)">
            <X size={16} />
          </button>
        </div>

        <div ref={bodyRef} className="flex-1 overflow-y-auto px-5 py-4 space-y-3">
          {source.error && (
            <div className="text-[12px] rounded-[6px] px-3 py-2" style={{ background: 'var(--tag-amber-bg)', color: 'var(--accent-amber)' }}>
              {source.error}
            </div>
          )}
          {error && <div className="text-[12px]" style={{ color: 'var(--accent-coral)' }}>{error}</div>}
          {!chunks && !error && (
            <div className="flex items-center gap-2 text-[12px]" style={{ color: 'var(--text-muted)' }}>
              <Loader2 size={13} className="animate-spin" /> 載入原文段落…
            </div>
          )}
          {chunks && chunks.length === 0 && !source.error && (
            <div className="text-[12px]" style={{ color: 'var(--text-muted)' }}>此來源沒有可顯示的原文段落。</div>
          )}
          {chunks && chunks.length > 0 && (
            <div className="flex items-center justify-between text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
              <span>
                {showAll || selected.length === 0
                  ? `全部 ${chunks.length} 段原文`
                  : `導師教學採用的 ${selected.length} 段原文（共 ${chunks.length} 段）`}
              </span>
              {selected.length > 0 && selected.length < chunks.length && (
                <button type="button" className="notion-ghost-btn px-2 py-0.5 text-[11.5px]" onClick={() => setShowAll((v) => !v)}>
                  {showAll ? '只看採用段落' : '顯示全部段落'}
                </button>
              )}
            </div>
          )}
          {visible.map((c) => (
            <div
              key={c.id}
              className="rounded-[6px] px-3 py-2.5 border"
              style={{
                borderColor: c.selected ? 'var(--accent-primary)' : 'var(--border-subtle)',
                background: c.selected ? 'var(--tag-blue-bg)' : 'transparent',
              }}
            >
              <div className="text-[11px] mb-1 font-medium" style={{ color: 'var(--text-muted)' }}>
                {c.heading ? `§ ${c.heading}` : `段 ${c.idx + 1}`}
                {c.selected && <span style={{ color: 'var(--accent-primary)' }}> · 教學採用</span>}
              </div>
              <div className="text-[12.5px] leading-relaxed whitespace-pre-wrap break-words" style={{ color: 'var(--text-primary)' }}>
                {c.text}
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>,
    document.body
  );
};
