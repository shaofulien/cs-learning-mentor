import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Download,
  Menu,
  PanelLeftOpen,
  PanelRight,
  Plus,
  PlusSquare,
  Share,
  X,
} from 'lucide-react';
import { api } from './api';
import { applyResearchEvent } from './sourcesStore';
import { InspectorDrawer } from './components/InspectorDrawer';
import { KnowledgeRecord } from './components/KnowledgeRecord';
import { LoginView } from './components/LoginView';
import { MentorChat } from './components/MentorChat';
import { NewTopicModal } from './components/NewTopicModal';
import { SettingsModal } from './components/SettingsModal';
import { Sidebar } from './components/Sidebar';
import { usePwaInstall } from './hooks/usePwaInstall';
import type {
  Concept,
  MentorCommand,
  MetaInfo,
  TopicDetail,
  TopicSummary,
} from './types';

function readInitialViewFromQuery(): 'chat' | 'record' {
  if (typeof window === 'undefined') return 'chat';
  const v = new URLSearchParams(window.location.search).get('view');
  if (v === 'record') return 'record';
  return 'chat';
}

function readInitialSelectionFromQuery(): { topicId: string | null; unitId: string | null } {
  if (typeof window === 'undefined') return { topicId: null, unitId: null };
  const params = new URLSearchParams(window.location.search);
  return {
    topicId: params.get('topic'),
    unitId: params.get('unit') || params.get('concept'),
  };
}

