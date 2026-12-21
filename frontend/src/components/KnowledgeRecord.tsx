import React, { useState } from 'react';
import {
  AlertCircle,
  Award,
  Check,
  Download,
  Edit3,
  FileText,
  FolderInput,
  HelpCircle,
  Layers,
  Plus,
  Sparkles,
  Trash2,
} from 'lucide-react';
import { api } from '../api';
import type {
  CognitiveStage,
  Concept,
  DimensionKey,
  TopicDetail,
} from '../types';
import { FeynmanNoteModal } from './FeynmanNoteModal';
import { MoveUnitModal } from './MoveUnitModal';
import { integerPercentWeights, RadarChart } from './RadarChart';
import { SandboxedWidget } from './SandboxedWidget';

interface Props {
  topic: TopicDetail;
  theme: 'dark' | 'light';
  onSelectConceptForChat: (conceptId: string) => void;
  onStartCapstoneQuestion: (index: number) => void;
  onRefreshTopic: () => Promise<void>;
  onDeleteTopic: () => Promise<void>;
  onNotify?: (msg: string) => void;
}

const DIM_LIST: DimensionKey[] = [
  'conceptual',
  'mechanism',
  'analytical',
  'practical',
  'problem_solving',
  'retention',
];

const STAGES: CognitiveStage[] = [
  'unread',
  'read',
  'understood',
  'explained',
  'applied',
  'mastered',
];

