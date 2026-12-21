import React, { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ArrowDown,
  ArrowUp,
  Check,
  CornerDownRight,
  FolderInput,
  Layers,
  Search,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { Concept } from '../types';

interface Props {
  unit: Concept;
  allUnits: Concept[];
  onClose: () => void;
  onMoved: (movedUnit: Concept, message: string) => Promise<void> | void;
}

export const MoveUnitModal: React.FC<Props> = ({ unit, allUnits, onClose, onMoved }) => {
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  const { byId, childrenMap, subtreeIds, siblings, siblingIndex } = useMemo(() => {
    const map = new Map<string, Concept>();
    for (const u of allUnits) map.set(u.id, u);

    const cMap = new Map<string | null, Concept[]>();
    for (const u of allUnits) {
      const pid = u.parent_concept_id && map.has(u.parent_concept_id) ? u.parent_concept_id : null;
      const arr = cMap.get(pid) || [];
      arr.push(u);
      cMap.set(pid, arr);
    }

    const desc = new Set<string>();
    const stack = [unit.id];
    while (stack.length > 0) {
      const cid = stack.pop()!;
      if (desc.has(cid)) continue;
      desc.add(cid);
      for (const kid of cMap.get(cid) || []) {
        stack.push(kid.id);
      }
    }

    const curParentId =
      unit.parent_concept_id && map.has(unit.parent_concept_id) ? unit.parent_concept_id : null;
    const sibs = cMap.get(curParentId) || [];
    const sIdx = sibs.findIndex((s) => s.id === unit.id);

    return {
      byId: map,
      childrenMap: cMap,
      subtreeIds: desc,
      siblings: sibs,
      siblingIndex: sIdx,
    };
  }, [allUnits, unit.id, unit.parent_concept_id]);

  const currentParent = unit.parent_concept_id ? byId.get(unit.parent_concept_id) || null : null;

  const buildPathLabel = (target: Concept): string => {
    const parts: string[] = [target.title];
    let cur = target.parent_concept_id ? byId.get(target.parent_concept_id) : undefined;
    const seen = new Set<string>([target.id]);
    while (cur && !seen.has(cur.id)) {
      seen.add(cur.id);
      parts.unshift(cur.title);
      cur = cur.parent_concept_id ? byId.get(cur.parent_concept_id) : undefined;
    }
    return parts.join(' / ');
  };

  const filteredUnits = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return allUnits;
    return allUnits.filter(
      (u) =>
        u.title.toLowerCase().includes(q) ||
        (u.summary || '').toLowerCase().includes(q) ||
        `l${u.depth}` === q
    );
  }, [allUnits, query]);

  const handleMoveInside = async (targetParent: Concept | null) => {
    if (busy) return;
    const targetId = targetParent?.id ?? null;
    if (targetId && subtreeIds.has(targetId)) return;

    setBusy(true);
    setError('');
    try {
      const res = await api.moveConcept(unit.id, {
        parent_concept_id: targetId,
        position: 'inside',
      });
      const msg = targetParent
        ? `已將「${unit.title}」移至「${targetParent.title}」底下（L${res.concept.depth}）`
        : `已將「${unit.title}」提升為頂層根單元（L0）`;
      await onMoved(res.concept, msg);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '移動單元失敗');
    } finally {
      setBusy(false);
    }
  };

  const handleReorderSibling = async (dir: 'up' | 'down') => {
    if (busy || siblingIndex < 0) return;
    const neighbor = dir === 'up' ? siblings[siblingIndex - 1] : siblings[siblingIndex + 1];
    if (!neighbor) return;

    setBusy(true);
    setError('');
    try {
      const res = await api.moveConcept(unit.id, {
        position: dir === 'up' ? 'before' : 'after',
        anchor_concept_id: neighbor.id,
      });
      await onMoved(
        res.concept,
        `已調整「${unit.title}」的同層順序（${dir === 'up' ? '上移' : '下移'}）`
      );
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '調整順序失敗');
    } finally {
      setBusy(false);
    }
  };

  if (typeof document === 'undefined') return null;

  const isCurrentlyRoot = !currentParent;
  const directChildCount = (childrenMap.get(unit.id) || []).length;

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={() => !busy && onClose()}
    >
      <div
        className="notion-modal w-full max-w-lg max-h-[85dvh] flex flex-col overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="px-4 py-3.5 border-b flex items-start justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="min-w-0 space-y-0.5">
            <div className="text-[14.5px] font-semibold flex items-center gap-2">
              <FolderInput size={16} style={{ color: 'var(--accent-cyan)' }} className="shrink-0" />
              <span className="truncate">移動學習單元位置</span>
            </div>
            <div className="text-[12px] truncate" style={{ color: 'var(--text-secondary)' }}>
              目標單元：
              <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                {unit.title}
              </span>{' '}
              <span className="font-mono-tech" style={{ color: 'var(--text-muted)' }}>
                (目前 L{unit.depth}
                {directChildCount > 0 ? `，含子樹一併移動` : ''})
              </span>
            </div>
          </div>
          <button
            type="button"
            aria-label="關閉移動視窗"
            disabled={busy}
            onClick={onClose}
            className="notion-ghost-btn p-1 shrink-0"
          >
            <X size={15} />
          </button>
        </div>

        {/* Current Parent & Same-Level Reorder Bar */}
        <div
          className="px-4 py-2.5 border-b flex items-center justify-between gap-2 flex-wrap text-[12px] shrink-0"
          style={{ background: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="min-w-0 truncate" style={{ color: 'var(--text-secondary)' }}>
            目前上層：
            <span className="font-medium ml-1" style={{ color: 'var(--text-primary)' }}>
              {currentParent ? `[L${currentParent.depth}] ${currentParent.title}` : '頂層根單元（L0）'}
            </span>
          </div>

          {siblings.length > 1 && (
            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                disabled={busy || siblingIndex <= 0}
                onClick={() => handleReorderSibling('up')}
                className="notion-outline-btn px-2 py-0.5 text-[11.5px] disabled:opacity-40"
                title="在同層往上移一位"
              >
                <ArrowUp size={11.5} /> 上移
              </button>
              <button
                type="button"
                disabled={busy || siblingIndex >= siblings.length - 1}
                onClick={() => handleReorderSibling('down')}
                className="notion-outline-btn px-2 py-0.5 text-[11.5px] disabled:opacity-40"
                title="在同層往下移一位"
              >
                <ArrowDown size={11.5} /> 下移
              </button>
            </div>
          )}
        </div>

        {/* Search Filter */}
        <div className="px-4 pt-3 pb-2 shrink-0">
          <div className="relative">
            <Search
              size={13.5}
              className="absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none"
              style={{ color: 'var(--text-muted)' }}
            />
            <input
              type="text"
              autoFocus
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜尋要掛載過去的母單元或子單元名稱..."
              className="notion-input w-full pl-8 pr-3 py-1.5 text-[13px]"
            />
          </div>
        </div>

        {error && (
          <div
            className="mx-4 mb-2 rounded-[6px] px-3 py-2 text-[12px] shrink-0"
            style={{ background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }}
          >
            {error}
          </div>
        )}

        {/* Target Unit Tree List */}
        <div className="flex-1 overflow-y-auto px-3 pb-3 space-y-0.5">
          {/* Root Option (Promote to L0) */}
          {(!query.trim() || '頂層根單元 l0 root'.includes(query.trim().toLowerCase())) && (
            <button
              type="button"
              disabled={busy || isCurrentlyRoot}
              onClick={() => handleMoveInside(null)}
              className="notion-ghost-btn w-full px-2.5 py-2 text-left flex items-center justify-between gap-2 disabled:opacity-55 disabled:cursor-default"
            >
              <div className="flex items-center gap-2 min-w-0">
                <Layers size={14} style={{ color: 'var(--accent-amber)' }} className="shrink-0" />
                <span className="text-[13px] font-medium truncate" style={{ color: 'var(--text-primary)' }}>
                  頂層根單元（設為獨立 L0 單元）
                </span>
              </div>
              {isCurrentlyRoot ? (
                <span
                  className="notion-pill shrink-0"
                  style={{ background: 'var(--tag-gray-bg)', color: 'var(--text-muted)' }}
                >
                  <Check size={11} /> 目前位置
                </span>
              ) : (
                <span
                  className="text-[11px] font-mono-tech shrink-0"
                  style={{ color: 'var(--text-muted)' }}
                >
                  → L0
                </span>
              )}
            </button>
          )}

          {filteredUnits.map((cand) => {
            const isSelf = cand.id === unit.id;
            const isDescendant = !isSelf && subtreeIds.has(cand.id);
            const isCurrentParent = currentParent?.id === cand.id;
            const disabled = busy || isSelf || isDescendant || isCurrentParent;
            const indentPx = query.trim() ? 8 : 8 + Math.min(cand.depth, 7) * 16;

            return (
              <button
                key={cand.id}
                type="button"
                disabled={disabled}
                onClick={() => handleMoveInside(cand)}
                style={{ paddingLeft: `${indentPx}px` }}
                className="notion-ghost-btn w-full pr-2.5 py-1.5 text-left flex items-center justify-between gap-2 disabled:opacity-45 disabled:cursor-not-allowed"
                title={
                  isSelf
                    ? '目前正在移動的單元本身'
                    : isDescendant
                    ? '不可移入自己的下層子孫單元'
                    : buildPathLabel(cand)
                }
              >
                <div className="flex items-center gap-1.5 min-w-0 flex-1">
                  {cand.depth > 0 && !query.trim() && (
                    <CornerDownRight
                      size={12}
                      className="shrink-0 opacity-50"
                      style={{ color: 'var(--text-muted)' }}
                    />
                  )}
                  <span
                    className="px-1.5 py-0.5 rounded-[4px] text-[10.5px] font-mono-tech shrink-0"
                    style={{
                      background:
                        cand.depth === 0 ? 'var(--tag-blue-bg)' : 'var(--tag-gray-bg)',
                      color:
                        cand.depth === 0 ? 'var(--accent-cyan)' : 'var(--text-secondary)',
                    }}
                  >
                    L{cand.depth}
                  </span>
                  <div className="min-w-0 flex-1">
                    <div
                      className="text-[13px] truncate"
                      style={{
                        color: 'var(--text-primary)',
                        fontWeight: cand.depth === 0 ? 500 : 400,
                      }}
                    >
                      {cand.title}
                    </div>
                    {query.trim() && cand.parent_concept_id && (
                      <div
                        className="text-[11px] truncate"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {buildPathLabel(cand)}
                      </div>
                    )}
                  </div>
                </div>

                <div className="shrink-0">
                  {isSelf ? (
                    <span
                      className="notion-pill"
                      style={{ background: 'var(--tag-purple-bg)', color: 'var(--accent-violet)' }}
                    >
                      自身
                    </span>
                  ) : isDescendant ? (
                    <span
                      className="text-[11px]"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      自身子單元
                    </span>
                  ) : isCurrentParent ? (
                    <span
                      className="notion-pill"
                      style={{ background: 'var(--tag-green-bg)', color: 'var(--accent-emerald)' }}
                    >
                      <Check size={11} /> 目前母單元
                    </span>
                  ) : (
                    <span
                      className="text-[11px] font-mono-tech"
                      style={{ color: 'var(--accent-cyan)' }}
                    >
                      移入 → L{cand.depth + 1}
                    </span>
                  )}
                </div>
              </button>
            );
          })}

          {filteredUnits.length === 0 && (
            <div className="py-6 text-center text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
              找不到符合「{query}」的學習單元
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body
  );
};
