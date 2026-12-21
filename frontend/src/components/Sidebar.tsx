import React, { useState } from 'react';
import {
  Award,
  BarChart3,
  Brain,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsLeft,
  FolderInput,
  LogOut,
  MessageSquare,
  Moon,
  Settings,
  Sun,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import type { CognitiveStage, Concept, TopicDetail, TopicSummary } from '../types';
import { MoveUnitModal } from './MoveUnitModal';

interface Props {
  topics: TopicSummary[];
  activeTopic: TopicDetail | null;
  selectedConceptId: string | null;
  activeView: 'chat' | 'record';
  username?: string | null;
  theme: 'dark' | 'light';
  onSelectTopic: (topicId: string) => void;
  onSelectConcept: (conceptId: string | null) => void;
  onChangeView: (view: 'chat' | 'record') => void;
  onOpenNewTopic: () => void;
  onStartCapstone: () => void;
  onOpenSettings: () => void;
  onToggleTheme: () => void;
  onLogout: () => void;
  onRefreshTopic?: () => Promise<void>;
  onNotify?: (msg: string) => void;
  onCollapseDesktop?: () => void;
  onCloseMobile?: () => void;
}

const STAGE_META: Record<CognitiveStage, { label: string; color: string; filled: boolean }> = {
  unread: { label: '未讀', color: 'var(--text-muted)', filled: false },
  read: { label: '已讀', color: 'var(--text-secondary)', filled: true },
  understood: { label: '理解', color: 'var(--accent-cyan)', filled: true },
  explained: { label: '能解釋', color: 'var(--accent-violet)', filled: true },
  applied: { label: '能應用', color: 'var(--accent-amber)', filled: true },
  mastered: { label: '掌握', color: 'var(--accent-emerald)', filled: true },
};

export const Sidebar: React.FC<Props> = ({
  topics,
  activeTopic,
  selectedConceptId,
  activeView,
  username,
  theme,
  onSelectTopic,
  onSelectConcept,
  onChangeView,
  onOpenNewTopic,
  onStartCapstone,
  onOpenSettings,
  onToggleTheme,
  onLogout,
  onRefreshTopic,
  onNotify,
  onCollapseDesktop,
  onCloseMobile,
}) => {
  const [collapsedUnits, setCollapsedUnits] = useState<Record<string, boolean>>({});
  const [movingUnit, setMovingUnit] = useState<Concept | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropHint, setDropHint] = useState<{
    targetId: string;
    zone: 'before' | 'inside' | 'after';
  } | null>(null);

  const toggleUnitCollapse = (unitId: string) => {
    setCollapsedUnits((prev) => ({ ...prev, [unitId]: !prev[unitId] }));
  };

  const { rootUnits, childrenMap, parentMap } = React.useMemo(() => {
    const cMap = new Map<string, Concept[]>();
    const pMap = new Map<string, string>();
    if (!activeTopic) return { rootUnits: [] as Concept[], childrenMap: cMap, parentMap: pMap };
    const idSet = new Set(activeTopic.concepts.map((c) => c.id));
    const roots: Concept[] = [];

    for (const c of activeTopic.concepts) {
      if (c.parent_concept_id && idSet.has(c.parent_concept_id)) {
        pMap.set(c.id, c.parent_concept_id);
        const list = cMap.get(c.parent_concept_id) || [];
        list.push(c);
        cMap.set(c.parent_concept_id, list);
      } else {
        roots.push(c);
      }
    }
    return {
      rootUnits: roots,
      childrenMap: cMap,
      parentMap: pMap,
    };
  }, [activeTopic]);

  // Auto-expand collapsed ancestors whenever a nested unit is selected
  React.useEffect(() => {
    if (!selectedConceptId) return;
    const toExpand: string[] = [];
    let cur = parentMap.get(selectedConceptId);
    const seen = new Set<string>([selectedConceptId]);
    while (cur && !seen.has(cur)) {
      seen.add(cur);
      toExpand.push(cur);
      cur = parentMap.get(cur);
    }
    if (toExpand.length > 0) {
      setCollapsedUnits((prev) => {
        let changed = false;
        const next = { ...prev };
        for (const id of toExpand) {
          if (next[id]) {
            next[id] = false;
            changed = true;
          }
        }
        return changed ? next : prev;
      });
    }
  }, [selectedConceptId, parentMap]);

  const widgetCountByConcept = React.useMemo(() => {
    const counts: Record<string, number> = {};
    if (!activeTopic) return counts;
    for (const w of activeTopic.widgets) {
      if (w.pinned && w.concept_id) {
        counts[w.concept_id] = (counts[w.concept_id] || 0) + 1;
      }
    }
    return counts;
  }, [activeTopic]);

  const isSubtreeDescendant = React.useCallback(
    (rootId: string, candidateId: string): boolean => {
      if (rootId === candidateId) return true;
      const stack = [rootId];
      const seen = new Set<string>();
      while (stack.length > 0) {
        const cur = stack.pop()!;
        if (seen.has(cur)) continue;
        seen.add(cur);
        for (const kid of childrenMap.get(cur) || []) {
          if (kid.id === candidateId) return true;
          stack.push(kid.id);
        }
      }
      return false;
    },
    [childrenMap]
  );

  const handleDropOnNode = async (
    target: Concept,
    zone: 'before' | 'inside' | 'after',
    sourceId: string | null
  ) => {
    setDraggingId(null);
    setDropHint(null);
    if (!sourceId || !activeTopic || isSubtreeDescendant(sourceId, target.id)) return;
    try {
      const res =
        zone === 'inside'
          ? await api.moveConcept(sourceId, {
              parent_concept_id: target.id,
              position: 'inside',
            })
          : await api.moveConcept(sourceId, {
              position: zone,
              anchor_concept_id: target.id,
            });
      if (zone === 'inside') {
        setCollapsedUnits((prev) => ({ ...prev, [target.id]: false }));
      }
      await onRefreshTopic?.();
      const srcUnit = activeTopic.concepts.find((u) => u.id === sourceId);
      if (zone === 'inside') {
        onNotify?.(
          `已將「${srcUnit?.title || res.concept.title}」移至「${target.title}」底下（L${res.concept.depth}）`
        );
      } else {
        onNotify?.(`已調整「${srcUnit?.title || res.concept.title}」位置（L${res.concept.depth}）`);
      }
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : '移動單元失敗');
    }
  };

  const renderConceptNode = (c: Concept, visualDepth: number): React.ReactNode => {
    const isSelected = selectedConceptId === c.id && activeView === 'chat';
    const sm = STAGE_META[c.stage] || STAGE_META.unread;
    const wCount = widgetCountByConcept[c.id] || 0;
    const kids = childrenMap.get(c.id) || [];
    const hasKids = kids.length > 0;
    const isCollapsed = Boolean(collapsedUnits[c.id]);
    const isDropTarget = dropHint?.targetId === c.id;
    const dropStyle: React.CSSProperties =
      isDropTarget && dropHint?.zone === 'inside'
        ? {
            background: 'var(--tag-blue-bg)',
            outline: '1px solid var(--accent-primary)',
          }
        : isDropTarget && dropHint?.zone === 'before'
        ? {
            boxShadow: 'inset 0 2px 0 0 var(--accent-primary)',
          }
        : isDropTarget && dropHint?.zone === 'after'
        ? {
            boxShadow: 'inset 0 -2px 0 0 var(--accent-primary)',
          }
        : {};

    return (
      <div key={c.id} className="space-y-0.5">
        <div
          draggable
          onDragStart={(e) => {
            setDraggingId(c.id);
            e.dataTransfer.effectAllowed = 'move';
            e.dataTransfer.setData('text/plain', c.id);
          }}
          onDragEnd={() => {
            setDraggingId(null);
            setDropHint(null);
          }}
          onDragOver={(e) => {
            const srcId = draggingId;
            if (!srcId || isSubtreeDescendant(srcId, c.id)) return;
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            const rect = e.currentTarget.getBoundingClientRect();
            const ratio = rect.height > 0 ? (e.clientY - rect.top) / rect.height : 0.5;
            const zone: 'before' | 'inside' | 'after' =
              ratio < 0.25 ? 'before' : ratio > 0.75 ? 'after' : 'inside';
            if (dropHint?.targetId !== c.id || dropHint.zone !== zone) {
              setDropHint({ targetId: c.id, zone });
            }
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
              setDropHint((prev) => (prev?.targetId === c.id ? null : prev));
            }
          }}
          onDrop={(e) => {
            e.preventDefault();
            const srcId = draggingId || e.dataTransfer.getData('text/plain');
            const zone = dropHint?.targetId === c.id ? dropHint.zone : 'inside';
            handleDropOnNode(c, zone, srcId);
          }}
          data-active={isSelected ? 'true' : 'false'}
          className={`notion-ghost-btn w-full px-1.5 py-1 text-[13px] flex items-start gap-0.5 group ${
            draggingId === c.id ? 'opacity-45' : ''
          }`}
          style={{
            color: isSelected ? 'var(--text-primary)' : 'var(--text-secondary)',
            fontWeight: isSelected ? 500 : visualDepth === 0 ? 500 : 400,
            ...dropStyle,
          }}
        >
          {hasKids ? (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                toggleUnitCollapse(c.id);
              }}
              aria-label={isCollapsed ? `展開「${c.title}」子單元` : `收合「${c.title}」子單元`}
              title={isCollapsed ? '展開子單元' : '收合子單元'}
              className="mt-[2px] w-4 h-4 rounded-[4px] flex items-center justify-center shrink-0 hover:bg-[var(--bg-active)] cursor-pointer"
              style={{ color: 'var(--text-muted)' }}
            >
              {isCollapsed ? <ChevronRight size={12.5} /> : <ChevronDown size={12.5} />}
            </button>
          ) : (
            <span className="mt-[2px] w-4 h-4 shrink-0" />
          )}

          <button
            type="button"
            onClick={() => {
              onSelectConcept(c.id);
              onChangeView('chat');
              onCloseMobile?.();
            }}
            title={`${c.title} (${sm.label})`}
            className="flex-1 min-w-0 text-left flex items-start justify-between gap-1.5 py-0.5 cursor-pointer"
          >
            <div className="flex items-start gap-1.5 min-w-0 flex-1">
              <span className="mt-[5px] shrink-0 flex items-center justify-center w-3 h-3">
                {c.stage === 'mastered' ? (
                  <Check size={11} strokeWidth={2.5} style={{ color: 'var(--accent-emerald)' }} />
                ) : (
                  <span
                    className="w-[7px] h-[7px] rounded-full transition-colors"
                    style={{
                      background: sm.filled ? sm.color : 'transparent',
                      border: sm.filled ? 'none' : '1.5px solid var(--text-muted)',
                    }}
                  />
                )}
              </span>
              <span className="leading-snug line-clamp-2 break-words">{c.title}</span>
            </div>

            <div className="flex items-center gap-1 shrink-0 ml-1 mt-[3px]">
              {wCount > 0 && (
                <span
                  className="opacity-65 group-hover:opacity-100"
                  style={{ color: 'var(--text-muted)' }}
                  title="包含互動圖解"
                >
                  <Zap size={11} />
                </span>
              )}
            </div>
          </button>

          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              setMovingUnit(c);
            }}
            aria-label={`移動「${c.title}」的層級位置`}
            title="移動單元至其他子單元底下／調整層級（亦可直接拖曳）"
            className={`mt-[1px] p-1 rounded-[4px] shrink-0 hover:bg-[var(--bg-active)] cursor-pointer transition-opacity ${
              isSelected ? 'opacity-70 hover:opacity-100' : 'opacity-0 group-hover:opacity-80 hover:!opacity-100'
            }`}
            style={{ color: 'var(--text-muted)' }}
          >
            <FolderInput size={12} />
          </button>
        </div>

        {hasKids && !isCollapsed && (
          <div
            className={`space-y-0.5 ${visualDepth < 6 ? 'ml-3.5 pl-1.5 border-l' : ''}`}
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            {kids.map((child) => renderConceptNode(child, visualDepth + 1))}
          </div>
        )}
      </div>
    );
  };

  return (
    <aside
      className="h-full flex flex-col border-r select-none pwa-safe-top"
      style={{ background: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
    >
      {/* Notion Workspace Header */}
      <div className="h-11 px-2.5 flex items-center justify-between gap-1 shrink-0">
        <div className="flex items-center gap-2 px-1.5 py-1 min-w-0">
          <div
            className="w-5 h-5 rounded-[4px] flex items-center justify-center text-[11px] font-semibold shrink-0"
            style={{
              background: 'var(--tag-blue-bg)',
              color: 'var(--accent-cyan)',
            }}
          >
            <Brain size={13} />
          </div>
          <span
            className="text-[13.5px] font-semibold truncate"
            style={{ color: 'var(--text-primary)' }}
          >
            CS Mentor
          </span>
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          {(onCollapseDesktop || onCloseMobile) && (
            <button
              onClick={() => {
                onCollapseDesktop?.();
                onCloseMobile?.();
              }}
              className="notion-ghost-btn p-1.5"
              title="收合側邊欄"
            >
              <ChevronsLeft size={15} />
            </button>
          )}
        </div>
      </div>

      {/* Notion Primary Navigation Items */}
      <div className="px-2 pb-2 space-y-0.5 shrink-0">
        <button
          onClick={() => {
            onChangeView('chat');
            onCloseMobile?.();
          }}
          data-active={activeView === 'chat' ? 'true' : 'false'}
          className="notion-ghost-btn w-full px-2.5 h-[30px] text-[13px] font-medium justify-start"
        >
          <MessageSquare size={14} className="shrink-0 opacity-80" />
          <span>導師工作台</span>
        </button>

        <button
          onClick={() => {
            onChangeView('record');
            onCloseMobile?.();
          }}
          data-active={activeView === 'record' ? 'true' : 'false'}
          className="notion-ghost-btn w-full px-2.5 h-[30px] text-[13px] font-medium justify-start"
        >
          <BarChart3 size={14} className="shrink-0 opacity-80" />
          <span>知識架構與資料庫</span>
        </button>
      </div>

      {/* Topic Selector */}
      <div className="px-2.5 pt-2 pb-2 border-t shrink-0" style={{ borderColor: 'var(--border-subtle)' }}>
        <div className="flex items-center justify-between px-1 mb-1">
          <label
            htmlFor="sidebar-topic-select"
            className="text-[11px] font-medium"
            style={{ color: 'var(--text-muted)' }}
          >
            學習主題 ({topics.length})
          </label>
          <button
            onClick={() => {
              onOpenNewTopic();
              onCloseMobile?.();
            }}
            className="text-[11px] hover:underline cursor-pointer"
            style={{ color: 'var(--text-muted)' }}
          >
            + 新增
          </button>
        </div>
        <select
          id="sidebar-topic-select"
          name="active_topic"
          value={activeTopic?.id || ''}
          onChange={(e) => onSelectTopic(e.target.value)}
          className="notion-input w-full px-2.5 py-1.5 text-[12.5px] font-medium cursor-pointer"
        >
          {topics.map((t) => (
            <option key={t.id} value={t.id}>
              {t.title} ({t.stats?.learned_concepts ?? 0}/{t.stats?.total_concepts ?? 0})
            </option>
          ))}
        </select>
      </div>

      {/* Notion Page Tree (Pure Recursive Learning Units) */}
      <div className="flex-1 overflow-y-auto px-2 py-2 space-y-2">
        {activeTopic && (
          <>
            <div className="flex items-center justify-between px-1.5">
              <span className="text-[11px] font-medium" style={{ color: 'var(--text-muted)' }}>
                學習單元 ({activeTopic.concepts.length})
              </span>
              <button
                onClick={() => {
                  onSelectConcept(null);
                  onChangeView('chat');
                  onCloseMobile?.();
                }}
                className="text-[11px] px-2 py-0.5 rounded-[5px] hover:bg-[var(--bg-hover)] cursor-pointer transition-colors"
                style={{
                  background:
                    selectedConceptId === null && activeView === 'chat'
                      ? 'var(--bg-active)'
                      : undefined,
                  color:
                    selectedConceptId === null && activeView === 'chat'
                      ? 'var(--text-primary)'
                      : 'var(--text-muted)',
                  fontWeight: selectedConceptId === null && activeView === 'chat' ? 500 : 400,
                }}
              >
                主題總覽
              </button>
            </div>

            <div className="space-y-0.5">
              {rootUnits.map((unit) => renderConceptNode(unit, 0))}
            </div>

            {activeTopic.capstone_questions.length > 0 && (
              <div className="pt-2 mt-2 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                <button
                  onClick={() => {
                    onStartCapstone();
                    onCloseMobile?.();
                  }}
                  className="notion-ghost-btn w-full px-2.5 py-1.5 text-[12.5px] font-medium justify-between"
                >
                  <span className="flex items-center gap-2">
                    <Award size={14} style={{ color: 'var(--accent-emerald)' }} />
                    <span>閉卷通關檢核</span>
                  </span>
                  <span
                    className="text-[11px] font-mono-tech"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {activeTopic.capstone_questions.length}
                  </span>
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {/* Notion Sidebar Footer (Account, Theme, Settings, Logout) */}
      <div
        className="px-2.5 pt-2 pwa-safe-bottom border-t flex items-center justify-between gap-1 shrink-0"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center gap-2 px-1 min-w-0">
          <div
            className="w-5 h-5 rounded-full flex items-center justify-center text-[10.5px] font-semibold uppercase shrink-0"
            style={{ background: 'var(--bg-active)', color: 'var(--text-secondary)' }}
          >
            {(username || 'S').slice(0, 1)}
          </div>
          <span className="text-[12.5px] truncate" style={{ color: 'var(--text-secondary)' }}>
            {username || 'shaofu'}
          </span>
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          <button
            onClick={onToggleTheme}
            className="notion-ghost-btn p-1.5"
            title={theme === 'dark' ? '切換為淺色模式' : '切換為深色模式'}
          >
            {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
          </button>
          <button
            onClick={() => {
              onOpenSettings();
              onCloseMobile?.();
            }}
            className="notion-ghost-btn p-1.5"
            title="系統、模型與密碼設定"
          >
            <Settings size={14} />
          </button>
          <button
            onClick={onLogout}
            className="notion-ghost-btn p-1.5"
            title={`登出 (${username || ''})`}
          >
            <LogOut size={14} />
          </button>
        </div>
      </div>

      {movingUnit && activeTopic && (
        <MoveUnitModal
          unit={movingUnit}
          allUnits={activeTopic.concepts}
          onClose={() => setMovingUnit(null)}
          onMoved={async (moved, msg) => {
            if (moved.parent_concept_id) {
              setCollapsedUnits((prev) => ({ ...prev, [moved.parent_concept_id!]: false }));
            }
            await onRefreshTopic?.();
            onNotify?.(msg);
          }}
        />
      )}
    </aside>
  );
};