export const KnowledgeRecord: React.FC<Props> = ({
  topic,
  theme,
  onSelectConceptForChat,
  onStartCapstoneQuestion,
  onRefreshTopic,
  onDeleteTopic,
  onNotify,
}) => {
  const [subTab, setSubTab] = useState<'overview' | 'tree' | 'ledger' | 'capstone' | 'widgets'>('overview');

  const [newMis, setNewMis] = useState('');
  const [newQ, setNewQ] = useState('');
  const [editingConcept, setEditingConcept] = useState<Concept | null>(null);
  const [movingConcept, setMovingConcept] = useState<Concept | null>(null);
  const [editTitle, setEditTitle] = useState('');
  const [editSummary, setEditSummary] = useState('');
  const [noteModal, setNoteModal] = useState<{
    conceptId: string;
    noteId: string | null;
    mode: 'view' | 'edit' | 'create';
  } | null>(null);
  const [addingConcept, setAddingConcept] = useState(false);
  const [addParentId, setAddParentId] = useState<string>('');
  const [addTitle, setAddTitle] = useState('');
  const [addSummary, setAddSummary] = useState('');
  const [regenLoading, setRegenLoading] = useState(false);
  const [actionError, setActionError] = useState('');

  const byConceptId = React.useMemo(
    () => new Map(topic.concepts.map((c) => [c.id, c])),
    [topic.concepts]
  );

  const openEdit = (c: Concept) => {
    setEditingConcept(c);
    setEditTitle(c.title);
    setEditSummary(c.summary);
  };

  const saveEdit = async () => {
    if (!editingConcept) return;
    setActionError('');
    try {
      await api.updateConcept(editingConcept.id, {
        title: editTitle,
        summary: editSummary,
        source_status: 'user_outline',
      });
      setEditingConcept(null);
      await onRefreshTopic();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '更新單元失敗');
    }
  };

  const handleAddConcept = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!addTitle.trim()) return;
    setActionError('');
    try {
      await api.createConcept(topic.id, {
        parent_concept_id: addParentId || null,
        title: addTitle.trim(),
        summary: addSummary.trim(),
      });
      setAddTitle('');
      setAddSummary('');
      setAddingConcept(false);
      await onRefreshTopic();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '新增單元失敗');
    }
  };

  const handleOverrideDim = async (dim: DimensionKey, score: number) => {
    setActionError('');
    try {
      await api.overrideDimension(topic.id, {
        dimension: dim,
        score,
        note: '學習者於知識總覽手動覆寫',
      });
      await onRefreshTopic();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '覆寫分數失敗');
    }
  };

  const handleRegenRoadmap = async () => {
    setRegenLoading(true);
    setActionError('');
    try {
      await api.generateRoadmap(topic.id);
      await onRefreshTopic();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : '重新生成路線失敗');
    } finally {
      setRegenLoading(false);
    }
  };

  const weightedMastery = Math.round(
    DIM_LIST.reduce((acc, k) => {
      const sc = topic.dimension_scores[k]?.score ?? 0;
      const w = topic.dimension_weights[k] ?? 1 / 6;
      return acc + (sc / 4) * w * 100;
    }, 0)
  );

  const tabs = [
    { id: 'overview', label: '六維度與前置' },
    { id: 'tree', label: `學習單元 (${topic.concepts.length})` },
    {
      id: 'ledger',
      label: `誤區與問題 (${topic.misconceptions.filter((m) => m.status === 'active').length})`,
    },
    { id: 'capstone', label: `通關口試 (${topic.capstone_questions.length})` },
    { id: 'widgets', label: `互動圖解 (${topic.widgets.length})` },
  ] as const;

  return (
    <div className="h-full overflow-y-auto px-4 sm:px-8 py-7" style={{ background: 'var(--bg-canvas)' }}>
      <div className="max-w-4xl mx-auto space-y-6">
        {/* Notion Page Header & Properties */}
        <div className="space-y-3">
          <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
            <div className="space-y-1.5">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span
                  className="notion-pill"
                  style={{ background: 'var(--tag-blue-bg)', color: 'var(--accent-cyan)' }}
                >
                  {topic.domain}
                </span>
                {topic.characteristics.map((c) => (
                  <span
                    key={c}
                    className="notion-pill"
                    style={{ background: 'var(--tag-gray-bg)', color: 'var(--text-secondary)' }}
                  >
                    {c}
                  </span>
                ))}
              </div>
              <h1
                className="text-[24px] sm:text-[28px] font-semibold tracking-tight"
                style={{ color: 'var(--text-primary)' }}
              >
                {topic.title}
              </h1>
            </div>

            <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
              <a
                href={`/api/topics/${encodeURIComponent(topic.id)}/export`}
                download
                className="notion-outline-btn px-2.5 py-1.5 text-[12.5px] font-medium no-underline"
              >
                <Download size={13.5} /> 匯出 Markdown
              </a>
              {topic.source_status === 'ai_draft_unverified' && (
                <button
                  onClick={handleRegenRoadmap}
                  disabled={regenLoading}
                  className="notion-outline-btn px-2.5 py-1.5 text-[12.5px] font-medium"
                >
                  <Sparkles size={13.5} /> {regenLoading ? '生成中...' : '重展路線'}
                </button>
              )}
              <button
                onClick={onDeleteTopic}
                className="notion-ghost-btn p-1.5"
                style={{ color: 'var(--accent-coral)' }}
                title="刪除此主題"
              >
                <Trash2 size={14.5} />
              </button>
            </div>
          </div>

          {topic.description && (
            <p className="text-[14px] leading-relaxed max-w-3xl" style={{ color: 'var(--text-secondary)' }}>
              {topic.description}
            </p>
          )}

          {actionError && (
            <div
              className="rounded-[8px] px-3.5 py-2.5 text-[12.5px]"
              style={{ background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }}
            >
              {actionError}
            </div>
          )}
        </div>

        {/* Notion Database View Tabs */}
        <div
          className="flex items-center gap-1 overflow-x-auto border-b"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          {tabs.map((tab) => {
            const active = subTab === tab.id;
            return (
              <button
                key={tab.id}
                onClick={() => setSubTab(tab.id)}
                className="px-3 py-2 text-[13px] font-medium whitespace-nowrap cursor-pointer transition-colors relative"
                style={{
                  color: active ? 'var(--text-primary)' : 'var(--text-muted)',
                }}
              >
                {tab.label}
                {active && (
                  <span
                    className="absolute left-2 right-2 bottom-0 h-[2px] rounded-full"
                    style={{ background: 'var(--text-primary)' }}
                  />
                )}
              </button>
            );
          })}
        </div>

        {/* TAB 1: Overview & 6-Dimension Radar + Prerequisites */}
        {subTab === 'overview' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="notion-callout p-5 space-y-4">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-[14px] font-semibold">六維度能力矩陣</h3>
                  <p className="text-[12px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                    Retention 由 SRS 紀錄確定性計算，其餘維度支援手動覆寫
                  </p>
                </div>
                <div className="text-right shrink-0">
                  <div
                    className="text-[22px] font-semibold font-mono-tech leading-none"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {weightedMastery}%
                  </div>
                  <div className="text-[11px] mt-1" style={{ color: 'var(--text-muted)' }}>
                    加權掌握度
                  </div>
                </div>
              </div>

              <RadarChart
                scores={topic.dimension_scores}
                weights={topic.dimension_weights}
                size={260}
              />

              <div className="space-y-1.5 pt-1">
                {(() => {
                  const pctMap = integerPercentWeights(topic.dimension_weights);
                  return DIM_LIST.map((k) => {
                    const d = topic.dimension_scores[k];
                    const wt = pctMap[k];
                    return (
                      <div
                        key={k}
                        className="flex items-center justify-between gap-2 px-2.5 py-2 rounded-[6px] text-[12.5px]"
                        style={{ background: 'var(--bg-canvas)' }}
                      >
                        <div className="min-w-0">
                          <div className="font-medium">
                            {d.label_zh}{' '}
                            <span
                              className="font-mono-tech text-[11px]"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              ({wt}%)
                            </span>
                          </div>
                          <div className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                            {d.source === 'srs_deterministic' ? 'SRS 自動計算' : d.source}
                          </div>
                        </div>
                        <div className="flex items-center gap-1 shrink-0">
                          {[0, 1, 2, 3, 4].map((v) => {
                            const selected = d.score === v;
                            return (
                              <button
                                key={v}
                                disabled={k === 'retention'}
                                onClick={() => handleOverrideDim(k, v)}
                                title={
                                  k === 'retention'
                                    ? 'Retention 由間隔複習紀錄確定性計算'
                                    : `設為 ${v} 分`
                                }
                                className="w-6 h-6 rounded-[4px] text-[11.5px] font-mono-tech font-medium cursor-pointer transition-colors disabled:cursor-not-allowed"
                                style={{
                                  background: selected
                                    ? k === 'retention'
                                      ? 'var(--tag-green-bg)'
                                      : 'var(--accent-primary)'
                                    : 'var(--bg-elevated)',
                                  color: selected
                                    ? k === 'retention'
                                      ? 'var(--accent-emerald)'
                                      : '#ffffff'
                                    : 'var(--text-muted)',
                                }}
                              >
                                {v}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  });
                })()}
              </div>
            </div>

            {/* Prerequisites Dependency Map */}
            <div className="notion-callout p-5 space-y-3">
              <div>
                <h3 className="text-[14px] font-semibold flex items-center gap-2">
                  <Layers size={15} style={{ color: 'var(--text-secondary)' }} />
                  前置知識依賴清單
                </h3>
                <p className="text-[12px] mt-0.5" style={{ color: 'var(--text-muted)' }}>
                  點擊標籤切換狀態，或在對話頁執行「主題前置診斷」
                </p>
              </div>

              {topic.prerequisites.length === 0 ? (
                <div className="text-[13px] py-4" style={{ color: 'var(--text-muted)' }}>
                  此主題尚未設定前置條件。
                </div>
              ) : (
                <div className="space-y-2">
                  {topic.prerequisites.map((p) => (
                    <div
                      key={p.id}
                      className="p-3 rounded-[6px] space-y-2"
                      style={{ background: 'var(--bg-canvas)' }}
                    >
                      <div>
                        <div className="text-[13px] font-medium">{p.title}</div>
                        <div
                          className="text-[12px] mt-0.5 leading-relaxed"
                          style={{ color: 'var(--text-secondary)' }}
                        >
                          {p.description}
                        </div>
                      </div>
                      <div className="flex gap-1 flex-wrap">
                        {(['unknown', 'known', 'gap', 'remediated'] as const).map((st) => {
                          const labels = {
                            unknown: '未診斷',
                            known: '已具備',
                            gap: '有缺口',
                            remediated: '已補齊',
                          };
                          const active = p.status === st;
                          const pillStyle = active
                            ? st === 'gap'
                              ? { background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }
                              : st === 'known'
                              ? { background: 'var(--tag-green-bg)', color: 'var(--accent-emerald)' }
                              : st === 'remediated'
                              ? { background: 'var(--tag-blue-bg)', color: 'var(--accent-cyan)' }
                              : { background: 'var(--bg-active)', color: 'var(--text-primary)' }
                            : { background: 'transparent', color: 'var(--text-muted)' };
                          return (
                            <button
                              key={st}
                              onClick={async () => {
                                await api.updatePrerequisite(p.id, st);
                                await onRefreshTopic();
                              }}
                              className="notion-pill cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                              style={pillStyle}
                            >
                              {labels[st]}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}

        {/* TAB 2: Pure Learning Unit Tree */}
        {subTab === 'tree' && (
          <div className="space-y-4">
            <div className="flex items-center justify-between gap-2 flex-wrap">
              <div className="text-[13px]" style={{ color: 'var(--text-secondary)' }}>
                所有節點皆為同構「學習單元」，可隨時調整認知階段、編修內容、新增母／子單元或撰寫費曼筆記。
              </div>
              <button
                onClick={() => setAddingConcept((v) => !v)}
                className="notion-primary-btn px-3 py-1.5 text-[12.5px]"
              >
                <Plus size={13.5} /> 新增學習單元
              </button>
            </div>

            {addingConcept && (
              <form
                onSubmit={handleAddConcept}
                className="notion-callout p-4 space-y-3"
              >
                <div>
                  <label
                    className="block text-[11.5px] font-medium mb-1"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    掛載位置（留空為頂層 L0 學習單元，或選擇任意上層母單元）
                  </label>
                  <select
                    value={addParentId}
                    onChange={(e) => setAddParentId(e.target.value)}
                    className="notion-input w-full px-3 py-2 text-[13px]"
                  >
                    <option value="">（頂層學習單元 L0）</option>
                    {topic.concepts.map((u) => (
                      <option key={u.id} value={u.id}>
                        {'　'.repeat(Math.min(u.depth, 5))}
                        {u.depth > 0 ? '└ ' : ''}
                        [L{u.depth}] {u.title}
                      </option>
                    ))}
                  </select>
                </div>
                <input
                  type="text"
                  required
                  value={addTitle}
                  onChange={(e) => setAddTitle(e.target.value)}
                  placeholder="學習單元名稱 *（例如：Ch5 · 紅黑樹旋轉平衡，或具體子單元名稱）"
                  className="notion-input w-full px-3 py-2 text-[13px]"
                />
                <textarea
                  rows={2}
                  value={addSummary}
                  onChange={(e) => setAddSummary(e.target.value)}
                  placeholder="單元摘要與學習範圍"
                  className="notion-input w-full px-3 py-2 text-[13px]"
                />
                <div className="flex justify-end gap-2">
                  <button
                    type="button"
                    onClick={() => setAddingConcept(false)}
                    className="notion-ghost-btn px-3 py-1.5 text-[12.5px]"
                  >
                    取消
                  </button>
                  <button type="submit" className="notion-primary-btn px-3 py-1.5 text-[12.5px]">
                    建立學習單元
                  </button>
                </div>
              </form>
            )}

            <div className="divide-y border rounded-[8px]" style={{ borderColor: 'var(--border-subtle)' }}>
              {topic.concepts.map((c) => {
                const parentNode = c.parent_concept_id ? byConceptId.get(c.parent_concept_id) : null;
                return (
                  <div
                    key={c.id}
                    className="p-4 space-y-2 transition-colors hover:bg-[var(--bg-hover)]"
                    style={{
                      borderColor: 'var(--border-subtle)',
                      paddingLeft: `${16 + Math.min(c.depth, 5) * 18}px`,
                    }}
                  >
                    <div className="flex items-start justify-between gap-3 flex-wrap">
                      <div>
                        <div className="text-[11.5px] flex items-center gap-1.5 flex-wrap" style={{ color: 'var(--text-muted)' }}>
                          <span className="font-mono-tech">學習單元 · L{c.depth}</span>
                          {parentNode && (
                            <span className="truncate max-w-[260px]">· 上層：{parentNode.title}</span>
                          )}
                        </div>
                        <div className="text-[14.5px] font-semibold mt-0.5">{c.title}</div>
                      </div>

                      <div className="flex items-center gap-1.5 flex-wrap">
                        <select
                          value={c.stage}
                          onChange={async (e) => {
                            await api.updateConcept(c.id, { stage: e.target.value });
                            await onRefreshTopic();
                          }}
                          className="notion-input px-2 py-1 text-[12px] font-mono-tech cursor-pointer"
                        >
                          {STAGES.map((st) => (
                            <option key={st} value={st}>
                              {st}
                            </option>
                          ))}
                        </select>
                        <button
                          onClick={() =>
                            setNoteModal({
                              conceptId: c.id,
                              noteId: null,
                              mode: 'create',
                            })
                          }
                          className="notion-ghost-btn p-1.5"
                          title="新增費曼白話筆記"
                        >
                          <FileText size={13.5} />
                        </button>
                        <button
                          onClick={() => setMovingConcept(c)}
                          className="notion-ghost-btn p-1.5"
                          title="移動此單元至其他子單元底下／調整層級"
                        >
                          <FolderInput size={13.5} />
                        </button>
                        <button
                          onClick={() => openEdit(c)}
                          className="notion-ghost-btn p-1.5"
                          title="編輯單元標題與摘要"
                        >
                          <Edit3 size={13.5} />
                        </button>
                        <button
                          onClick={async () => {
                            if (!confirm(`確定刪除學習單元「${c.title}」（若有下層子單元將一併移除）？`)) return;
                            await api.deleteConcept(c.id);
                            await onRefreshTopic();
                          }}
                          className="notion-ghost-btn p-1.5"
                          style={{ color: 'var(--accent-coral)' }}
                          title="刪除此學習單元"
                        >
                          <Trash2 size={13.5} />
                        </button>
                        <button
                          onClick={() => onSelectConceptForChat(c.id)}
                          className="notion-outline-btn px-2.5 py-1 text-[12px] font-medium"
                        >
                          開啟單元 →
                        </button>
                      </div>
                    </div>

                    {c.summary && (
                      <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                        {c.summary}
                      </p>
                    )}

                    {c.core_mechanisms.length > 0 && (
                      <ul className="text-[12.5px] space-y-1 pl-4 list-disc" style={{ color: 'var(--text-muted)' }}>
                        {c.core_mechanisms.map((m, i) => (
                          <li key={i}>{m}</li>
                        ))}
                      </ul>
                    )}

                    {(c.feynman_notes && c.feynman_notes.length > 0) ? (
                      <div
                        className="text-[12.5px] pl-3 py-1.5 border-l-2 space-y-1"
                        style={{
                          borderColor: 'var(--accent-emerald)',
                          color: 'var(--text-secondary)',
                        }}
                      >
                        <div
                          className="text-[11.5px] font-medium flex items-center gap-1.5"
                          style={{ color: 'var(--text-primary)' }}
                        >
                          <FileText size={12} style={{ color: 'var(--accent-emerald)' }} />
                          <span>費曼白話筆記 ({c.feynman_notes.length})</span>
                        </div>
                        <ol className="space-y-0.5">
                          {c.feynman_notes.map((n, idx) => (
                            <li key={n.id}>
                              <button
                                type="button"
                                onClick={() =>
                                  setNoteModal({
                                    conceptId: c.id,
                                    noteId: n.id,
                                    mode: 'view',
                                  })
                                }
                                className="inline-flex items-baseline gap-1.5 text-left hover:underline cursor-pointer"
                                style={{ color: 'var(--text-primary)' }}
                              >
                                <span
                                  className="font-mono-tech text-[11.5px]"
                                  style={{ color: 'var(--text-muted)' }}
                                >
                                  {idx + 1}.
                                </span>
                                <span>{n.title}</span>
                              </button>
                            </li>
                          ))}
                        </ol>
                      </div>
                    ) : c.feynman_note ? (
                      <div
                        className="text-[12.5px] pl-3 py-1 border-l-2"
                        style={{
                          borderColor: 'var(--accent-emerald)',
                          color: 'var(--text-secondary)',
                        }}
                      >
                        <span className="font-medium" style={{ color: 'var(--text-primary)' }}>
                          費曼筆記：
                        </span>
                        {c.feynman_note}
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* TAB 3: Misconceptions & Unresolved Questions */}
        {subTab === 'ledger' && (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
            <div className="notion-callout p-5 space-y-3">
              <h3 className="text-[14px] font-semibold flex items-center gap-2">
                <AlertCircle size={15} style={{ color: 'var(--accent-coral)' }} />
                誤區帳本
              </h3>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!newMis.trim()) return;
                  await api.addMisconception(topic.id, newMis.trim());
                  setNewMis('');
                  await onRefreshTopic();
                }}
                className="flex gap-2"
              >
                <input
                  value={newMis}
                  onChange={(e) => setNewMis(e.target.value)}
                  placeholder="記下一個易混淆點..."
                  className="notion-input flex-1 px-3 py-1.5 text-[13px]"
                />
                <button type="submit" className="notion-primary-btn px-3 py-1.5 text-[12.5px]">
                  新增
                </button>
              </form>

              <div className="space-y-2">
                {topic.misconceptions.length === 0 ? (
                  <div className="text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
                    尚無誤區紀錄。
                  </div>
                ) : (
                  topic.misconceptions.map((m) => (
                    <div
                      key={m.id}
                      className="p-3 rounded-[6px] text-[13px] flex items-start justify-between gap-2"
                      style={{ background: 'var(--bg-canvas)' }}
                    >
                      <div>
                        <div className={m.status === 'resolved' ? 'line-through opacity-50' : ''}>
                          {m.description}
                        </div>
                        {m.evidence_quote && (
                          <div className="text-[11.5px] mt-1" style={{ color: 'var(--text-muted)' }}>
                            原話：「{m.evidence_quote}」
                          </div>
                        )}
                      </div>
                      <button
                        onClick={async () => {
                          await api.updateMisconception(
                            m.id,
                            m.status === 'active' ? 'resolved' : 'active'
                          );
                          await onRefreshTopic();
                        }}
                        className="notion-ghost-btn p-1.5 shrink-0"
                        style={{ color: 'var(--accent-emerald)' }}
                        title="切換已釐清狀態"
                      >
                        <Check size={14} />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>

            <div className="notion-callout p-5 space-y-3">
              <h3 className="text-[14px] font-semibold flex items-center gap-2">
                <HelpCircle size={15} style={{ color: 'var(--accent-amber)' }} />
                待釐清問題
              </h3>
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (!newQ.trim()) return;
                  await api.addQuestion(topic.id, newQ.trim());
                  setNewQ('');
                  await onRefreshTopic();
                }}
                className="flex gap-2"
              >
                <input
                  value={newQ}
                  onChange={(e) => setNewQ(e.target.value)}
                  placeholder="記下還沒想透的問題..."
                  className="notion-input flex-1 px-3 py-1.5 text-[13px]"
                />
                <button type="submit" className="notion-primary-btn px-3 py-1.5 text-[12.5px]">
                  新增
                </button>
              </form>

              <div className="space-y-2">
                {topic.unresolved_questions.length === 0 ? (
                  <div className="text-[12.5px]" style={{ color: 'var(--text-muted)' }}>
                    尚無待釐清問題。
                  </div>
                ) : (
                  topic.unresolved_questions.map((q) => (
                    <div
                      key={q.id}
                      className="p-3 rounded-[6px] text-[13px] flex items-start justify-between gap-2"
                      style={{ background: 'var(--bg-canvas)' }}
                    >
                      <div className={q.status === 'answered' ? 'line-through opacity-50' : ''}>
                        {q.question}
                      </div>
                      <button
                        onClick={async () => {
                          await api.updateQuestion(
                            q.id,
                            q.status === 'open' ? 'answered' : 'open'
                          );
                          await onRefreshTopic();
                        }}
                        className="notion-ghost-btn p-1.5 shrink-0"
                        style={{ color: 'var(--accent-emerald)' }}
                        title="標記已解答"
                      >
                        <Check size={14} />
                      </button>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>
        )}

        {/* TAB 4: Capstone Viva */}
        {subTab === 'capstone' && (
          <div className="space-y-3">
            <div className="notion-callout p-4">
              <h3 className="text-[14px] font-semibold flex items-center gap-2">
                <Award size={16} style={{ color: 'var(--accent-emerald)' }} />
                階段通關架構口試總檢核
              </h3>
              <p className="text-[13px] mt-1 leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                點擊任意題目，由架構審查官逐層追問並驗證你的完整系統因果鏈（支援打字或語音口述）。
              </p>
            </div>

            <div className="divide-y border rounded-[8px]" style={{ borderColor: 'var(--border-subtle)' }}>
              {topic.capstone_questions.map((cq, idx) => (
                <div
                  key={cq.id || idx}
                  className="p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3 transition-colors hover:bg-[var(--bg-hover)]"
                  style={{ borderColor: 'var(--border-subtle)' }}
                >
                  <div className="space-y-1">
                    <div className="text-[11.5px] font-mono-tech" style={{ color: 'var(--text-muted)' }}>
                      Q{idx + 1}
                      {cq.related_chapters?.length
                        ? ` · 第 ${cq.related_chapters.join('、')} 章`
                        : ''}
                    </div>
                    <div className="text-[14px] font-medium leading-relaxed">{cq.question}</div>
                  </div>
                  <button
                    onClick={() => onStartCapstoneQuestion(idx)}
                    className="notion-primary-btn px-3.5 py-1.5 text-[12.5px] shrink-0"
                  >
                    開始閉卷口試
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* TAB 6: Pinned Interactive Widgets */}
        {subTab === 'widgets' && (
          <div className="space-y-4">
            {topic.widgets.length === 0 ? (
              <div
                className="notion-callout p-6 text-center text-[13px]"
                style={{ color: 'var(--text-muted)' }}
              >
                尚無釘選互動圖解。在對話頁執行「生成互動圖解」並按下「釘選至單元」即可收藏於此。
              </div>
            ) : (
              topic.widgets.map((w) => (
                <SandboxedWidget
                  key={w.id}
                  title={w.title}
                  description={w.description}
                  htmlContent={w.html_content}
                  theme={theme}
                  source={w.source}
                  isPinned={w.pinned}
                  defaultHeight={430}
                  onDelete={async () => {
                    if (!confirm(`確定刪除「${w.title}」？`)) return;
                    await api.deleteWidget(w.id);
                    await onRefreshTopic();
                  }}
                />
              ))
            )}
          </div>
        )}
      </div>

      {/* Inline Concept Editor Modal */}
      {editingConcept && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div className="notion-modal w-full max-w-lg p-5 space-y-3.5">
            <h3 className="text-[15px] font-semibold">編輯單元標題與摘要</h3>
            <input
              value={editTitle}
              onChange={(e) => setEditTitle(e.target.value)}
              className="notion-input w-full px-3 py-2 text-[13.5px]"
            />
            <textarea
              rows={4}
              value={editSummary}
              onChange={(e) => setEditSummary(e.target.value)}
              placeholder="概念摘要"
              className="notion-input w-full px-3 py-2 text-[13px]"
            />
            <div className="flex justify-end gap-2 pt-1">
              <button
                onClick={() => setEditingConcept(null)}
                className="notion-ghost-btn px-3 py-1.5 text-[13px]"
              >
                取消
              </button>
              <button onClick={saveEdit} className="notion-primary-btn px-3.5 py-1.5 text-[13px]">
                儲存變更
              </button>
            </div>
          </div>
        </div>
      )}

      {noteModal && byConceptId.get(noteModal.conceptId) && (
        <FeynmanNoteModal
          concept={byConceptId.get(noteModal.conceptId)!}
          initialNoteId={noteModal.noteId}
          initialMode={noteModal.mode}
          theme={theme}
          onClose={() => setNoteModal(null)}
          onRefreshTopic={onRefreshTopic}
        />
      )}

      {movingConcept && (
        <MoveUnitModal
          unit={movingConcept}
          allUnits={topic.concepts}
          onClose={() => setMovingConcept(null)}
          onMoved={async (_moved, msg) => {
            await onRefreshTopic();
            onNotify?.(msg);
          }}
        />
      )}
    </div>
  );
};