export default function App() {
  const [theme, setTheme] = useState<'dark' | 'light'>(() => {
    const saved = localStorage.getItem('cs_mentor_theme');
    return saved === 'light' ? 'light' : 'dark';
  });
  const pwa = usePwaInstall();

  const [authChecked, setAuthChecked] = useState(false);
  const [username, setUsername] = useState<string | null>(null);
  const [meta, setMeta] = useState<MetaInfo | null>(null);

  const [topics, setTopics] = useState<TopicSummary[]>([]);
  const [activeTopic, setActiveTopic] = useState<TopicDetail | null>(null);
  const loadedTopicIdRef = useRef<string | null>(null);
  const initialQueryRef = useRef(readInitialSelectionFromQuery());
  const [selectedConceptId, setSelectedConceptId] = useState<string | null>(null);
  const lastFocusSyncRef = useRef<number>(0);

  const [activeView, setActiveView] = useState<'chat' | 'record'>(readInitialViewFromQuery);
  const [closedBook, setClosedBook] = useState(false);
  const [capstoneIndex, setCapstoneIndex] = useState<number | null>(null);
  const [pendingTrigger, setPendingTrigger] = useState<{
    command: MentorCommand;
    message: string;
    closedBook?: boolean;
    capstoneIndex?: number | null;
  } | null>(null);

  const [showNewTopic, setShowNewTopic] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [showInspector, setShowInspector] = useState(false);
  const [openBlueprintSignal, setOpenBlueprintSignal] = useState(0);
  const [openSubunitsSignal, setOpenSubunitsSignal] = useState(0);
  const [openSourcesSignal, setOpenSourcesSignal] = useState(0);
  const [chatSyncSignal, setChatSyncSignal] = useState<{
    seq: number;
    topicId?: string;
    conceptId?: string | null;
  } | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [toast, setToast] = useState<string>('');

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('cs_mentor_theme', theme);
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme) {
      metaTheme.setAttribute('content', theme === 'light' ? '#ffffff' : '#191919');
    }
  }, [theme]);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => setToast((cur) => (cur === msg ? '' : cur)), 4500);
  }, []);

  const loadTopicDetail = useCallback(
    async (topicId: string, preserveConcept = true, preferredConceptId?: string | null) => {
      const res = await api.getTopic(topicId);
      const wasSameLoadedTopic = loadedTopicIdRef.current === topicId;
      loadedTopicIdRef.current = topicId;
      setActiveTopic(res.topic);
      setSelectedConceptId((prev) => {
        if (preferredConceptId && res.topic.concepts.some((c) => c.id === preferredConceptId)) {
          return preferredConceptId;
        }
        if (preserveConcept && wasSameLoadedTopic && prev === null) {
          return null;
        }
        if (preserveConcept && prev && res.topic.concepts.some((c) => c.id === prev)) {
          return prev;
        }
        return res.topic.concepts[0]?.id ?? null;
      });
    },
    []
  );

  const refreshAll = useCallback(
    async (preferTopicId?: string, preferConceptId?: string | null) => {
      const [m, tRes] = await Promise.all([
        api.getMeta(),
        api.listTopics(),
      ]);
      setMeta(m);
      setTopics(tRes.topics);
      const targetId = preferTopicId || activeTopic?.id || tRes.topics[0]?.id;
      if (targetId) {
        await loadTopicDetail(targetId, !preferTopicId || Boolean(preferConceptId), preferConceptId);
      } else {
        setActiveTopic(null);
      }
    },
    [activeTopic?.id, loadTopicDetail]
  );

  // Initial auth check
  useEffect(() => {
    api
      .authMe()
      .then((res) => {
        if (res.authenticated && res.username) {
          setUsername(res.username);
        }
      })
      .catch(() => {})
      .finally(() => setAuthChecked(true));
  }, []);

  // Load workspace once authenticated (honoring ?topic=&unit= deep links from Shaodian)
  useEffect(() => {
    if (username) {
      const q = initialQueryRef.current;
      initialQueryRef.current = { topicId: null, unitId: null };
      refreshAll(q.topicId || undefined, q.unitId).catch(() => {});
    }
  }, [username]);

  // Auto-resync topic, messages & Shaodian edits when mobile PWA resumes from background / reconnects
  useEffect(() => {
    if (!username || !activeTopic?.id) return;
    const syncOnReturn = () => {
      if (document.visibilityState === 'hidden') return;
      const now = Date.now();
      if (now - lastFocusSyncRef.current < 2500) return;
      lastFocusSyncRef.current = now;
      loadTopicDetail(activeTopic.id, true).catch(() => {});
      setChatSyncSignal({
        seq: now,
        topicId: activeTopic.id,
        conceptId: selectedConceptId,
      });
      if (selectedConceptId) {
        api
          .getConceptObsidian(selectedConceptId, false)
          .then((res) => {
            if (res.changed) {
              loadTopicDetail(activeTopic.id, true).catch(() => {});
              showToast('已從 Shaodian 同步最新筆記變更');
            }
          })
          .catch(() => {});
      }
    };
    window.addEventListener('focus', syncOnReturn);
    window.addEventListener('pageshow', syncOnReturn);
    window.addEventListener('online', syncOnReturn);
    document.addEventListener('visibilitychange', syncOnReturn);
    return () => {
      window.removeEventListener('focus', syncOnReturn);
      window.removeEventListener('pageshow', syncOnReturn);
      window.removeEventListener('online', syncOnReturn);
      document.removeEventListener('visibilitychange', syncOnReturn);
    };
  }, [username, activeTopic?.id, selectedConceptId, loadTopicDetail, showToast]);

  // Subscribe to SSE /api/events for live Background Assessor & Chat Turn completion receipts
  useEffect(() => {
    if (!username) return;
    const es = new EventSource('/api/events', { withCredentials: true });
    es.addEventListener('assessment_audit', () => {
      if (activeTopic?.id) {
        loadTopicDetail(activeTopic.id, true).catch(() => {});
      }
    });
    es.addEventListener('unit_research', (ev) => {
      try {
        applyResearchEvent(JSON.parse((ev as MessageEvent).data));
      } catch {
        // ignore malformed event
      }
    });
    es.addEventListener('unit_updated', (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as { topic_id?: string };
        if (activeTopic?.id && (!data.topic_id || data.topic_id === activeTopic.id)) {
          loadTopicDetail(activeTopic.id, true).catch(() => {});
        }
      } catch {
        // ignore malformed event
      }
    });
    es.addEventListener('chat_turn_done', (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          topic_id?: string;
          concept_id?: string | null;
        };
        if (activeTopic?.id && (!data.topic_id || data.topic_id === activeTopic.id)) {
          loadTopicDetail(activeTopic.id, true).catch(() => {});
          setChatSyncSignal({
            seq: Date.now(),
            topicId: data.topic_id,
            conceptId: data.concept_id ?? null,
          });
        }
      } catch {
        // ignore malformed event
      }
    });
    es.addEventListener('chat_turn_error', (ev) => {
      try {
        const data = JSON.parse((ev as MessageEvent).data) as {
          topic_id?: string;
          concept_id?: string | null;
        };
        if (activeTopic?.id && (!data.topic_id || data.topic_id === activeTopic.id)) {
          setChatSyncSignal({
            seq: Date.now(),
            topicId: data.topic_id,
            conceptId: data.concept_id ?? null,
          });
        }
      } catch {
        // ignore malformed event
      }
    });
    return () => es.close();
  }, [username, activeTopic?.id, loadTopicDetail]);

  const selectedConcept = useMemo(() => {
    if (!activeTopic || !selectedConceptId) return null;
    return activeTopic.concepts.find((c) => c.id === selectedConceptId) || null;
  }, [activeTopic, selectedConceptId]);

  const conceptAncestors = useMemo(() => {
    if (!activeTopic || !selectedConcept?.parent_concept_id) return [] as Concept[];
    const byId = new Map(activeTopic.concepts.map((c) => [c.id, c]));
    const chain: Concept[] = [];
    let curId: string | null = selectedConcept.parent_concept_id;
    const seen = new Set<string>([selectedConcept.id]);
    while (curId && byId.has(curId) && !seen.has(curId)) {
      seen.add(curId);
      const node: Concept | undefined = byId.get(curId);
      if (!node) break;
      chain.unshift(node);
      curId = node.parent_concept_id;
    }
    return chain;
  }, [activeTopic, selectedConcept]);

  const handleLogout = async () => {
    await api.logout();
    loadedTopicIdRef.current = null;
    setUsername(null);
    setActiveTopic(null);
  };

  if (!authChecked) {
    return (
      <div
        className="h-full flex items-center justify-center text-[13px]"
        style={{ background: 'var(--bg-canvas)', color: 'var(--text-muted)' }}
      >
        載入工作區中...
      </div>
    );
  }

  const iosGuideModal = pwa.showIosGuide ? (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
      onClick={() => pwa.setShowIosGuide(false)}
    >
      <div
        className="notion-modal w-full max-w-sm p-5 space-y-4"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between">
          <div className="text-[15px] font-semibold">將 CS Mentor 加入主畫面</div>
          <button
            type="button"
            aria-label="關閉安裝說明"
            onClick={() => pwa.setShowIosGuide(false)}
            className="notion-ghost-btn p-1"
          >
            <X size={15} />
          </button>
        </div>
        <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
          在 iPhone / iPad 的 Safari 完成以下兩步，即可像原生 App 全螢幕獨立開啟：
        </p>
        <div className="space-y-2.5 text-[13px]">
          <div
            className="rounded-[8px] px-3 py-2.5 flex items-center gap-2.5"
            style={{ background: 'var(--bg-sidebar)' }}
          >
            <Share size={15} style={{ color: 'var(--accent-cyan)' }} className="shrink-0" />
            <span>1. 點擊 Safari 工具列的「分享」按鈕</span>
          </div>
          <div
            className="rounded-[8px] px-3 py-2.5 flex items-center gap-2.5"
            style={{ background: 'var(--bg-sidebar)' }}
          >
            <PlusSquare size={15} style={{ color: 'var(--accent-emerald)' }} className="shrink-0" />
            <span>2. 向下滑動選擇「加入主畫面」並點選新增</span>
          </div>
        </div>
        <div className="flex justify-end pt-1">
          <button
            type="button"
            onClick={() => pwa.setShowIosGuide(false)}
            className="notion-primary-btn px-3.5 py-1.5 text-[13px]"
          >
            知道了
          </button>
        </div>
      </div>
    </div>
  ) : null;

  if (!username) {
    return (
      <>
        <LoginView
          theme={theme}
          onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          onSuccess={(u) => setUsername(u)}
          canInstallPwa={pwa.canPromptInstall || pwa.isIosManualInstall}
          onInstallPwa={() => pwa.triggerInstall()}
        />
        {iosGuideModal}
      </>
    );
  }

  return (
    <div className="h-full flex overflow-hidden" style={{ background: 'var(--bg-canvas)' }}>
      {/* Full-Height Notion Left Sidebar (Desktop) */}
      {sidebarOpen && (
        <div className="hidden lg:block w-64 shrink-0 h-full">
          <Sidebar
            topics={topics}
            activeTopic={activeTopic}
            selectedConceptId={selectedConceptId}
            activeView={activeView}
            username={username}
            theme={theme}
            onSelectTopic={(id) => {
              setCapstoneIndex(null);
              loadTopicDetail(id, false);
            }}
            onSelectConcept={(cid) => {
              setCapstoneIndex(null);
              setSelectedConceptId(cid);
            }}
            onChangeView={setActiveView}
            onOpenNewTopic={() => setShowNewTopic(true)}
            onStartCapstone={() => setActiveView('record')}
            onOpenSettings={() => setShowSettings(true)}
            onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
            onLogout={handleLogout}
            onRefreshTopic={() => refreshAll(activeTopic?.id)}
            onNotify={showToast}
            onCollapseDesktop={() => setSidebarOpen(false)}
          />
        </div>
      )}

      {/* Mobile Drawer Sidebar */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-40 lg:hidden flex">
          <div className="w-64 max-w-[82vw] h-full shadow-2xl">
            <Sidebar
              topics={topics}
              activeTopic={activeTopic}
              selectedConceptId={selectedConceptId}
              activeView={activeView}
              username={username}
              theme={theme}
              onSelectTopic={(id) => {
                setCapstoneIndex(null);
                loadTopicDetail(id, false);
              }}
              onSelectConcept={(cid) => {
                setCapstoneIndex(null);
                setSelectedConceptId(cid);
              }}
              onChangeView={setActiveView}
              onOpenNewTopic={() => setShowNewTopic(true)}
              onStartCapstone={() => setActiveView('record')}
              onOpenSettings={() => setShowSettings(true)}
              onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
              onLogout={handleLogout}
              onRefreshTopic={() => refreshAll(activeTopic?.id)}
              onNotify={showToast}
              onCloseMobile={() => setMobileMenuOpen(false)}
            />
          </div>
          <div className="flex-1 bg-black/55" onClick={() => setMobileMenuOpen(false)} />
        </div>
      )}

      {/* Right Workspace Column (Top Breadcrumb Bar + Canvas + Optional Side Peek) */}
      <div className="flex-1 flex flex-col min-w-0 h-full">
        {/* Minimal 44px Notion Topbar */}
        <header
          className="min-h-11 pwa-safe-top px-3 border-b flex items-center justify-between gap-2 shrink-0 z-20"
          style={{ background: 'var(--bg-canvas)', borderColor: 'var(--border-subtle)' }}
        >
          {/* Left: Sidebar Toggle + Notion Breadcrumb */}
          <div className="flex items-center gap-1.5 min-w-0">
            <button
              onClick={() => setMobileMenuOpen((v) => !v)}
              aria-label={mobileMenuOpen ? '關閉側邊導覽' : '開啟側邊導覽'}
              className="notion-ghost-btn lg:hidden p-1.5 shrink-0"
            >
              <Menu size={16} />
            </button>

            {!sidebarOpen && (
              <button
                onClick={() => setSidebarOpen(true)}
                aria-label="展開側邊欄"
                className="notion-ghost-btn hidden lg:inline-flex p-1.5 shrink-0"
                title="展開側邊欄"
              >
                <PanelLeftOpen size={15} />
              </button>
            )}

            <nav className="flex items-center gap-1 text-[13px] min-w-0 overflow-hidden">
              {activeTopic ? (
                <>
                  <button
                    type="button"
                    onClick={() => {
                      setCapstoneIndex(null);
                      setSelectedConceptId(null);
                      setActiveView('chat');
                    }}
                    className="notion-ghost-btn px-1.5 py-0.5 text-[13px] truncate max-w-[180px] sm:max-w-[260px]"
                    style={{
                      color:
                        selectedConcept || activeView === 'record'
                          ? 'var(--text-secondary)'
                          : 'var(--text-primary)',
                    }}
                    title={activeTopic.title}
                  >
                    <span className="truncate">{activeTopic.title}</span>
                  </button>

                  {activeView === 'record' ? (
                    <>
                      <span style={{ color: 'var(--text-muted)' }}>/</span>
                      <span
                        className="px-1.5 py-0.5 font-medium truncate"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        知識架構與資料庫
                      </span>
                    </>
                  ) : capstoneIndex !== null ? (
                    <>
                      <span style={{ color: 'var(--text-muted)' }}>/</span>
                      <span
                        className="px-1.5 py-0.5 font-medium truncate"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        閉卷口試 Q{capstoneIndex + 1}
                      </span>
                    </>
                  ) : selectedConcept ? (
                    <>
                      {conceptAncestors.map((anc, idx) => {
                        const hideOnMobile = conceptAncestors.length > 1 && idx < conceptAncestors.length - 1;
                        return (
                          <React.Fragment key={anc.id}>
                            <span
                              className={hideOnMobile ? 'hidden md:inline' : ''}
                              style={{ color: 'var(--text-muted)' }}
                            >
                              /
                            </span>
                            {idx === 0 && conceptAncestors.length > 1 && (
                              <span
                                className="md:hidden text-[12px] px-0.5"
                                style={{ color: 'var(--text-muted)' }}
                              >
                                … /
                              </span>
                            )}
                            <button
                              type="button"
                              onClick={() => {
                                setCapstoneIndex(null);
                                setSelectedConceptId(anc.id);
                                setActiveView('chat');
                              }}
                              className={`${
                                hideOnMobile ? 'hidden md:inline-flex' : 'inline-flex'
                              } notion-ghost-btn px-1.5 py-0.5 text-[12.5px] truncate max-w-[120px] sm:max-w-[200px]`}
                              style={{ color: 'var(--text-secondary)' }}
                              title={`進入學習單元：${anc.title}`}
                            >
                              <span className="truncate">{anc.title}</span>
                            </button>
                          </React.Fragment>
                        );
                      })}
                      <span style={{ color: 'var(--text-muted)' }}>/</span>
                      <span
                        className="px-1.5 py-0.5 font-medium truncate"
                        style={{ color: 'var(--text-primary)' }}
                        title={selectedConcept.title}
                      >
                        {selectedConcept.title}
                      </span>
                    </>
                  ) : null}
                </>
              ) : (
                <span className="px-1.5 py-0.5" style={{ color: 'var(--text-muted)' }}>
                  尚未選擇主題
                </span>
              )}
            </nav>
          </div>

          {/* Right: Install PWA (when applicable) + Side Peek Toggle */}
          <div className="flex items-center gap-1 shrink-0">
            {(pwa.canPromptInstall || pwa.isIosManualInstall) && (
              <button
                type="button"
                onClick={async () => {
                  const res = await pwa.triggerInstall();
                  if (res === 'accepted') {
                    showToast('已安裝 CS Learning Mentor App');
                  }
                }}
                className="notion-outline-btn px-2 py-1 text-[12px]"
                title="安裝為桌面／手機獨立 App"
              >
                <Download size={13} />
                <span className="hidden md:inline">安裝 App</span>
              </button>
            )}

            {activeTopic && activeView === 'chat' && (
              <button
                onClick={() => {
                  setOpenBlueprintSignal(0);
                  setOpenSubunitsSignal(0);
                  setOpenSourcesSignal(0);
                  setShowInspector((v) => !v);
                }}
                data-active={showInspector ? 'true' : 'false'}
                aria-label={showInspector ? '收合單元資訊與設定欄' : '展開單元資訊與設定欄'}
                className="notion-ghost-btn inline-flex p-1.5"
                title={showInspector ? '收合單元資訊與設定欄' : '展開單元資訊與設定欄'}
              >
                <PanelRight size={15} />
              </button>
            )}
          </div>
        </header>

        {/* Main Content + Optional Right Inspector */}
        <div className="flex-1 flex min-h-0 relative">
          <main className="flex-1 min-w-0 h-full">
            {!activeTopic || !meta ? (
              <div className="h-full flex flex-col items-center justify-center p-6 text-center space-y-3">
                <div className="text-[15px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                  尚未選擇學習主題
                </div>
                <p className="text-[13px] max-w-sm" style={{ color: 'var(--text-secondary)' }}>
                  建立一個新的電腦科學主題，或貼上既有學習大綱開始建構心智模型。
                </p>
                <button
                  onClick={() => setShowNewTopic(true)}
                  className="notion-primary-btn px-3.5 py-1.5 text-[13px]"
                >
                  <Plus size={14} /> 建立第一個學習主題
                </button>
              </div>
            ) : activeView === 'record' ? (
              <KnowledgeRecord
                topic={activeTopic}
                theme={theme}
                onSelectConceptForChat={(cid) => {
                  setCapstoneIndex(null);
                  setSelectedConceptId(cid);
                  setActiveView('chat');
                }}
                onStartCapstoneQuestion={(idx) => {
                  const q = activeTopic.capstone_questions[idx];
                  setSelectedConceptId(null);
                  setCapstoneIndex(idx);
                  setActiveView('chat');
                  setPendingTrigger({
                    command: 'capstone_viva',
                    message: `請以架構審查官身分針對通關第 ${idx + 1} 題開始口試檢核：「${q?.question || ''}」。先請我作答，不要提示答案。`,
                    closedBook: false,
                    capstoneIndex: idx,
                  });
                }}
                onRefreshTopic={() => refreshAll(activeTopic.id)}
                onNotify={showToast}
                onDeleteTopic={async () => {
                  if (!confirm(`確定刪除主題「${activeTopic.title}」及其所有紀錄？`)) return;
                  await api.deleteTopic(activeTopic.id);
                  setActiveTopic(null);
                  await refreshAll();
                }}
              />
            ) : (
              <MentorChat
                topic={activeTopic}
                concept={selectedConcept}
                meta={meta}
                theme={theme}
                closedBook={closedBook}
                onToggleClosedBook={setClosedBook}
                capstoneIndex={capstoneIndex}
                onSelectCapstoneIndex={setCapstoneIndex}
                onSelectConcept={(cid) => {
                  setCapstoneIndex(null);
                  setSelectedConceptId(cid);
                }}
                onOpenBlueprintInspector={() => {
                  setOpenSubunitsSignal(0);
                  setOpenSourcesSignal(0);
                  setShowInspector(true);
                  setOpenBlueprintSignal((n) => n + 1);
                }}
                onOpenSubunitsInspector={() => {
                  setOpenBlueprintSignal(0);
                  setOpenSourcesSignal(0);
                  setShowInspector(true);
                  setOpenSubunitsSignal((n) => n + 1);
                }}
                onOpenSourcesInspector={() => {
                  setOpenBlueprintSignal(0);
                  setOpenSubunitsSignal(0);
                  setShowInspector(true);
                  setOpenSourcesSignal((n) => n + 1);
                }}
                onOpenCapstoneOverview={() => setActiveView('record')}
                onRefreshTopic={() => refreshAll(activeTopic.id)}
                onNotify={showToast}
                chatSyncSignal={chatSyncSignal}
                pendingTrigger={pendingTrigger}
                onConsumedTrigger={() => setPendingTrigger(null)}
              />
            )}
          </main>

          {/* Right Collapsible Notion Side-Peek Inspector (Desktop xl+) */}
          {showInspector && activeTopic && activeView === 'chat' && (
            <>
              <div className="hidden xl:block w-80 shrink-0 h-full">
                <InspectorDrawer
                  topic={activeTopic}
                  concept={selectedConcept}
                  meta={meta}
                  theme={theme}
                  closedBook={closedBook}
                  onRefreshTopic={() => refreshAll(activeTopic.id)}
                  onSelectConcept={(cid) => {
                    setCapstoneIndex(null);
                    setSelectedConceptId(cid);
                  }}
                  openBlueprintSignal={openBlueprintSignal}
                  openSubunitsSignal={openSubunitsSignal}
                  openSourcesSignal={openSourcesSignal}
                  onCollapse={() => setShowInspector(false)}
                  onNotify={showToast}
                />
              </div>

              {/* Overlay Drawer for < xl screens when manually opened */}
              <div className="fixed inset-0 z-40 xl:hidden flex justify-end">
                <div className="flex-1 bg-black/50" onClick={() => setShowInspector(false)} />
                <div className="w-80 max-w-[88vw] h-full shadow-2xl pwa-safe-top">
                  <InspectorDrawer
                    topic={activeTopic}
                    concept={selectedConcept}
                    meta={meta}
                    theme={theme}
                    closedBook={closedBook}
                    onRefreshTopic={() => refreshAll(activeTopic.id)}
                    onSelectConcept={(cid) => {
                      setCapstoneIndex(null);
                      setSelectedConceptId(cid);
                      setShowInspector(false);
                    }}
                    openBlueprintSignal={openBlueprintSignal}
                    openSubunitsSignal={openSubunitsSignal}
                    openSourcesSignal={openSourcesSignal}
                    onCollapse={() => setShowInspector(false)}
                    onNotify={showToast}
                  />
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* Modals */}
      {showNewTopic && meta && (
        <NewTopicModal
          meta={meta}
          onClose={() => setShowNewTopic(false)}
          onCreated={async (created, warning) => {
            setShowNewTopic(false);
            await refreshAll(created.id);
            setActiveView('chat');
            if (warning) showToast(warning);
            else showToast(`已建立主題「${created.title}」`);
          }}
        />
      )}

      {showSettings && meta && (
        <SettingsModal
          meta={meta}
          theme={theme}
          pwa={pwa}
          onToggleTheme={() => setTheme((t) => (t === 'dark' ? 'light' : 'dark'))}
          onUpdatedMeta={() => refreshAll(activeTopic?.id)}
          onClose={() => setShowSettings(false)}
        />
      )}

      {iosGuideModal}

      {/* Subtle Notion Toast */}
      {toast && (
        <div
          className="notion-popover fixed bottom-5 right-5 z-50 max-w-sm px-3.5 py-2.5 text-[13px]"
          style={{ color: 'var(--text-primary)' }}
        >
          {toast}
        </div>
      )}
    </div>
  );
}
