import React, { useEffect, useMemo, useState } from 'react';
import {
  BookMarked,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Edit3,
  EyeOff,
  FileText,
  FolderInput,
  GitBranch,
  Layers,
  Loader2,
  PanelRightClose,
  Plus,
  RotateCcw,
  ShieldAlert,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../api';
import type {
  AssessmentAudit,
  CognitiveStage,
  Concept,
  DifficultyLevel,
  DimensionKey,
  FeynmanNote,
  MetaInfo,
  ObsidianConceptLinks,
  SubunitReorgResult,
  TopicDetail,
} from '../types';
import { FeynmanNoteModal } from './FeynmanNoteModal';
import { MoveUnitModal } from './MoveUnitModal';
import { UnitBlueprintPanel } from './UnitBlueprintPanel';
import { UnitSourcesPanel } from './UnitSourcesPanel';

interface Props {
  topic: TopicDetail;
  concept: Concept | null;
  meta?: MetaInfo | null;
  theme: 'dark' | 'light';
  closedBook: boolean;
  onRefreshTopic: () => Promise<void>;
  onSelectConcept?: (conceptId: string) => void;
  openBlueprintSignal?: number;
  openSubunitsSignal?: number;
  openSourcesSignal?: number;
  onCollapse?: () => void;
  onNotify?: (msg: string) => void;
}

const STAGE_RANK: Record<string, number> = {
  unread: 0,
  read: 1,
  understood: 2,
  explained: 3,
  applied: 4,
  mastered: 5,
};

const STAGE_OPTIONS: Array<{ value: CognitiveStage; label: string }> = [
  { value: 'unread', label: '未讀 (unread)' },
  { value: 'read', label: '已讀 (read)' },
  { value: 'understood', label: '理解 (understood)' },
  { value: 'explained', label: '能白話解釋 (explained)' },
  { value: 'applied', label: '能實務應用 (applied)' },
  { value: 'mastered', label: '獨立掌握 (mastered)' },
];

const DIFFICULTY_OPTIONS: Array<{ value: DifficultyLevel; label: string }> = [
  { value: 'beginner', label: '入門直覺 (Beginner)' },
  { value: 'intermediate', label: '工程標準 (Intermediate)' },
  { value: 'advanced', label: '深入底層 (Advanced)' },
  { value: 'expert', label: '規格與邊界 (Expert)' },
];

const DIM_KEYS: DimensionKey[] = [
  'conceptual',
  'mechanism',
  'analytical',
  'practical',
  'problem_solving',
  'retention',
];

function resolveConceptNotes(c: Concept | null): FeynmanNote[] {
  if (!c) return [];
  if (c.feynman_notes && c.feynman_notes.length > 0) {
    return c.feynman_notes;
  }
  const raw = (c.feynman_note || '').trim();
  if (!raw) return [];
  const firstLine = raw.split('\n').find((l) => l.trim())?.trim() || '費曼筆記 1';
  return [
    {
      id: '__legacy__',
      title: firstLine.slice(0, 48),
      content: raw,
      created_at: c.updated_at || '',
      updated_at: c.updated_at || '',
    },
  ];
}

export const InspectorDrawer: React.FC<Props> = ({
  topic,
  concept,
  meta,
  theme,
  closedBook,
  onRefreshTopic,
  onSelectConcept,
  openBlueprintSignal,
  openSubunitsSignal,
  openSourcesSignal,
  onCollapse,
  onNotify,
}) => {
  // All sections below Feynman Notes are collapsed by default (dropdown style)
  const [openSubunits, setOpenSubunits] = useState(false);
  const [openUnitInfo, setOpenUnitInfo] = useState(false);
  const [openDocs, setOpenDocs] = useState(false);
  const [openAudits, setOpenAudits] = useState(false);

  useEffect(() => {
    if (openSubunitsSignal && openSubunitsSignal > 0) {
      setOpenSubunits(true);
    }
  }, [openSubunitsSignal]);

  const [vetoing, setVetoing] = useState<string | null>(null);
  const [reorganizing, setReorganizing] = useState(false);
  const [restoringLayout, setRestoringLayout] = useState(false);
  const [reorgError, setReorgError] = useState('');
  const [reorgFeedback, setReorgFeedback] = useState<{
    scopeKey: string;
    result: SubunitReorgResult;
  } | null>(null);

  const [movingTarget, setMovingTarget] = useState<Concept | null>(null);
  const [updatingProp, setUpdatingProp] = useState(false);
  const [obsidianLinks, setObsidianLinks] = useState<ObsidianConceptLinks | null>(null);

  const [modalState, setModalState] = useState<{
    targetConceptId: string;
    noteId: string | null;
    mode: 'view' | 'edit' | 'create';
  } | null>(null);

  const currentScopeKey = concept ? concept.id : `__topic__:${topic.id}`;

  useEffect(() => {
    // Close note modal & clear transient reorg error if user switches learning unit
    setModalState(null);
    setReorgError('');
    setObsidianLinks(null);
    if (!concept || !meta?.obsidian?.enabled) return;
    let cancelled = false;
    api
      .getConceptObsidian(concept.id, true)
      .then((res) => {
        if (cancelled) return;
        setObsidianLinks(res.links);
        if (res.changed) {
          onRefreshTopic().catch(() => {});
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [concept?.id, topic.id, meta?.obsidian?.enabled]);

  const notes = useMemo(() => resolveConceptNotes(concept), [concept]);

  // Recursive tree-ordered list of all subunits under the active unit (or all units at topic root)
  const subunitsList = useMemo(() => {
    const childrenMap = new Map<string | null, Concept[]>();
    const idSet = new Set(topic.concepts.map((c) => c.id));
    for (const c of topic.concepts) {
      const pid =
        c.parent_concept_id && idSet.has(c.parent_concept_id) ? c.parent_concept_id : null;
      const arr = childrenMap.get(pid) || [];
      arr.push(c);
      childrenMap.set(pid, arr);
    }

    const items: Array<{ unit: Concept; relDepth: number }> = [];
    const visited = new Set<string>();
    const walk = (parentId: string | null, relDepth: number) => {
      const kids = childrenMap.get(parentId) || [];
      for (const k of kids) {
        if (visited.has(k.id)) continue;
        visited.add(k.id);
        items.push({ unit: k, relDepth });
        walk(k.id, relDepth + 1);
      }
    };

    if (concept) {
      visited.add(concept.id);
      walk(concept.id, 0);
    } else {
      walk(null, 0);
    }
    return items;
  }, [topic.concepts, concept]);

  // When viewing Topic root (no single unit selected), aggregate notes across units for quick access
  const topicWideNotes = useMemo(() => {
    if (concept) return [];
    const items: Array<{ unit: Concept; note: FeynmanNote }> = [];
    for (const u of topic.concepts) {
      for (const n of resolveConceptNotes(u)) {
        items.push({ unit: u, note: n });
      }
    }
    return items;
  }, [concept, topic.concepts]);

  const modalConcept = useMemo(() => {
    if (!modalState) return null;
    if (concept && concept.id === modalState.targetConceptId) return concept;
    return topic.concepts.find((c) => c.id === modalState.targetConceptId) || null;
  }, [modalState, concept, topic.concepts]);

  const handleQuickDeleteNote = async (
    targetConcept: Concept,
    note: FeynmanNote,
    e: React.MouseEvent
  ) => {
    e.stopPropagation();
    if (!confirm(`確定刪除費曼筆記「${note.title}」？`)) return;
    if (note.id === '__legacy__') {
      await api.updateConcept(targetConcept.id, { feynman_notes: [] });
    } else {
      await api.deleteFeynmanNote(targetConcept.id, note.id);
    }
    await onRefreshTopic();
  };

  const handleVeto = async (audit: AssessmentAudit) => {
    setVetoing(audit.id);
    try {
      await api.vetoAudit(audit.id);
      await onRefreshTopic();
    } finally {
      setVetoing(null);
    }
  };

  const handleAutoReorganize = async (e?: React.MouseEvent) => {
    if (e) e.stopPropagation();
    if (reorganizing || restoringLayout || subunitsList.length < 2) return;

    setOpenSubunits(true);
    setReorganizing(true);
    setReorgError('');
    try {
      const res = concept
        ? await api.reorganizeSubunits(concept.id)
        : await api.reorganizeTopicUnits(topic.id);
      await onRefreshTopic();
      setReorgFeedback({ scopeKey: currentScopeKey, result: res });
      if (res.changed_count > 0) {
        onNotify?.(
          `已重排 ${res.changed_count} 個子單元（深度調整 ${res.reparented_count}・順序調整 ${res.reordered_count}）`
        );
      } else {
        onNotify?.('子單元目前的階層深度與順序已是最佳結構');
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : '自動重排子單元失敗';
      setReorgError(msg);
      onNotify?.(msg);
    } finally {
      setReorganizing(false);
    }
  };

  const handleUndoReorganize = async () => {
    if (
      !reorgFeedback ||
      reorgFeedback.scopeKey !== currentScopeKey ||
      reorgFeedback.result.previous_layout.length === 0 ||
      restoringLayout
    ) {
      return;
    }
    setRestoringLayout(true);
    setReorgError('');
    try {
      await api.restoreLayout(topic.id, reorgFeedback.result.previous_layout);
      await onRefreshTopic();
      setReorgFeedback(null);
      onNotify?.('已復原為重排前的子單元階層與順序');
    } catch (err) {
      const msg = err instanceof Error ? err.message : '復原失敗';
      setReorgError(msg);
    } finally {
      setRestoringLayout(false);
    }
  };

  const handleUpdateUnitProperty = async (
    patch: Partial<{ stage: CognitiveStage; difficulty: DifficultyLevel }>
  ) => {
    if (!concept || updatingProp) return;
    setUpdatingProp(true);
    try {
      await api.updateConcept(concept.id, patch);
      await onRefreshTopic();
    } finally {
      setUpdatingProp(false);
    }
  };

  const activeFeedback =
    reorgFeedback && reorgFeedback.scopeKey === currentScopeKey
      ? reorgFeedback.result
      : null;

  const scores = concept ? concept.dimension_scores : topic.dimension_scores;

  return (
    <aside
      className="h-full overflow-y-auto border-l px-3.5 py-3.5 space-y-3"
      style={{ background: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
    >
      {/* Top Inspector Header: Unit Info & Settings */}
      <div
        className="flex items-center justify-between gap-2 pb-2.5 border-b px-1"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center gap-1.5 min-w-0">
          <SlidersHorizontal
            size={13}
            className="shrink-0"
            style={{ color: 'var(--text-muted)' }}
          />
          <span
            className="text-[12px] font-semibold truncate"
            style={{ color: 'var(--text-secondary)' }}
          >
            {concept ? '單元資訊與設定' : '主題資訊與設定'}
          </span>
          {concept && (
            <span
              className="font-mono-tech text-[10.5px] px-1.5 py-0.2 rounded-[4px] shrink-0"
              style={{ background: 'var(--bg-active)', color: 'var(--text-muted)' }}
            >
              L{concept.depth}
            </span>
          )}
        </div>

        <div className="flex items-center gap-0.5 shrink-0">
          {onCollapse && (
            <button
              type="button"
              onClick={onCollapse}
              aria-label="收合右側欄"
              title="收合右側欄"
              className="notion-ghost-btn p-1 shrink-0"
            >
              <PanelRightClose size={14} />
            </button>
          )}
        </div>
      </div>

      {closedBook ? (
        <div
          className="rounded-[8px] p-4 space-y-1.5"
          style={{ background: 'var(--tag-red-bg)' }}
        >
          <div
            className="text-[12.5px] font-semibold flex items-center gap-1.5"
            style={{ color: 'var(--accent-coral)' }}
          >
            <EyeOff size={14} /> 閉卷模式啟動中
          </div>
          <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
            已暫時隱藏費曼筆記、概念摘要、類比與參考文件，請純靠主動回想作答。
          </p>
        </div>
      ) : (
        <>
          {/* 1. FIRST & PRIMARY: Multi-Note Feynman Notes List + Pop-up Modal */}
          <section
            className="space-y-2.5 pb-3.5 border-b"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <div className="flex items-center justify-between gap-2 px-1">
              <div className="flex items-center gap-1.5 min-w-0">
                <FileText size={13.5} style={{ color: 'var(--accent-primary)' }} />
                <span
                  className="text-[12.5px] font-semibold truncate"
                  style={{ color: 'var(--text-primary)' }}
                >
                  費曼白話筆記
                </span>
                {(concept ? notes.length : topicWideNotes.length) > 0 && (
                  <span
                    className="text-[10.5px] font-mono-tech px-1.5 py-0.2 rounded-[4px]"
                    style={{ background: 'var(--bg-active)', color: 'var(--text-muted)' }}
                  >
                    {concept ? notes.length : topicWideNotes.length}
                  </span>
                )}
              </div>

              {concept && (
                <button
                  type="button"
                  onClick={() =>
                    setModalState({
                      targetConceptId: concept.id,
                      noteId: null,
                      mode: 'create',
                    })
                  }
                  className="notion-ghost-btn px-2 py-1 text-[11.5px] font-medium shrink-0"
                  style={{ color: 'var(--accent-primary)' }}
                  title="新增一則費曼白話筆記"
                >
                  <Plus size={12.5} /> 新增
                </button>
              )}
            </div>

            {concept ? (
              notes.length === 0 ? (
                <button
                  type="button"
                  onClick={() =>
                    setModalState({
                      targetConceptId: concept.id,
                      noteId: null,
                      mode: 'create',
                    })
                  }
                  className="w-full text-left px-3 py-2.5 rounded-[6px] border border-dashed text-[12px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer flex items-center gap-1.5"
                  style={{
                    borderColor: 'var(--border-strong)',
                    color: 'var(--text-muted)',
                  }}
                >
                  <Plus size={13} className="shrink-0" />
                  <span>新增第一則費曼白話筆記...</span>
                </button>
              ) : (
                <ol className="space-y-0.5">
                  {notes.map((n, idx) => (
                    <li
                      key={n.id}
                      onClick={() =>
                        setModalState({
                          targetConceptId: concept.id,
                          noteId: n.id,
                          mode: 'view',
                        })
                      }
                      className="group flex items-center justify-between gap-1.5 px-2 py-1.5 rounded-[6px] text-[12.5px] cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                      title={`點擊開啟筆記：${n.title}`}
                    >
                      <div className="flex items-baseline gap-1.5 min-w-0 flex-1">
                        <span
                          className="font-mono-tech text-[11.5px] shrink-0 select-none"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          {idx + 1}.
                        </span>
                        <span
                          className="truncate font-medium"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          {n.title}
                        </span>
                      </div>

                      <div className="hidden group-hover:flex items-center gap-0.5 shrink-0">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            setModalState({
                              targetConceptId: concept.id,
                              noteId: n.id,
                              mode: 'edit',
                            });
                          }}
                          className="p-1 rounded hover:bg-[var(--bg-active)] cursor-pointer"
                          style={{ color: 'var(--text-muted)' }}
                          title="編輯筆記"
                        >
                          <Edit3 size={11.5} />
                        </button>
                        <button
                          type="button"
                          onClick={(e) => handleQuickDeleteNote(concept, n, e)}
                          className="p-1 rounded hover:bg-[var(--bg-active)] cursor-pointer"
                          style={{ color: 'var(--accent-coral)' }}
                          title="刪除筆記"
                        >
                          <Trash2 size={11.5} />
                        </button>
                      </div>
                    </li>
                  ))}
                </ol>
              )
            ) : topicWideNotes.length > 0 ? (
              <ol className="space-y-0.5">
                {topicWideNotes.map(({ unit, note }, idx) => (
                  <li
                    key={`${unit.id}_${note.id}`}
                    onClick={() =>
                      setModalState({
                        targetConceptId: unit.id,
                        noteId: note.id,
                        mode: 'view',
                      })
                    }
                    className="flex items-baseline gap-1.5 px-2 py-1.5 rounded-[6px] text-[12.5px] cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                    title={`${unit.title} — ${note.title}`}
                  >
                    <span
                      className="font-mono-tech text-[11.5px] shrink-0"
                      style={{ color: 'var(--text-muted)' }}
                    >
                      {idx + 1}.
                    </span>
                    <div className="min-w-0 flex-1">
                      <div
                        className="truncate font-medium"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        {note.title}
                      </div>
                      <div
                        className="text-[11px] truncate"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {unit.title}
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            ) : (
              <p className="px-1 text-[12px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                請先選擇左側任一學習單元以新增費曼白話筆記。
              </p>
            )}
          </section>
        </>
      )}

      {/* 1.25 4-part Unit Blueprint (hidden in closed-book mode) */}
      {!closedBook && concept && (
        <UnitBlueprintPanel
          key={`bp_${concept.id}`}
          concept={concept}
          onRefreshTopic={onRefreshTopic}
          onNotify={onNotify}
          openSignal={openBlueprintSignal}
        />
      )}

      {/* 1.5 NotebookLM-style per-unit source notebook */}
      {concept && <UnitSourcesPanel key={concept.id} concept={concept} onNotify={onNotify} openSignal={openSourcesSignal} />}

      {/* 2. COLLAPSED DROPDOWN: All Subunits under Current Unit + AI Auto-Reorganize by Content & Depth */}
      <section
        className="pb-2 border-b"
        style={{ borderColor: 'var(--border-subtle)' }}
      >
        <div className="flex items-center justify-between gap-1.5">
          <button
            type="button"
            onClick={() => setOpenSubunits((v) => !v)}
            aria-expanded={openSubunits}
            className="flex-1 min-w-0 flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
          >
            <span
              className="text-[12px] font-medium flex items-center gap-1.5 min-w-0"
              style={{ color: 'var(--text-secondary)' }}
            >
              {openSubunits ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              <GitBranch
                size={12.5}
                className="shrink-0"
                style={{ color: 'var(--accent-violet)' }}
              />
              <span className="truncate">{concept ? '子單元' : '全部學習單元'}</span>
            </span>
            <span
              className="text-[11px] font-mono-tech shrink-0"
              style={{ color: 'var(--text-muted)' }}
            >
              {subunitsList.length}
            </span>
          </button>

          {subunitsList.length >= 2 && (
            <button
              type="button"
              onClick={handleAutoReorganize}
              disabled={reorganizing || restoringLayout}
              className="notion-outline-btn px-2 py-1 text-[11px] font-medium shrink-0 inline-flex items-center gap-1 cursor-pointer disabled:opacity-60"
              style={{ color: 'var(--accent-violet)' }}
              title="依各子單元的內容關聯與概念深度，自動重排階層歸屬與先後順序"
            >
              {reorganizing ? (
                <>
                  <Loader2 size={11.5} className="animate-spin" />
                  <span>重排中</span>
                </>
              ) : (
                <>
                  <Sparkles size={11.5} />
                  <span>自動重排</span>
                </>
              )}
            </button>
          )}
        </div>

        {openSubunits && (
          <div className="px-1 pt-1.5 pb-1 space-y-2">
            {reorganizing && (
              <div
                className="px-2.5 py-2 rounded-[6px] text-[11.5px] flex items-center gap-2"
                style={{
                  background: 'var(--tag-purple-bg)',
                  color: 'var(--text-primary)',
                }}
              >
                <Loader2
                  size={13}
                  className="animate-spin shrink-0"
                  style={{ color: 'var(--accent-violet)' }}
                />
                <span className="leading-snug">
                  AI 正在分析各子單元的內容關聯與概念顆粒度，自動歸納階層深度與順序...
                </span>
              </div>
            )}

            {reorgError && (
              <div
                className="px-2.5 py-2 rounded-[6px] text-[11.5px] flex items-start justify-between gap-2"
                style={{
                  background: 'var(--tag-red-bg)',
                  color: 'var(--accent-coral)',
                }}
              >
                <span className="leading-snug">{reorgError}</span>
                <button
                  type="button"
                  onClick={() => setReorgError('')}
                  className="shrink-0 p-0.5 opacity-75 hover:opacity-100 cursor-pointer"
                  aria-label="關閉錯誤訊息"
                >
                  <X size={12} />
                </button>
              </div>
            )}

            {activeFeedback && !reorganizing && (
              <div
                className="p-2.5 rounded-[6px] text-[11.5px] space-y-1.5"
                style={{ background: 'var(--bg-elevated)' }}
              >
                <div className="flex items-center justify-between gap-1.5">
                  <span
                    className="notion-pill font-medium"
                    style={{
                      background:
                        activeFeedback.changed_count > 0
                          ? 'var(--tag-purple-bg)'
                          : 'var(--tag-gray-bg)',
                      color:
                        activeFeedback.changed_count > 0
                          ? 'var(--accent-violet)'
                          : 'var(--text-muted)',
                    }}
                  >
                    {activeFeedback.changed_count > 0
                      ? `已重排 ${activeFeedback.changed_count} 項（深度 ${activeFeedback.reparented_count}・順序 ${activeFeedback.reordered_count}）`
                      : '已是最佳結構'}
                  </span>

                  <div className="flex items-center gap-1.5 shrink-0">
                    {activeFeedback.previous_layout.length > 0 && (
                      <button
                        type="button"
                        onClick={handleUndoReorganize}
                        disabled={restoringLayout}
                        className="inline-flex items-center gap-0.5 text-[11px] font-medium hover:underline cursor-pointer disabled:opacity-60"
                        style={{ color: 'var(--accent-primary)' }}
                        title="還原為自動重排前的階層與順序"
                      >
                        <RotateCcw size={10.5} />
                        <span>{restoringLayout ? '復原中' : '復原'}</span>
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() => setReorgFeedback(null)}
                      className="p-0.5 rounded hover:bg-[var(--bg-active)] cursor-pointer"
                      style={{ color: 'var(--text-muted)' }}
                      title="關閉重排摘要"
                    >
                      <X size={11.5} />
                    </button>
                  </div>
                </div>

                {activeFeedback.summary && (
                  <p className="leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    {activeFeedback.summary}
                  </p>
                )}
              </div>
            )}

            {subunitsList.length === 0 ? (
              <p
                className="px-1.5 py-1 text-[12px] leading-relaxed"
                style={{ color: 'var(--text-muted)' }}
              >
                此單元目前尚無子單元，可由對話上方「展開子單元」新增。
              </p>
            ) : (
              <>
                <div className="max-h-72 overflow-y-auto space-y-0.5 pr-0.5">
                  {subunitsList.map(({ unit, relDepth }) => {
                    const done = (STAGE_RANK[unit.stage] ?? 0) >= 3;
                    return (
                      <div
                        key={unit.id}
                        className="group w-full rounded-[6px] text-[12.5px] flex items-center justify-between gap-1 transition-colors hover:bg-[var(--bg-hover)] pr-1.5"
                        style={{
                          paddingLeft: `${8 + Math.min(relDepth, 5) * 12}px`,
                        }}
                      >
                        <button
                          type="button"
                          onClick={() => onSelectConcept?.(unit.id)}
                          title={unit.title}
                          className="flex-1 min-w-0 py-1.5 text-left flex items-center gap-1.5 cursor-pointer"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          {done ? (
                            <Check
                              size={12}
                              className="shrink-0"
                              style={{ color: 'var(--accent-emerald)' }}
                            />
                          ) : (
                            <GitBranch
                              size={11.5}
                              className="shrink-0"
                              style={{ color: 'var(--accent-violet)' }}
                            />
                          )}
                          <span className="truncate leading-snug">{unit.title}</span>
                        </button>

                        <div className="flex items-center gap-1 shrink-0">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setMovingTarget(unit);
                            }}
                            className="hidden group-hover:inline-flex p-1 rounded hover:bg-[var(--bg-active)] cursor-pointer"
                            style={{ color: 'var(--text-muted)' }}
                            title={`手動調整「${unit.title}」位置`}
                          >
                            <FolderInput size={11.5} />
                          </button>
                          <span
                            className="font-mono-tech text-[10.5px]"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            L{unit.depth}
                          </span>
                        </div>
                      </div>
                    );
                  })}
                </div>
                {subunitsList.length === 1 && (
                  <p className="px-1.5 text-[11px]" style={{ color: 'var(--text-muted)' }}>
                    當子單元達 2 個以上時，可一鍵依內容與深度自動重排。
                  </p>
                )}
              </>
            )}
          </div>
        )}
      </section>

      {!closedBook && (
        <>
          {/* 3. COLLAPSED BY DEFAULT: Current Learning Unit Settings & 6-Dimension Scores */}
          <section
            className="pb-2 border-b"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <button
              type="button"
              onClick={() => setOpenUnitInfo((v) => !v)}
              aria-expanded={openUnitInfo}
              className="w-full flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
            >
              <span
                className="text-[12px] font-medium flex items-center gap-1.5 min-w-0"
                style={{ color: 'var(--text-secondary)' }}
              >
                {openUnitInfo ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <Layers size={12.5} className="shrink-0" />
                <span className="truncate">
                  {concept ? `單元屬性與掌握度` : '主題能力維度'}
                </span>
              </span>
              {concept && (
                <span
                  className="text-[11px] font-mono-tech shrink-0"
                  style={{ color: 'var(--text-muted)' }}
                >
                  {concept.stage}
                </span>
              )}
            </button>

            {openUnitInfo && (
              <div className="px-1.5 pt-2.5 pb-1.5 space-y-3">
                {concept && (
                  <div className="space-y-2.5">
                    <div
                      className="text-[13px] font-semibold leading-snug"
                      style={{ color: 'var(--text-primary)' }}
                    >
                      {concept.title}
                    </div>

                    {concept.summary && (
                      <p
                        className="text-[12px] leading-relaxed"
                        style={{ color: 'var(--text-secondary)' }}
                      >
                        {concept.summary}
                      </p>
                    )}

                    {/* Quick Unit Settings: Stage, Difficulty, Hierarchy Position */}
                    <div
                      className="p-2.5 rounded-[6px] space-y-2 text-[12px]"
                      style={{ background: 'var(--bg-elevated)' }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                          掌握階段
                        </span>
                        <select
                          value={concept.stage}
                          disabled={updatingProp}
                          onChange={(e) =>
                            handleUpdateUnitProperty({
                              stage: e.target.value as CognitiveStage,
                            })
                          }
                          className="notion-input py-1 px-2 text-[11.5px] max-w-[165px]"
                        >
                          {STAGE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="flex items-center justify-between gap-2">
                        <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                          講解深度
                        </span>
                        <select
                          value={concept.difficulty}
                          disabled={updatingProp}
                          onChange={(e) =>
                            handleUpdateUnitProperty({
                              difficulty: e.target.value as DifficultyLevel,
                            })
                          }
                          className="notion-input py-1 px-2 text-[11.5px] max-w-[165px]"
                        >
                          {DIFFICULTY_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      <div className="flex items-center justify-between gap-2 pt-0.5">
                        <span className="shrink-0" style={{ color: 'var(--text-muted)' }}>
                          階層位置
                        </span>
                        <button
                          type="button"
                          onClick={() => setMovingTarget(concept)}
                          className="notion-outline-btn px-2 py-1 text-[11.5px] inline-flex items-center gap-1 cursor-pointer"
                        >
                          <FolderInput size={11.5} />
                          <span>調整上層／順序 (L{concept.depth})</span>
                        </button>
                      </div>
                    </div>
                  </div>
                )}

                {concept?.analogy && (
                  <div
                    className="text-[12px] leading-relaxed p-2.5 rounded-[6px]"
                    style={{
                      background: 'var(--bg-elevated)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                      直覺類比：
                    </span>
                    {concept.analogy}
                  </div>
                )}

                <div className="space-y-2">
                  {DIM_KEYS.map((k) => {
                    const d = scores[k];
                    const val = d?.score ?? 0;
                    const pct = (val / 4) * 100;
                    return (
                      <div key={k} className="text-[12px]">
                        <div className="flex justify-between mb-1">
                          <span style={{ color: 'var(--text-secondary)' }}>
                            {d?.label_zh || k}
                          </span>
                          <span
                            className="font-mono-tech text-[11px]"
                            style={{ color: 'var(--text-muted)' }}
                          >
                            {val}/4
                          </span>
                        </div>
                        <div
                          className="h-1 rounded-full overflow-hidden"
                          style={{ background: 'var(--bg-active)' }}
                        >
                          <div
                            className="h-full rounded-full transition-all"
                            style={{
                              width: `${pct}%`,
                              background:
                                k === 'retention'
                                  ? 'var(--accent-emerald)'
                                  : 'var(--accent-primary)',
                            }}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
          </section>

          {/* 4. COLLAPSED BY DEFAULT: Reference Docs Quick Lookup */}
          <section
            className="pb-2 border-b"
            style={{ borderColor: 'var(--border-subtle)' }}
          >
            <button
              type="button"
              onClick={() => setOpenDocs((v) => !v)}
              aria-expanded={openDocs}
              className="w-full flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
            >
              <span
                className="text-[12px] font-medium flex items-center gap-1.5"
                style={{ color: 'var(--text-secondary)' }}
              >
                {openDocs ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                <BookMarked size={12.5} />
                <span>權威對照文件</span>
              </span>
              <span className="text-[11px] font-mono-tech" style={{ color: 'var(--text-muted)' }}>
                {topic.reference_docs.length}
              </span>
            </button>

            {openDocs && (
              <div className="px-1.5 pt-2 pb-1 space-y-1.5">
                {topic.reference_docs.length === 0 ? (
                  <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                    此主題尚無設定權威對照規格文件。
                  </p>
                ) : (
                  topic.reference_docs.map((doc, i) => (
                    <div
                      key={i}
                      className="p-2.5 rounded-[6px] text-[12px] space-y-0.5"
                      style={{ background: 'var(--bg-elevated)' }}
                    >
                      <div
                        className="font-mono-tech text-[10.5px]"
                        style={{ color: 'var(--text-muted)' }}
                      >
                        {doc.chapters}
                      </div>
                      <div className="font-medium" style={{ color: 'var(--text-primary)' }}>
                        {doc.title}
                      </div>
                      <div className="text-[11.5px]" style={{ color: 'var(--text-secondary)' }}>
                        {doc.focus}
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}
          </section>
        </>
      )}

      {/* 5. COLLAPSED BY DEFAULT: Recent SQLite Assessor Audits */}
      <section className="pb-2">
        <button
          type="button"
          onClick={() => setOpenAudits((v) => !v)}
          aria-expanded={openAudits}
          className="w-full flex items-center justify-between gap-2 px-1.5 py-1.5 rounded-[6px] transition-colors hover:bg-[var(--bg-hover)] cursor-pointer text-left"
        >
          <span
            className="text-[12px] font-medium flex items-center gap-1.5"
            style={{ color: 'var(--text-secondary)' }}
          >
            {openAudits ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
            <CheckCircle2 size={12.5} />
            <span>評估寫入紀錄</span>
          </span>
          <span className="text-[11px] font-mono-tech" style={{ color: 'var(--text-muted)' }}>
            {topic.recent_audits.length}
          </span>
        </button>

        {openAudits && (
          <div className="px-1.5 pt-2 pb-1">
            {topic.recent_audits.length === 0 ? (
              <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-muted)' }}>
                提交白話解釋或測驗作答後，獨立 Assessor 會核對原話證據並同步分數。
              </p>
            ) : (
              <div className="space-y-2">
                {topic.recent_audits.slice(0, 6).map((aud) => (
                  <div
                    key={aud.id}
                    className="p-2.5 rounded-[6px] text-[11.5px] space-y-1.5"
                    style={{ background: 'var(--bg-elevated)' }}
                  >
                    <div className="flex items-center justify-between gap-1">
                      <span
                        className="notion-pill"
                        style={{
                          background:
                            aud.status === 'applied'
                              ? 'var(--tag-green-bg)'
                              : aud.status === 'vetoed'
                              ? 'var(--tag-red-bg)'
                              : 'var(--tag-gray-bg)',
                          color:
                            aud.status === 'applied'
                              ? 'var(--accent-emerald)'
                              : aud.status === 'vetoed'
                              ? 'var(--accent-coral)'
                              : 'var(--text-muted)',
                        }}
                      >
                        {aud.status === 'applied'
                          ? '已同步'
                          : aud.status === 'vetoed'
                          ? '已還原'
                          : aud.status === 'failed'
                          ? '已略過'
                          : '未更動'}
                      </span>
                      {aud.status === 'applied' && (
                        <button
                          type="button"
                          onClick={() => handleVeto(aud)}
                          disabled={vetoing === aud.id}
                          className="inline-flex items-center gap-0.5 text-[11px] hover:underline cursor-pointer"
                          style={{ color: 'var(--text-muted)' }}
                        >
                          <RotateCcw size={10} /> 還原
                        </button>
                      )}
                    </div>

                    {aud.summary && (
                      <div style={{ color: 'var(--text-secondary)' }}>{aud.summary}</div>
                    )}

                    {(aud.applied_changes.dimension_updates || []).map((u, idx) => (
                      <div
                        key={idx}
                        className="text-[11px] font-mono-tech"
                        style={{ color: 'var(--accent-cyan)' }}
                      >
                        {u.dimension}: {u.old_score} → {u.new_score}
                        {u.clamped ? ' (±1)' : ''}
                      </div>
                    ))}

                    {(aud.applied_changes.rejected_updates || []).length > 0 && (
                      <div
                        className="text-[11px] flex items-center gap-1"
                        style={{ color: 'var(--accent-amber)' }}
                      >
                        <ShieldAlert size={11} /> 攔截{' '}
                        {aud.applied_changes.rejected_updates!.length} 筆無證據評分
                      </div>
                    )}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Feynman Note Pop-up Modal */}
      {modalState && modalConcept && (
        <FeynmanNoteModal
          concept={modalConcept}
          initialNoteId={modalState.noteId}
          initialMode={modalState.mode}
          theme={theme}
          obsidianFeynmanUrl={
            concept && modalConcept.id === concept.id ? obsidianLinks?.feynman_url : null
          }
          onClose={() => setModalState(null)}
          onRefreshTopic={onRefreshTopic}
        />
      )}

      {/* Manual Unit Move / Reparent Modal */}
      {movingTarget && (
        <MoveUnitModal
          unit={movingTarget}
          allUnits={topic.concepts}
          onClose={() => setMovingTarget(null)}
          onMoved={async (_moved, msg) => {
            await onRefreshTopic();
            onNotify?.(msg);
          }}
        />
      )}
    </aside>
  );
};
