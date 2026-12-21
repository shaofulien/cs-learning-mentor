import React, { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import {
  ChevronLeft,
  ChevronRight,
  Edit3,
  ExternalLink,
  FileText,
  Plus,
  Save,
  Trash2,
  X,
} from 'lucide-react';
import { api } from '../api';
import type { Concept, FeynmanNote } from '../types';
import { RichMarkdown } from './RichMarkdown';

interface Props {
  concept: Concept;
  initialNoteId: string | null;
  initialMode: 'view' | 'edit' | 'create';
  theme: 'dark' | 'light';
  obsidianFeynmanUrl?: string | null;
  onClose: () => void;
  onRefreshTopic: () => Promise<void>;
}

function getLegacyFallbackNotes(concept: Concept): FeynmanNote[] {
  if (concept.feynman_notes && concept.feynman_notes.length > 0) {
    return concept.feynman_notes;
  }
  const raw = (concept.feynman_note || '').trim();
  if (!raw) return [];
  const firstLine = raw.split('\n').find((l) => l.trim())?.trim() || '費曼筆記 1';
  return [
    {
      id: '__legacy__',
      title: firstLine.slice(0, 48),
      content: raw,
      created_at: concept.updated_at || '',
      updated_at: concept.updated_at || '',
    },
  ];
}

export const FeynmanNoteModal: React.FC<Props> = ({
  concept,
  initialNoteId,
  initialMode,
  theme,
  obsidianFeynmanUrl,
  onClose,
  onRefreshTopic,
}) => {
  const notes = useMemo(() => getLegacyFallbackNotes(concept), [concept]);
  const [activeNoteId, setActiveNoteId] = useState<string | null>(initialNoteId);
  const [mode, setMode] = useState<'view' | 'edit' | 'create'>(initialMode);
  const [enteredFromView, setEnteredFromView] = useState(false);

  const activeIndex = useMemo(
    () => (activeNoteId ? notes.findIndex((n) => n.id === activeNoteId) : -1),
    [notes, activeNoteId]
  );
  const activeNote = activeIndex >= 0 ? notes[activeIndex] : null;

  const [titleDraft, setTitleDraft] = useState('');
  const [contentDraft, setContentDraft] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [error, setError] = useState('');

  const titleInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (mode === 'create') {
      setTitleDraft('');
      setContentDraft('');
      setError('');
      setTimeout(() => titleInputRef.current?.focus(), 20);
    } else if (mode === 'edit' && activeNote) {
      setTitleDraft(activeNote.title);
      setContentDraft(activeNote.content);
      setError('');
      setTimeout(() => titleInputRef.current?.focus(), 20);
    }
  }, [mode, activeNote?.id]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        if (mode === 'edit' && enteredFromView && !saving) {
          setMode('view');
          setError('');
        } else if (!saving && !deleting) {
          onClose();
        }
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [mode, enteredFromView, saving, deleting, onClose]);

  const handleSave = async () => {
    if (!titleDraft.trim() && !contentDraft.trim()) {
      setError('請輸入筆記標題或內容');
      return;
    }
    setSaving(true);
    setError('');
    try {
      if (mode === 'create' || activeNote?.id === '__legacy__') {
        if (activeNote?.id === '__legacy__') {
          await api.updateConcept(concept.id, {
            feynman_notes: [
              {
                id: '',
                title: titleDraft.trim(),
                content: contentDraft,
                created_at: activeNote.created_at,
                updated_at: '',
              },
            ],
          });
          await onRefreshTopic();
          onClose();
          return;
        }
        await api.createFeynmanNote(concept.id, {
          title: titleDraft.trim(),
          content: contentDraft,
        });
        await onRefreshTopic();
        onClose();
      } else if (mode === 'edit' && activeNote) {
        const res = await api.updateFeynmanNote(concept.id, activeNote.id, {
          title: titleDraft.trim(),
          content: contentDraft,
        });
        await onRefreshTopic();
        setActiveNoteId(res.note.id);
        if (enteredFromView) {
          setMode('view');
        } else {
          onClose();
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : '儲存筆記失敗');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!activeNote) return;
    if (!confirm(`確定刪除費曼筆記「${activeNote.title}」？`)) return;
    setDeleting(true);
    setError('');
    try {
      if (activeNote.id === '__legacy__') {
        await api.updateConcept(concept.id, { feynman_notes: [] });
      } else {
        await api.deleteFeynmanNote(concept.id, activeNote.id);
      }
      await onRefreshTopic();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : '刪除筆記失敗');
    } finally {
      setDeleting(false);
    }
  };

  const modalNode = (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !saving && !deleting) {
          onClose();
        }
      }}
    >
      <div
        className="notion-modal w-full max-w-2xl flex flex-col max-h-[85vh] overflow-hidden"
        role="dialog"
        aria-modal="true"
      >
        {/* Modal Header */}
        <div
          className="px-5 py-3.5 border-b flex items-center justify-between gap-3 shrink-0"
          style={{ borderColor: 'var(--border-subtle)' }}
        >
          <div className="flex items-center gap-2 min-w-0">
            <FileText size={15} className="shrink-0" style={{ color: 'var(--accent-primary)' }} />
            <div className="text-[12px] truncate" style={{ color: 'var(--text-muted)' }}>
              <span className="font-medium" style={{ color: 'var(--text-secondary)' }}>
                {concept.title}
              </span>
              <span className="mx-1.5">/</span>
              <span>
                {mode === 'create'
                  ? '新增費曼白話筆記'
                  : mode === 'edit'
                  ? `編輯筆記 #${activeIndex + 1}`
                  : `費曼筆記 ${activeIndex + 1} / ${notes.length}`}
              </span>
            </div>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {obsidianFeynmanUrl && (
              <a
                href={obsidianFeynmanUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="notion-ghost-btn px-2 py-1 text-[12px] font-medium"
                style={{ color: 'var(--accent-violet)' }}
                title="直接於 Shaodian Obsidian 編輯費曼白話筆記（儲存後雙向同步）"
              >
                <ExternalLink size={12.5} /> Shaodian
              </a>
            )}
            {mode === 'view' && activeNote && (
              <>
                <button
                  type="button"
                  onClick={() => {
                    setEnteredFromView(true);
                    setMode('edit');
                  }}
                  className="notion-ghost-btn px-2.5 py-1 text-[12px] font-medium"
                  title="編輯此筆記"
                >
                  <Edit3 size={13} /> 編輯
                </button>
                <button
                  type="button"
                  onClick={handleDelete}
                  disabled={deleting}
                  className="notion-ghost-btn p-1.5"
                  style={{ color: 'var(--accent-coral)' }}
                  title="刪除此筆記"
                >
                  <Trash2 size={14} />
                </button>
              </>
            )}
            <button
              type="button"
              onClick={onClose}
              className="notion-ghost-btn p-1.5"
              aria-label="關閉視窗"
              title="關閉 (Esc)"
            >
              <X size={16} />
            </button>
          </div>
        </div>

        {/* Modal Body */}
        {mode === 'view' && activeNote ? (
          <>
            <div className="px-6 py-5 overflow-y-auto flex-1 space-y-4">
              <div className="space-y-1">
                <div className="flex items-baseline gap-2">
                  <span
                    className="font-mono-tech text-[13px] shrink-0"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    {activeIndex + 1}.
                  </span>
                  <h2
                    className="text-[19px] font-semibold leading-snug break-words"
                    style={{ color: 'var(--text-primary)' }}
                  >
                    {activeNote.title}
                  </h2>
                </div>
                {activeNote.updated_at && (
                  <div
                    className="text-[11px] font-mono-tech pl-5"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    更新於 {activeNote.updated_at.slice(0, 16).replace('T', ' ')}
                  </div>
                )}
              </div>

              <div
                className="pt-3 border-t text-[14px] leading-relaxed"
                style={{ borderColor: 'var(--border-subtle)', color: 'var(--text-primary)' }}
              >
                {activeNote.content.trim() ? (
                  <RichMarkdown content={activeNote.content} theme={theme} />
                ) : (
                  <button
                    type="button"
                    onClick={() => {
                      setEnteredFromView(true);
                      setMode('edit');
                    }}
                    className="text-[13px] italic hover:underline cursor-pointer"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    尚無詳細內文，點此編輯補充內容...
                  </button>
                )}
              </div>

              {error && (
                <div
                  className="text-[12.5px] px-3 py-2 rounded-[6px]"
                  style={{ background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }}
                >
                  {error}
                </div>
              )}
            </div>

            {/* Footer Navigation between Multiple Notes */}
            <div
              className="px-5 py-3 border-t flex items-center justify-between gap-2 shrink-0"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-sidebar)',
              }}
            >
              <div className="flex items-center gap-1">
                {notes.length > 1 && (
                  <>
                    <button
                      type="button"
                      disabled={activeIndex <= 0}
                      onClick={() => {
                        if (activeIndex > 0) setActiveNoteId(notes[activeIndex - 1].id);
                      }}
                      className="notion-ghost-btn px-2 py-1 text-[12px] disabled:opacity-35"
                    >
                      <ChevronLeft size={13} /> 上一則
                    </button>
                    <button
                      type="button"
                      disabled={activeIndex >= notes.length - 1}
                      onClick={() => {
                        if (activeIndex < notes.length - 1) {
                          setActiveNoteId(notes[activeIndex + 1].id);
                        }
                      }}
                      className="notion-ghost-btn px-2 py-1 text-[12px] disabled:opacity-35"
                    >
                      下一則 <ChevronRight size={13} />
                    </button>
                  </>
                )}
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    setEnteredFromView(false);
                    setMode('create');
                  }}
                  className="notion-outline-btn px-2.5 py-1 text-[12px] font-medium"
                >
                  <Plus size={12} /> 新增另一則
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="notion-ghost-btn px-3 py-1 text-[12.5px]"
                >
                  關閉
                </button>
              </div>
            </div>
          </>
        ) : (
          /* Create / Edit Form */
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSave();
            }}
            className="flex flex-col flex-1 min-h-0"
          >
            <div className="px-6 py-4 space-y-3.5 overflow-y-auto flex-1">
              <div className="space-y-1">
                <label
                  htmlFor="feynman-note-title"
                  className="block text-[12px] font-medium"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  筆記主題標題
                </label>
                <input
                  ref={titleInputRef}
                  id="feynman-note-title"
                  type="text"
                  value={titleDraft}
                  onChange={(e) => setTitleDraft(e.target.value)}
                  placeholder="例如：為什麼需要 ATVALID / ATREADY 雙向交握？"
                  className="notion-input w-full px-3 py-2 text-[14px] font-medium"
                />
              </div>

              <div className="space-y-1">
                <label
                  htmlFor="feynman-note-content"
                  className="block text-[12px] font-medium"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  白話筆記內容（支援 Markdown、程式碼與 Mermaid 圖表）
                </label>
                <textarea
                  id="feynman-note-content"
                  rows={11}
                  value={contentDraft}
                  onChange={(e) => setContentDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') {
                      e.preventDefault();
                      handleSave();
                    }
                  }}
                  placeholder="用自己的白話寫下核心因果、推導步驟或直覺類比..."
                  className="notion-input w-full p-3 text-[13.5px] leading-relaxed resize-y"
                />
              </div>

              {error && (
                <div
                  className="text-[12.5px] px-3 py-2 rounded-[6px]"
                  style={{ background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }}
                >
                  {error}
                </div>
              )}
            </div>

            <div
              className="px-5 py-3 border-t flex items-center justify-between gap-2 shrink-0"
              style={{
                borderColor: 'var(--border-subtle)',
                background: 'var(--bg-sidebar)',
              }}
            >
              <span className="text-[11px]" style={{ color: 'var(--text-muted)' }}>
                快捷鍵：Ctrl / ⌘ + Enter 直接儲存
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => {
                    if (mode === 'edit' && enteredFromView && activeNote) {
                      setMode('view');
                      setError('');
                    } else {
                      onClose();
                    }
                  }}
                  className="notion-ghost-btn px-3 py-1.5 text-[12.5px]"
                >
                  取消
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="notion-primary-btn px-3.5 py-1.5 text-[12.5px]"
                >
                  <Save size={13} /> {saving ? '儲存中...' : '儲存筆記'}
                </button>
              </div>
            </div>
          </form>
        )}
      </div>
    </div>
  );

  return createPortal(modalNode, document.body);
};
