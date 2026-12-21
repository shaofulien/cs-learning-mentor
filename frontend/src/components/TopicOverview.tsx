import React, { useMemo, useState } from 'react';
import {
  ArrowRight,
  Award,
  BookOpen,
  Check,
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Layers,
  Loader2,
  Network,
  Play,
  RefreshCw,
} from 'lucide-react';
import type { CognitiveStage, Concept, TopicDetail } from '../types';
import { api } from '../api';
import { isResearchActive, isResearchEnabled, refreshTopicSourcesOverview, useTopicSourcesOverview } from '../sourcesStore';

export interface BackgroundUnitStreamSummary {
  threadKey: string;
  conceptId: string | null;
  unitTitle: string;
}

interface Props {
  topic: TopicDetail;
  onSelectConcept: (conceptId: string) => void;
  onOpenSubunitsInspector?: () => void;
  onOpenCapstoneOverview?: () => void;
  onRefreshTopic?: () => Promise<void>;
  onNotify?: (msg: string) => void;
  backgroundStreams?: BackgroundUnitStreamSummary[];
}

const STAGE_RANK: Record<CognitiveStage, number> = {
  unread: 0,
  read: 1,
  understood: 2,
  explained: 3,
  applied: 4,
  mastered: 5,
};

const STAGE_META: Record<
  CognitiveStage,
  { label: string; color: string; bg: string; filled: boolean }
> = {
  unread: {
    label: '未開始',
    color: 'var(--text-muted)',
    bg: 'var(--tag-gray-bg)',
    filled: false,
  },
  read: {
    label: '已講解',
    color: 'var(--text-secondary)',
    bg: 'var(--tag-gray-bg)',
    filled: true,
  },
  understood: {
    label: '已理解',
    color: 'var(--accent-cyan)',
    bg: 'var(--tag-blue-bg)',
    filled: true,
  },
  explained: {
    label: '能白話解釋',
    color: 'var(--accent-violet)',
    bg: 'var(--tag-purple-bg)',
    filled: true,
  },
  applied: {
    label: '能應用',
    color: 'var(--accent-amber)',
    bg: 'var(--tag-amber-bg)',
    filled: true,
  },
  mastered: {
    label: '已掌握',
    color: 'var(--accent-emerald)',
    bg: 'var(--tag-green-bg)',
    filled: true,
  },
};

const DIFFICULTY_LABEL: Record<string, string> = {
  beginner: '入門直覺 · Beginner',
  intermediate: '工程標準 · Intermediate',
  advanced: '深入底層 · Advanced',
  expert: '規格與邊界 · Expert',
};

interface ChapterCardStats {
  root: Concept;
  directChildren: Concept[];
  descendantCount: number;
  totalInSubtree: number;
  startedInSubtree: number;
  completedInSubtree: number;
  widgetCountInSubtree: number;
  nextUnitInSubtree: Concept;
}

export const TopicOverview: React.FC<Props> = ({
  topic,
  onSelectConcept,
  onOpenCapstoneOverview,
  onRefreshTopic,
  onNotify,
  backgroundStreams = [],
}) => {
  const [expandedChapterIds, setExpandedChapterIds] = useState<Record<string, boolean>>({});
  const sourcesOverview = useTopicSourcesOverview(topic.id);
  const [researchBusy, setResearchBusy] = useState(false);
  const [researchMsg, setResearchMsg] = useState('');
  const [obsidianSyncing, setObsidianSyncing] = useState(false);
  const [obsidianLinks, setObsidianLinks] = useState(topic.obsidian || null);

  React.useEffect(() => {
    setObsidianLinks(topic.obsidian || null);
  }, [topic.id, topic.obsidian]);

  const handleSyncTopicObsidian = async () => {
    if (obsidianSyncing) return;
    setObsidianSyncing(true);
    try {
      const res = await api.syncTopicObsidian(topic.id);
      setObsidianLinks(res.links);
      await onRefreshTopic?.();
      onNotify?.(
        res.pulled > 0
          ? `已雙向同步 ${res.total} 個單元至 Shaodian（並拉回 ${res.pulled} 篇外部編輯）`
          : `已同步 ${res.total} 個單元與主題總覽至 Shaodian`
      );
    } catch (e) {
      onNotify?.(e instanceof Error ? e.message : '同步至 Shaodian 失敗');
    } finally {
      setObsidianSyncing(false);
    }
  };
  const sourceStats = useMemo(() => {
    let withSources = 0;
    let active = 0;
    for (const c of topic.concepts) {
      const info = sourcesOverview[c.id];
      if (info && info.enabled_count > 0) withSources += 1;
      if (info && isResearchActive(info.research_status)) active += 1;
    }
    return { withSources, active, missing: topic.concepts.length - withSources };
  }, [topic.concepts, sourcesOverview]);
  const handleResearchMissing = async () => {
    setResearchBusy(true);
    setResearchMsg('');
    try {
      const r = await api.researchMissing(topic.id);
      setResearchMsg(r.queued > 0 ? `已排入 ${r.queued} 個單元，研究 Agent 會在背景逐一搜尋（每個約 1–2 分鐘）` : '沒有需要補搜的單元');
      await refreshTopicSourcesOverview(topic.id);
    } catch (e) {
      setResearchMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setResearchBusy(false);
    }
  };

  const toggleExpandChapter = (unitId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setExpandedChapterIds((prev) => ({ ...prev, [unitId]: !prev[unitId] }));
  };

  const {
    chapterCards,
    childrenMap,
    totalUnits,
    startedUnits,
    completedUnits,
    recommendedUnit,
    hasStartedAny,
  } = useMemo(() => {
    const idSet = new Set(topic.concepts.map((c) => c.id));
    const cMap = new Map<string, Concept[]>();
    const roots: Concept[] = [];

    for (const c of topic.concepts) {
      if (c.parent_concept_id && idSet.has(c.parent_concept_id)) {
        const arr = cMap.get(c.parent_concept_id) || [];
        arr.push(c);
        cMap.set(c.parent_concept_id, arr);
      } else {
        roots.push(c);
      }
    }

    const widgetsByConcept: Record<string, number> = {};
    for (const w of topic.widgets) {
      if (w.pinned && w.concept_id) {
        widgetsByConcept[w.concept_id] = (widgetsByConcept[w.concept_id] || 0) + 1;
      }
    }

    const orderedTreeUnits: Concept[] = [];

    const cards: ChapterCardStats[] = roots.map((root) => {
      const subtree: Concept[] = [];
      const visited = new Set<string>();
      const walk = (node: Concept) => {
        if (visited.has(node.id)) return;
        visited.add(node.id);
        subtree.push(node);
        orderedTreeUnits.push(node);
        for (const child of cMap.get(node.id) || []) {
          walk(child);
        }
      };
      walk(root);

      let started = 0;
      let completed = 0;
      let widgets = 0;
      let firstUnfinished: Concept | null = null;
      let firstInProgress: Concept | null = null;

      for (const u of subtree) {
        const rank = STAGE_RANK[u.stage] ?? 0;
        if (rank >= 1) started += 1;
        if (rank >= 4) completed += 1;
        if (rank >= 1 && rank < 4 && !firstInProgress) {
          firstInProgress = u;
        }
        if (rank < 4 && !firstUnfinished) {
          firstUnfinished = u;
        }
        widgets += widgetsByConcept[u.id] || 0;
      }

      return {
        root,
        directChildren: cMap.get(root.id) || [],
        descendantCount: Math.max(0, subtree.length - 1),
        totalInSubtree: subtree.length,
        startedInSubtree: started,
        completedInSubtree: completed,
        widgetCountInSubtree: widgets,
        nextUnitInSubtree: firstInProgress || firstUnfinished || root,
      };
    });

    const total = topic.concepts.length;
    let startedTotal = 0;
    let completedTotal = 0;
    for (const c of topic.concepts) {
      const r = STAGE_RANK[c.stage] ?? 0;
      if (r >= 1) startedTotal += 1;
      if (r >= 4) completedTotal += 1;
    }

    const scanOrder = orderedTreeUnits.length > 0 ? orderedTreeUnits : topic.concepts;
    const inProgressCandidate =
      scanOrder.find((u) => {
        const r = STAGE_RANK[u.stage] ?? 0;
        return r >= 1 && r < 4;
      }) || null;
    const unreadCandidate = scanOrder.find((u) => (STAGE_RANK[u.stage] ?? 0) < 4) || null;
    const rec = inProgressCandidate || unreadCandidate || roots[0] || topic.concepts[0] || null;

    return {
      chapterCards: cards,
      childrenMap: cMap,
      totalUnits: total,
      startedUnits: startedTotal,
      completedUnits: completedTotal,
      recommendedUnit: rec,
      hasStartedAny: startedTotal > 0,
    };
  }, [topic.concepts, topic.widgets]);

  const progressPct = totalUnits > 0 ? Math.round((startedUnits / totalUnits) * 100) : 0;
  const completedPct = totalUnits > 0 ? Math.round((completedUnits / totalUnits) * 100) : 0;

  const renderNestedSubunitList = (units: Concept[], depthLevel: number): React.ReactNode => {
    return (
      <div className="space-y-1">
        {units.map((u) => {
          const sm = STAGE_META[u.stage] || STAGE_META.unread;
          const subKids = childrenMap.get(u.id) || [];
          return (
            <div key={u.id} className="space-y-1">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onSelectConcept(u.id);
                }}
                className="w-full text-left px-2.5 py-1.5 rounded-[6px] flex items-center justify-between gap-2 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer group/sub"
              >
                <div
                  className="flex items-center gap-2 min-w-0"
                  style={{ paddingLeft: `${Math.min(depthLevel, 4) * 14}px` }}
                >
                  <span className="shrink-0 flex items-center justify-center w-3.5 h-3.5">
                    {u.stage === 'mastered' ? (
                      <Check size={11} strokeWidth={2.6} style={{ color: 'var(--accent-emerald)' }} />
                    ) : (
                      <span
                        className="w-[7px] h-[7px] rounded-full"
                        style={{
                          background: sm.filled ? sm.color : 'transparent',
                          border: sm.filled ? 'none' : '1.5px solid var(--text-muted)',
                        }}
                      />
                    )}
                  </span>
                  <span
                    className="text-[13px] truncate group-hover/sub:underline"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {u.title}
                  </span>
                </div>

                <ArrowRight
                  size={12}
                  className="opacity-0 group-hover/sub:opacity-80 transition-opacity shrink-0"
                  style={{ color: 'var(--text-muted)' }}
                />
              </button>
              {subKids.length > 0 && renderNestedSubunitList(subKids, depthLevel + 1)}
            </div>
          );
        })}
      </div>
    );
  };

  const activeUnitBgStreams = backgroundStreams.filter((s) => Boolean(s.conceptId));

  return (
    <div className="h-full flex flex-col min-h-0" style={{ background: 'var(--bg-canvas)' }}>
      {/* Optional Background Unit Stream Strip (if a learning unit is currently generating a reply) */}
      {activeUnitBgStreams.length > 0 && (
        <div
          className="px-4 sm:px-6 py-1.5 border-b flex items-center justify-between gap-2 text-[12px] shrink-0"
          style={{ background: 'var(--bg-sidebar)', borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <Loader2 size={12} className="animate-spin shrink-0" style={{ color: 'var(--accent-cyan)' }} />
            <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
              學習單元《{activeUnitBgStreams[0].unitTitle}》正在背景生成回覆
              {activeUnitBgStreams.length > 1 ? `（共 ${activeUnitBgStreams.length} 個單元）` : ''}
            </span>
          </div>
          <button
            type="button"
            onClick={() => {
              if (activeUnitBgStreams[0].conceptId) {
                onSelectConcept(activeUnitBgStreams[0].conceptId);
              }
            }}
            className="notion-outline-btn px-2 py-0.5 text-[11.5px] shrink-0"
          >
            切回該單元 <ArrowRight size={11} />
          </button>
        </div>
      )}

      {/* Clean Notion Course Directory & Overview Canvas */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-8 py-7">
        <div className="max-w-3xl mx-auto space-y-7">
          {/* 1. Topic Header & Goal (Clean Notion Style, No Tag Clutter) */}
          <header className="space-y-3 pb-5 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
            <h1
              className="text-[23px] sm:text-[27px] font-semibold tracking-tight leading-snug"
              style={{ color: 'var(--text-primary)' }}
            >
              {topic.title}
            </h1>

            {topic.description && (
              <p
                className="text-[14px] leading-relaxed"
                style={{ color: 'var(--text-secondary)' }}
              >
                {topic.description}
              </p>
            )}

            {/* Subtle Topic-level Shaodian Links */}
            {obsidianLinks?.enabled && (
              <div className="flex items-center gap-1 flex-wrap text-[12px]">
                <a
                  href={obsidianLinks.moc_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="notion-ghost-btn px-2 py-1 text-[12px] inline-flex items-center gap-1.5"
                  style={{ color: 'var(--text-secondary)' }}
                  title={`在 Shaodian 開啟 ${obsidianLinks.moc_path}`}
                >
                  <ExternalLink size={12} />
                  <span>Shaodian 總覽</span>
                </a>
                <a
                  href={obsidianLinks.graph_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="notion-ghost-btn px-2 py-1 text-[12px] inline-flex items-center gap-1.5"
                  style={{ color: 'var(--text-secondary)' }}
                  title="開啟 Shaodian 雙向連結知識圖譜"
                >
                  <Network size={12} />
                  <span>知識圖譜</span>
                </a>
                <button
                  type="button"
                  onClick={handleSyncTopicObsidian}
                  disabled={obsidianSyncing}
                  className="notion-ghost-btn px-2 py-1 text-[12px] inline-flex items-center gap-1.5 disabled:opacity-60"
                  style={{ color: 'var(--text-secondary)' }}
                  title="雙向同步全部單元的白話講解、費曼筆記與雙向連結至 Shaodian Vault"
                >
                  <RefreshCw size={12} className={obsidianSyncing ? 'animate-spin' : ''} />
                  <span>{obsidianSyncing ? '同步中...' : '同步全部筆記'}</span>
                </button>
              </div>
            )}

            {/* Progress & Continue CTA Bar */}
            {totalUnits > 0 && (
              <div
                className="mt-3 rounded-[10px] p-4 border flex flex-col sm:flex-row sm:items-center justify-between gap-4"
                style={{
                  background: 'var(--bg-sidebar)',
                  borderColor: 'var(--border-subtle)',
                }}
              >
                <div className="space-y-2 flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-3 text-[12.5px]">
                    <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                      整體學習進度
                    </span>
                    <span className="font-mono-tech text-[12px]" style={{ color: 'var(--text-secondary)' }}>
                      已推進 {startedUnits}/{totalUnits} 單元（{progressPct}%）· 已驗收掌握 {completedUnits}（{completedPct}%）
                    </span>
                  </div>

                  <div
                    className="h-1.5 w-full rounded-full overflow-hidden flex"
                    style={{ background: 'var(--bg-active)' }}
                  >
                    {completedPct > 0 && (
                      <div
                        className="h-full transition-all"
                        style={{
                          width: `${completedPct}%`,
                          background: 'var(--accent-emerald)',
                        }}
                      />
                    )}
                    {progressPct > completedPct && (
                      <div
                        className="h-full transition-all"
                        style={{
                          width: `${progressPct - completedPct}%`,
                          background: 'var(--accent-primary)',
                        }}
                      />
                    )}
                  </div>
                </div>

                {recommendedUnit && (
                  <button
                    type="button"
                    onClick={() => onSelectConcept(recommendedUnit.id)}
                    className="notion-primary-btn px-3.5 py-2 text-[13px] shrink-0 max-w-full sm:max-w-[260px]"
                    title={`進入學習單元：${recommendedUnit.title}`}
                  >
                    <Play size={12.5} className="shrink-0" />
                    <span className="truncate">
                      {hasStartedAny ? `繼續：${recommendedUnit.title}` : `從第一章開始學習`}
                    </span>
                  </button>
                )}
              </div>
            )}
          </header>

          {/* 2. Top-Level Learning Units (L0 Chapters Directory) */}
          <section className="space-y-3">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Layers size={15} style={{ color: 'var(--text-secondary)' }} />
                <h2 className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  課程目錄（{chapterCards.length}）
                </h2>
              </div>

              {isResearchEnabled() && (sourceStats.missing > 0 || sourceStats.active > 0) && (
                <button
                  type="button"
                  onClick={handleResearchMissing}
                  disabled={researchBusy || sourceStats.missing === 0}
                  className="notion-ghost-btn px-2.5 py-1 text-[12px] disabled:opacity-60"
                  title="讓研究 Agent 為尚未有來源的學習單元搜尋資料"
                >
                  {researchBusy || sourceStats.active > 0 ? (
                    <Loader2 size={12.5} className="animate-spin" />
                  ) : (
                    <BookOpen size={12.5} />
                  )}
                  <span>
                    {sourceStats.active > 0
                      ? `來源搜尋中（${sourceStats.active}）`
                      : `補搜缺來源單元（${sourceStats.missing}）`}
                  </span>
                </button>
              )}
            </div>
            {researchMsg && (
              <div className="text-[12px] -mt-1" style={{ color: 'var(--text-muted)' }}>
                {researchMsg}
              </div>
            )}

            {chapterCards.length === 0 ? (
              <div
                className="rounded-[10px] p-6 border text-center text-[13.5px]"
                style={{
                  background: 'var(--bg-sidebar)',
                  borderColor: 'var(--border-subtle)',
                  color: 'var(--text-muted)',
                }}
              >
                此主題目前尚無學習單元。
              </div>
            ) : (
              <div className="space-y-2.5">
                {chapterCards.map((card, idx) => {
                  const { root, descendantCount, totalInSubtree, startedInSubtree, completedInSubtree, widgetCountInSubtree, directChildren } = card;
                  const isExpanded = Boolean(expandedChapterIds[root.id]);
                  const chapterStartedPct =
                    totalInSubtree > 0 ? Math.round((startedInSubtree / totalInSubtree) * 100) : 0;
                  const chapterCompletedPct =
                    totalInSubtree > 0 ? Math.round((completedInSubtree / totalInSubtree) * 100) : 0;

                  return (
                    <div
                      key={root.id}
                      className="rounded-[10px] border transition-colors overflow-hidden"
                      style={{
                        background: 'var(--bg-sidebar)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      {/* Main Clickable Chapter Card -> Enters L0 Learning Unit */}
                      <div
                        role="button"
                        tabIndex={0}
                        onClick={() => onSelectConcept(root.id)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            onSelectConcept(root.id);
                          }
                        }}
                        className="p-4 cursor-pointer transition-colors hover:bg-[var(--bg-hover)] group space-y-2"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="flex items-start gap-2.5 min-w-0">
                            <span
                              className="mt-0.5 w-6 h-6 rounded-[6px] font-mono-tech text-[11.5px] font-semibold flex items-center justify-center shrink-0"
                              style={{
                                background:
                                  completedInSubtree === totalInSubtree && totalInSubtree > 0
                                    ? 'var(--tag-green-bg)'
                                    : 'var(--bg-active)',
                                color:
                                  completedInSubtree === totalInSubtree && totalInSubtree > 0
                                    ? 'var(--accent-emerald)'
                                    : 'var(--text-secondary)',
                              }}
                            >
                              {completedInSubtree === totalInSubtree && totalInSubtree > 0 ? (
                                <Check size={13} strokeWidth={2.5} />
                              ) : (
                                idx + 1
                              )}
                            </span>

                            <div className="min-w-0 space-y-1">
                              <div
                                className="text-[15px] font-semibold leading-snug group-hover:underline"
                                style={{ color: 'var(--text-primary)' }}
                              >
                                {root.title}
                              </div>

                              {root.summary && (
                                <p
                                  className="text-[13px] leading-relaxed line-clamp-2"
                                  style={{ color: 'var(--text-secondary)' }}
                                >
                                  {root.summary}
                                </p>
                              )}
                            </div>
                          </div>

                          <ArrowRight
                            size={14}
                            className="mt-1 shrink-0 opacity-0 group-hover:opacity-75 transition-opacity"
                            style={{ color: 'var(--text-muted)' }}
                          />
                        </div>

                        {/* Minimal Metadata & Progress Row */}
                        <div className="pl-8.5 flex items-center justify-between gap-3 flex-wrap pt-0.5 text-[12px]">
                          <div className="flex items-center gap-2.5 flex-wrap" style={{ color: 'var(--text-muted)' }}>
                            {descendantCount > 0 && (
                              <button
                                type="button"
                                onClick={(e) => toggleExpandChapter(root.id, e)}
                                className="inline-flex items-center gap-0.5 hover:underline cursor-pointer"
                                style={{ color: 'var(--text-secondary)' }}
                                title={isExpanded ? '收合章節子單元清單' : '展開預覽章節下的子單元'}
                              >
                                {isExpanded ? (
                                  <ChevronDown size={12.5} />
                                ) : (
                                  <ChevronRight size={12.5} />
                                )}
                                <span>{descendantCount} 個子單元</span>
                              </button>
                            )}

                            {widgetCountInSubtree > 0 && (
                              <span>· {widgetCountInSubtree} 個實驗台</span>
                            )}
                          </div>

                          <div className="flex items-center gap-2.5 ml-auto">
                            <span
                              className="font-mono-tech text-[11.5px]"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              {startedInSubtree}/{totalInSubtree}
                            </span>
                            <div
                              className="w-20 h-1.5 rounded-full overflow-hidden flex"
                              style={{ background: 'var(--bg-active)' }}
                            >
                              {chapterCompletedPct > 0 && (
                                <div
                                  className="h-full"
                                  style={{
                                    width: `${chapterCompletedPct}%`,
                                    background: 'var(--accent-emerald)',
                                  }}
                                />
                              )}
                              {chapterStartedPct > chapterCompletedPct && (
                                <div
                                  className="h-full"
                                  style={{
                                    width: `${chapterStartedPct - chapterCompletedPct}%`,
                                    background: 'var(--accent-primary)',
                                  }}
                                />
                              )}
                            </div>
                          </div>
                        </div>
                      </div>

                      {/* Expandable Subunit Quick-Jump Directory */}
                      {descendantCount > 0 && isExpanded && (
                        <div
                          className="px-4 py-2.5 border-t"
                          style={{
                            borderColor: 'var(--border-subtle)',
                            background: 'var(--bg-canvas)',
                          }}
                        >
                          {renderNestedSubunitList(directChildren, 0)}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          {/* 3. Optional Subtle Link to Capstone Questions if Topic has them */}
          {topic.capstone_questions.length > 0 && onOpenCapstoneOverview && (
            <div
              className="rounded-[10px] px-4 py-3 border flex items-center justify-between gap-3"
              style={{
                background: 'var(--bg-sidebar)',
                borderColor: 'var(--border-subtle)',
              }}
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <Award size={15} className="shrink-0" style={{ color: 'var(--accent-emerald)' }} />
                <div className="text-[13px] truncate" style={{ color: 'var(--text-secondary)' }}>
                  本主題附有 <strong style={{ color: 'var(--text-primary)' }}>{topic.capstone_questions.length} 題</strong> 跨章節通關總檢核題（可於完成各章節後挑戰）
                </div>
              </div>
              <button
                type="button"
                onClick={onOpenCapstoneOverview}
                className="notion-ghost-btn px-2.5 py-1 text-[12px] shrink-0"
              >
                查看題目 <ArrowRight size={12} />
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
