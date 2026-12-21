import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Compass,
  ExternalLink,
  EyeOff,
  FileText,
  Flame,
  GitBranch,
  HelpCircle,
  Lightbulb,
  Loader2,
  Map as MapIcon,
  MessageSquare,
  Mic,
  MicOff,
  Microscope,
  Play,
  Plus,
  RefreshCw,
  Send,
  SlidersHorizontal,
  Sparkles,
  Square,
  Trash2,
  X,
  Zap,
} from 'lucide-react';
import { api } from '../api';
import type {
  AssessmentAudit,
  ChatMessage,
  Concept,
  MentorCommand,
  MetaInfo,
  ObsidianConceptLinks,
  SavedWidget,
  TopicDetail,
  UnitSource,
} from '../types';
import { RichMarkdown } from './RichMarkdown';
import { SourceViewerModal } from './SourceViewerModal';
import { RESEARCH_STATUS_LABEL, isResearchActive, useUnitSources } from '../sourcesStore';
import { SandboxedWidget } from './SandboxedWidget';
import { TopicOverview } from './TopicOverview';

interface Props {
  topic: TopicDetail;
  concept: Concept | null;
  meta: MetaInfo;
  theme: 'dark' | 'light';
  closedBook: boolean;
  onToggleClosedBook: (v: boolean) => void;
  capstoneIndex: number | null;
  onSelectCapstoneIndex: (idx: number | null) => void;
  onSelectConcept?: (conceptId: string | null) => void;
  onOpenBlueprintInspector?: () => void;
  onOpenSubunitsInspector?: () => void;
  onOpenSourcesInspector?: () => void;
  onOpenCapstoneOverview?: () => void;
  onRefreshTopic: () => Promise<void>;
  onNotify?: (msg: string) => void;
  chatSyncSignal?: { seq: number; topicId?: string; conceptId?: string | null } | null;
  pendingTrigger?: { command: MentorCommand; message: string; closedBook?: boolean; capstoneIndex?: number | null } | null;
  onConsumedTrigger?: () => void;
}

function isMobileTouchClient(): boolean {
  if (typeof window === 'undefined') return false;
  const coarse = window.matchMedia?.('(pointer: coarse)')?.matches ?? false;
  const noHover = window.matchMedia?.('(hover: none)')?.matches ?? false;
  const uaMobile = /Android|webOS|iPhone|iPad|iPod|BlackBerry|IEMobile|Opera Mini|Mobile/i.test(
    navigator.userAgent || ''
  );
  return (
    (coarse && noHover) ||
    (coarse && (navigator.maxTouchPoints || 0) > 0 && window.innerWidth <= 1024) ||
    uaMobile
  );
}

interface CommandDef {
  cmd: MentorCommand;
  label: string;
  shortDesc: string;
  defaultMsg: string;
  icon: React.ReactNode;
  autoClosedBook?: boolean;
}

const LEGACY_BOILERPLATE_MSGS = [
  '請針對目前概念，依我的難度用直覺類比與清楚的底層機制講解（必要時附圖）。',
  '請扮演好奇的新手工程師，準備好聽我用白話解釋這個概念，幫我揪出專有名詞黑箱與邏輯跳步。',
];

const STEP_COMMANDS: Record<'diagnose_prereqs' | 'explain' | 'feynman_check' | 'quiz', CommandDef> = {
  diagnose_prereqs: {
    cmd: 'diagnose_prereqs',
    label: '診斷前置',
    shortDesc: '先花 2 分鐘測 3 題，找出已會基礎與缺口',
    defaultMsg: '請先幫我做本主題的前置知識診斷，出 3 題短題測試我現有的基礎。',
    icon: <Compass size={13} />,
  },
  explain: {
    cmd: 'explain',
    label: '白話講解',
    shortDesc: '融合來源與知識，整理一篇約 15 分鐘的模組化骨幹導讀文章',
    defaultMsg:
      '請結合本單元來源與你的專業知識，整理一篇約 15 分鐘閱讀份量、模組化骨幹化且完整涵蓋本單元內容的白話導讀文章（不鑽牛角尖，讀完後我再決定開子單元或進入費曼學習）。',
    icon: <Lightbulb size={13} />,
  },
  feynman_check: {
    cmd: 'feynman_check',
    label: '費曼學習',
    shortDesc: '第二階段：由 AI 依文章骨幹主動提問、你用白話作答檢驗',
    defaultMsg:
      '我已經讀完並大致懂了這篇白話講解，請開始第二階段費曼學習：由你依本單元核心骨幹主動向我提問，我來回答。',
    icon: <MessageSquare size={13} />,
  },
  quiz: {
    cmd: 'quiz',
    label: '理解驗收',
    shortDesc: '用 1 題底層因果與邊界情境題確認是否真正想通',
    defaultMsg: 'Quiz me：請針對目前單元對我出 1 題考驗底層因果與系統機制的思考題，不要先提示答案。',
    icon: <HelpCircle size={13} />,
  },
};

function estimateReadingMinutes(markdown: string): number {
  const diagramCount = (markdown.match(/```mermaid/gi) || []).length;
  const plain = markdown.replace(/```[\s\S]*?```/g, ' ');
  const cjk = (plain.match(/[\u4e00-\u9fff]/g) || []).length;
  const words = (plain.replace(/[\u4e00-\u9fff]/g, ' ').match(/[A-Za-z0-9_]+/g) || []).length;
  const mins = cjk / 260 + words / 170 + diagramCount * 0.8;
  return Math.max(1, Math.round(mins));
}

const EXTRA_TOOLS: CommandDef[] = [
  {
    cmd: 'diagnose_prereqs',
    label: '主題前置診斷',
    shortDesc: '用 3 題短題校準整門課的基礎前置狀態',
    defaultMsg: '請先幫我做本主題的前置知識診斷，出 3 題短題測試我現有的基礎。',
    icon: <Compass size={14} />,
  },
  {
    cmd: 'generate_widget',
    label: '生成互動圖解',
    shortDesc: '針對目前單元現場生成可操作的安全沙盒視覺化',
    defaultMsg: '請為這個單元設計並生成一個可親手操作（可故意弄壞觀察後果）的安全沙盒互動視覺化元件！',
    icon: <Sparkles size={14} />,
  },
  {
    cmd: 'challenge',
    label: '陌生工程難題',
    shortDesc: '來一題沒見過的真實工程異常或架構權衡題',
    defaultMsg: 'Challenge me：請給我一個真實的工程異常或邊界權衡難題，讓我獨立推演根因。',
    icon: <Flame size={14} />,
  },
  {
    cmd: 'deep_dive',
    label: '深度規格剖析',
    shortDesc: '深入技術規格細節、版本演進與一手文件對照',
    defaultMsg: 'Deep dive：請深入技術規格細節、版本演進差異、邊界條件與權威一手文件對應章節。',
    icon: <Microscope size={14} />,
  },
  {
    cmd: 'roadmap',
    label: '學習路線圖',
    shortDesc: '依目前掌握與前置缺口繪製依賴導向學習路線',
    defaultMsg: 'Build a learning roadmap：請依我目前的掌握狀態與前置缺口，畫出接下來的學習路線圖。',
    icon: <MapIcon size={14} />,
  },
];

const STAGE_RANK: Record<string, number> = {
  unread: 0,
  read: 1,
  understood: 2,
  explained: 3,
  applied: 4,
  mastered: 5,
};

function buildThreadKey(topicId: string, conceptId: string | null): string {
  return `${topicId}::${conceptId ?? '__root__'}`;
}

function mergeMessagesById(base: ChatMessage[], additions: ChatMessage[]): ChatMessage[] {
  const indexById = new Map<string, number>();
  const merged = [...base];
  merged.forEach((m, idx) => indexById.set(m.id, idx));
  for (const item of additions) {
    const existingIdx = indexById.get(item.id);
    if (existingIdx !== undefined) {
      merged[existingIdx] = item;
    } else {
      indexById.set(item.id, merged.length);
      merged.push(item);
    }
  }
  return merged;
}

interface ActiveThreadStream {
  threadKey: string;
  topicId: string;
  conceptId: string | null;
  unitTitle: string;
  optimisticUser: ChatMessage;
  knownMsgIds: string[];
  streamText: string;
  streamThoughts: string;
  command: MentorCommand;
  reconnecting?: boolean;
}

export const MentorChat: React.FC<Props> = ({
  topic,
  concept,
  meta,
  theme,
  closedBook,
  onToggleClosedBook,
  capstoneIndex,
  onSelectCapstoneIndex,
  onSelectConcept,
  onOpenSubunitsInspector,
  onOpenCapstoneOverview,
  onRefreshTopic,
  onNotify,
  chatSyncSignal,
  pendingTrigger,
  onConsumedTrigger,
}) => {
  const isTopicOverview = !concept && capstoneIndex === null;

  // NotebookLM-style per-unit sources (citations [S1] in mentor replies)
  const unitSources = useUnitSources(concept?.id ?? null);
  const [viewingSource, setViewingSource] = useState<UnitSource | null>(null);
  const citationMap = useMemo(() => {
    if (!concept) return undefined;
    const m: Record<string, string> = {};
    for (const s of unitSources.sources) {
      m[s.label] = `${s.label} · ${s.domain} · ${s.title}`.slice(0, 160);
    }
    return m;
  }, [concept, unitSources.sources]);
  const handleCite = (label: string) => {
    const src = unitSources.sources.find((s) => s.label === label);
    if (src) setViewingSource(src);
  };
  const researchActive = isResearchActive(unitSources.job?.status);

  const currentThreadKey = useMemo(
    () => buildThreadKey(topic.id, concept?.id ?? null),
    [topic.id, concept?.id]
  );
  const activeThreadKeyRef = useRef(currentThreadKey);
  activeThreadKeyRef.current = currentThreadKey;

  const messagesLoadedKeyRef = useRef<string | null>(null);
  const msgFetchSeqRef = useRef(0);

  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingMessages, setLoadingMessages] = useState(false);
  const [draftByThread, setDraftByThread] = useState<Record<string, string>>({});
  const [streamsByThread, setStreamsByThread] = useState<Record<string, ActiveThreadStream>>({});
  const streamsByThreadRef = useRef<Record<string, ActiveThreadStream>>({});
  streamsByThreadRef.current = streamsByThread;

  const onRefreshTopicRef = useRef(onRefreshTopic);
  onRefreshTopicRef.current = onRefreshTopic;
  const onNotifyRef = useRef(onNotify);
  onNotifyRef.current = onNotify;
  const recoveryRef = useRef<
    Record<string, { timer: number | null; triggerNow: () => void; cancel: () => void }>
  >({});

  useEffect(() => {
    return () => {
      for (const entry of Object.values(recoveryRef.current)) {
        entry.cancel();
      }
      recoveryRef.current = {};
    };
  }, []);

  const [cmdByThread, setCmdByThread] = useState<Record<string, MentorCommand>>({});
  const [errorByThread, setErrorByThread] = useState<Record<string, string>>({});
  const [assessorPendingIds, setAssessorPendingIds] = useState<Record<string, boolean>>({});
  const [unitTabByThread, setUnitTabByThread] = useState<Record<string, 'article' | 'chat'>>({});
  const [obsidianLinks, setObsidianLinks] = useState<ObsidianConceptLinks | null>(null);
  const [syncingObsidian, setSyncingObsidian] = useState(false);

  const [showWidgetsDock, setShowWidgetsDock] = useState(true);
  const [activeWidgetIdx, setActiveWidgetIdx] = useState(0);
  const [toolsMenuOpen, setToolsMenuOpen] = useState(false);
  const [spawnModalOpen, setSpawnModalOpen] = useState(false);
  const [spawnParentId, setSpawnParentId] = useState<string>('');
  const [spawnTitle, setSpawnTitle] = useState('');
  const [spawnReason, setSpawnReason] = useState('');
  const [spawnError, setSpawnError] = useState('');
  const [spawning, setSpawning] = useState(false);
  const [dismissedSubs, setDismissedSubs] = useState<Record<string, boolean>>({});
  const [selectionPopup, setSelectionPopup] = useState<{ text: string; top: number; left: number } | null>(null);
  const [isMobileTouch, setIsMobileTouch] = useState<boolean>(() => isMobileTouchClient());

  useEffect(() => {
    const sync = () => setIsMobileTouch(isMobileTouchClient());
    const mqCoarse = window.matchMedia?.('(pointer: coarse)');
    const mqNoHover = window.matchMedia?.('(hover: none)');
    mqCoarse?.addEventListener?.('change', sync);
    mqNoHover?.addEventListener?.('change', sync);
    window.addEventListener('resize', sync);
    return () => {
      mqCoarse?.removeEventListener?.('change', sync);
      mqNoHover?.removeEventListener?.('change', sync);
      window.removeEventListener('resize', sync);
    };
  }, []);

  // Derived per-unit state (strictly isolated to the currently viewed unit)
  const currentStream = streamsByThread[currentThreadKey] ?? null;
  const streaming = Boolean(currentStream);
  const streamText = currentStream?.streamText ?? '';
  const streamThoughts = currentStream?.streamThoughts ?? '';
  const activeCommand = cmdByThread[currentThreadKey] ?? 'free';
  const errorMsg = errorByThread[currentThreadKey] ?? '';
  const input = draftByThread[currentThreadKey] ?? '';

  const setInput = (
    valOrUpdater: string | ((prev: string) => string),
    targetKey: string = activeThreadKeyRef.current
  ) => {
    setDraftByThread((prev) => {
      const cur = prev[targetKey] ?? '';
      const nextVal = typeof valOrUpdater === 'function' ? valOrUpdater(cur) : valOrUpdater;
      if (nextVal === cur) return prev;
      return { ...prev, [targetKey]: nextVal };
    });
  };

  const setErrorMsg = (msg: string, targetKey: string = activeThreadKeyRef.current) => {
    setErrorByThread((prev) => {
      if (!msg && !prev[targetKey]) return prev;
      const next = { ...prev };
      if (msg) next[targetKey] = msg;
      else delete next[targetKey];
      return next;
    });
  };

  const displayedMessages = useMemo(() => {
    if (!currentStream) return messages;
    const knownSet = new Set(currentStream.knownMsgIds);
    const alreadyPersistedUserMsg = messages.some(
      (m) => m.role === 'user' && !knownSet.has(m.id)
    );
    if (alreadyPersistedUserMsg) {
      return messages;
    }
    return [...messages, currentStream.optimisticUser];
  }, [messages, currentStream]);

  // Sync & resolve Shaodian Obsidian links whenever active learning unit changes
  useEffect(() => {
    setObsidianLinks(null);
    if (!concept || !meta.obsidian?.enabled) return;
    let cancelled = false;
    api
      .getConceptObsidian(concept.id, true)
      .then((res) => {
        if (cancelled) return;
        setObsidianLinks(res.links);
        if (res.changed) {
          onRefreshTopic().catch(() => {});
          onNotify?.('已從 Shaodian 同步最新白話講義與費曼筆記');
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [concept?.id, meta.obsidian?.enabled]);

  const handleSyncUnitObsidian = async () => {
    if (!concept || syncingObsidian) return;
    setSyncingObsidian(true);
    try {
      const res = await api.syncConceptObsidian(concept.id, 'pull');
      setObsidianLinks(res.links);
      await onRefreshTopic();
      onNotify?.(
        res.changed ? '已從 Shaodian 同步最新編輯內容' : '與 Shaodian 筆記已是最新同步狀態'
      );
    } catch (err) {
      onNotify?.(err instanceof Error ? err.message : '同步 Shaodian 失敗');
    } finally {
      setSyncingObsidian(false);
    }
  };

  const fixedExplainArticle = (concept?.explain_article || '').trim();
  const isStreamingExplain = Boolean(currentStream && currentStream.command === 'explain');
  const hasNonExplainDialogue = useMemo(
    () => displayedMessages.some((m) => m.command !== 'explain'),
    [displayedMessages]
  );

  const activeUnitTab: 'article' | 'chat' = useMemo(() => {
    if (!concept || capstoneIndex !== null) return 'chat';
    const explicit = unitTabByThread[currentThreadKey];
    if (explicit) return explicit;
    if (isStreamingExplain) return 'article';
    if (hasNonExplainDialogue) return 'chat';
    return 'article';
  }, [concept, capstoneIndex, unitTabByThread, currentThreadKey, isStreamingExplain, hasNonExplainDialogue]);

  const setActiveUnitTab = (tab: 'article' | 'chat', targetKey: string = currentThreadKey) => {
    setUnitTabByThread((prev) => ({ ...prev, [targetKey]: tab }));
    if (tab === 'article' && scrollContainerRef.current) {
      scrollContainerRef.current.scrollTop = 0;
    }
  };

  const chatViewMessages = useMemo(() => {
    if (!concept || !fixedExplainArticle) return displayedMessages;
    const explainTriggers = new Set([
      STEP_COMMANDS.explain.defaultMsg,
      LEGACY_BOILERPLATE_MSGS[0],
      '[explain]',
    ]);
    return displayedMessages.filter(
      (m) => !(m.role === 'user' && m.command === 'explain' && explainTriggers.has(m.content.trim()))
    );
  }, [displayedMessages, concept, fixedExplainArticle]);

  const fixedArticleReadMins = useMemo(
    () => (fixedExplainArticle ? estimateReadingMinutes(fixedExplainArticle) : 0),
    [fixedExplainArticle]
  );

  const backgroundStreams = useMemo(
    () =>
      Object.values(streamsByThread).filter(
        (s) => s.topicId === topic.id && s.threadKey !== currentThreadKey
      ),
    [streamsByThread, topic.id, currentThreadKey]
  );

  // Voice recording state
  const [recording, setRecording] = useState(false);
  const [transcribing, setTranscribing] = useState(false);
  const mediaRecRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const speechRecRef = useRef<any>(null);

  const abortMapRef = useRef<Record<string, AbortController>>({});
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const contentInnerRef = useRef<HTMLDivElement | null>(null);
  const pendingScrollActionRef = useRef<'instant_bottom' | 'instant_top' | null>(null);
  const initialSnapUntilRef = useRef<number>(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const toolsMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    return () => {
      Object.values(abortMapRef.current).forEach((ctrl) => ctrl.abort());
      abortMapRef.current = {};
    };
  }, []);

  useEffect(() => {
    setSelectionPopup(null);
  }, [topic.id, concept?.id, streaming]);

  useEffect(() => {
    if (!selectionPopup) return;
    const hide = () => setSelectionPopup(null);
    const el = scrollContainerRef.current;
    el?.addEventListener('scroll', hide, { passive: true });
    window.addEventListener('resize', hide);
    return () => {
      el?.removeEventListener('scroll', hide);
      window.removeEventListener('resize', hide);
    };
  }, [selectionPopup]);

  const getHighlightedTerm = (): string => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return '';
    const txt = sel.toString().replace(/\s+/g, ' ').trim();
    if (txt.length < 2 || txt.length > 55) return '';
    return txt;
  };

  const handleArticleMouseUp = () => {
    if (!concept || streaming || isMobileTouch) return;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || sel.rangeCount === 0) {
      setSelectionPopup(null);
      return;
    }
    const anchorEl =
      sel.anchorNode instanceof Element ? sel.anchorNode : sel.anchorNode?.parentElement;
    if (!anchorEl?.closest('.md-body')) {
      setSelectionPopup(null);
      return;
    }
    const txt = sel.toString().replace(/\s+/g, ' ').trim();
    if (txt.length < 2 || txt.length > 55) {
      setSelectionPopup(null);
      return;
    }
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) {
      setSelectionPopup(null);
      return;
    }
    const left = Math.min(Math.max(rect.left + rect.width / 2, 120), window.innerWidth - 120);
    const top = Math.max(rect.top - 42, 56);
    setSelectionPopup({ text: txt, top, left });
  };

  const openSpawnModal = (prefillTitle?: string, prefillReason?: string) => {
    if (!concept) return;
    const picked = (prefillTitle ?? getHighlightedTerm()).trim();
    setSelectionPopup(null);
    setSpawnError('');
    setSpawnParentId(concept.id);
    if (picked) {
      setSpawnTitle(picked);
      setSpawnReason(
        prefillReason ?? '閱讀白話講解文章時遇到不懂的概念，拆出子學習單元深入理解'
      );
    } else if (prefillReason !== undefined) {
      setSpawnReason(prefillReason);
    }
    setSpawnModalOpen(true);
  };

  useEffect(() => {
    if (!toolsMenuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (toolsMenuRef.current && !toolsMenuRef.current.contains(e.target as Node)) {
        setToolsMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', onDown);
    return () => document.removeEventListener('mousedown', onDown);
  }, [toolsMenuOpen]);

  // Parent & next learning unit for flow completion
  const { parentUnit, nextConcept } = useMemo(() => {
    const byId = new Map(topic.concepts.map((c) => [c.id, c]));
    const parent = concept?.parent_concept_id ? byId.get(concept.parent_concept_id) || null : null;

    let next: Concept | null = null;
    if (!concept) {
      next = topic.concepts[0] || null;
    } else {
      const idx = topic.concepts.findIndex((c) => c.id === concept.id);
      if (idx >= 0 && idx + 1 < topic.concepts.length) {
        next = topic.concepts[idx + 1];
      } else if (parent) {
        next = parent;
      }
    }

    return { parentUnit: parent, nextConcept: next };
  }, [topic.concepts, concept]);

  // Uniform 3-step Unit Loop — identical across root and recursively spawned child units
  const journey = useMemo(() => {
    const stageRank = concept ? STAGE_RANK[concept.stage] ?? 0 : 0;
    const explainedInThread =
      Boolean((concept?.explain_article || '').trim()) ||
      messages.some(
        (m) => m.role === 'mentor' && (m.command === 'explain' || m.command === 'deep_dive')
      );
    const mentorDeclaredFeynmanPass = messages.some(
      (m) =>
        m.role === 'mentor' &&
        (m.content.includes('費曼檢驗通過') || m.content.includes('核心觀念已全部打通'))
    );
    const mentorDeclaredQuizPass = messages.some(
      (m) =>
        m.role === 'mentor' &&
        (m.content.includes('理解驗收通過') || m.content.includes('三拍閉環完成'))
    );

    const boilerplateSet = new Set([
      STEP_COMMANDS.explain.defaultMsg,
      STEP_COMMANDS.feynman_check.defaultMsg,
      STEP_COMMANDS.quiz.defaultMsg,
      STEP_COMMANDS.diagnose_prereqs.defaultMsg,
      ...LEGACY_BOILERPLATE_MSGS,
      ...EXTRA_TOOLS.map((t) => t.defaultMsg),
    ]);
    const userAnswerTurns = messages.filter(
      (m) => m.role === 'user' && !boilerplateSet.has(m.content.trim())
    ).length;
    const feynmanStarted =
      userAnswerTurns > 0 || messages.some((m) => m.command === 'feynman_check');
    const quizStarted = messages.some((m) => m.command === 'quiz');

    const step1Done = stageRank >= 1 || explainedInThread;
    const step2Done = stageRank >= 3 || mentorDeclaredFeynmanPass;
    const step3Done = stageRank >= 4 || mentorDeclaredQuizPass;

    let recommendedIdx: 1 | 2 | 3 | 4 = 1;
    let primaryCmd: CommandDef = STEP_COMMANDS.explain;
    let guideReason =
      '第 1 拍：先讀一篇約 15 分鐘的模組化白話導讀（中間不懂就開子單元，整篇搞懂進第二階段費曼學習）。';

    if (!step1Done) {
      recommendedIdx = 1;
      primaryCmd = STEP_COMMANDS.explain;
      guideReason =
        '第 1 拍：融合來源與知識產生約 15 分鐘模組化骨幹文章（中間不懂可開子單元，全懂進費曼學習）。';
    } else if (!step2Done) {
      recommendedIdx = 2;
      if (feynmanStarted) {
        primaryCmd = STEP_COMMANDS.quiz;
        guideReason =
          userAnswerTurns > 0
            ? `第 2 拍費曼學習進行中（AI 提問、你答，已作答 ${userAnswerTurns} 輪，講通核心骨幹即通關）`
            : '第 2 拍費曼學習已開始：請在下方輸入框直接回答 AI 的提問。';
      } else {
        primaryCmd = STEP_COMMANDS.feynman_check;
        guideReason =
          '讀完導讀文章了嗎？遇到不懂的概念可開出子單元；整篇都搞懂就進入第二階段「費曼學習（AI 提問、我答）」。';
      }
    } else if (!step3Done) {
      recommendedIdx = 3;
      primaryCmd = STEP_COMMANDS.quiz;
      guideReason = quizStarted
        ? '第 3 拍理解驗收進行中：直接在下方作答驗收題，答對即完成本單元三拍閉環。'
        : '第 2 拍費曼學習已通過！建議出 1 題綜合因果題做最後理解驗收。';
    } else {
      recommendedIdx = 4;
      primaryCmd = EXTRA_TOOLS[2];
      guideReason = parentUnit
        ? `此單元三拍閉環已完成，可回到母單元《${parentUnit.title}》繼續，或挑戰工程難題。`
        : '此單元三拍閉環已完成，可前進下一個單元，或挑戰一題陌生工程難題。';
    }

    const steps = [
      { num: 1 as const, short: '講解', def: STEP_COMMANDS.explain, done: step1Done },
      { num: 2 as const, short: '費曼', def: STEP_COMMANDS.feynman_check, done: step2Done },
      { num: 3 as const, short: '驗收', def: STEP_COMMANDS.quiz, done: step3Done },
    ];

    return {
      steps,
      recommendedIdx,
      primaryCmd,
      guideReason,
      step1Done,
      step2Done,
      step3Done,
      feynmanStarted,
      quizStarted,
      userAnswerTurns,
    };
  }, [concept, messages, parentUnit]);

  const handleSpawnSubunit = async (
    title: string,
    summary = '',
    reason = '',
    targetParentId?: string
  ) => {
    const parentId = targetParentId || concept?.id;
    if (!parentId || !title.trim() || spawning) return;
    setSpawning(true);
    setErrorMsg('');
    setSpawnError('');
    try {
      const res = await api.spawnSubunit(parentId, {
        title: title.trim(),
        summary: summary.trim(),
        reason: reason.trim(),
      });
      await onRefreshTopic();
      setSpawnModalOpen(false);
      setSpawnTitle('');
      setSpawnReason('');
      setSpawnError('');
      onSelectConcept?.(res.concept.id);
    } catch (err) {
      const detail = err instanceof Error ? err.message : '展開子單元失敗';
      if (spawnModalOpen) {
        setSpawnError(detail);
      } else {
        setErrorMsg(detail);
      }
    } finally {
      setSpawning(false);
    }
  };

  const handleDeleteSingleMessage = async (messageId: string) => {
    try {
      await api.deleteMessage(messageId);
      setMessages((prev) => prev.filter((m) => m.id !== messageId));
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : '刪除訊息失敗');
    }
  };

  const pinnedWidgets: SavedWidget[] = useMemo(() => {
    if (!concept) return [];
    return topic.widgets.filter((w) => w.pinned && w.concept_id === concept.id);
  }, [topic.widgets, concept]);

  useEffect(() => {
    setActiveWidgetIdx(0);
  }, [concept?.id, topic.id]);

  const auditByMsgId = useMemo(() => {
    const map: Record<string, AssessmentAudit> = {};
    for (const a of topic.recent_audits) {
      if (a.message_id) map[a.message_id] = a;
    }
    return map;
  }, [topic.recent_audits]);

  useEffect(() => {
    setAssessorPendingIds((prev) => {
      let changed = false;
      const next = { ...prev };
      for (const msgId of Object.keys(next)) {
        if (auditByMsgId[msgId]) {
          delete next[msgId];
          changed = true;
        }
      }
      return changed ? next : prev;
    });
  }, [auditByMsgId]);

  useEffect(() => {
    if (isTopicOverview) {
      messagesLoadedKeyRef.current = null;
      initialSnapUntilRef.current = 0;
      setMessages([]);
      setLoadingMessages(false);
      return;
    }

    let cancelled = false;
    const targetTopicId = topic.id;
    const targetConceptId = concept?.id ?? null;
    const targetKey = buildThreadKey(targetTopicId, targetConceptId);
    const seq = ++msgFetchSeqRef.current;

    messagesLoadedKeyRef.current = null;
    initialSnapUntilRef.current = 0;
    setLoadingMessages(true);
    setMessages([]);
    if (scrollContainerRef.current) {
      scrollContainerRef.current.scrollTop = 0;
    }

    api
      .listMessages(targetTopicId, targetConceptId)
      .then((res) => {
        if (
          cancelled ||
          activeThreadKeyRef.current !== targetKey ||
          msgFetchSeqRef.current !== seq
        ) {
          return;
        }
        const hasStream = Boolean(streamsByThreadRef.current[targetKey]);
        const onlyExplainArticle =
          !hasStream &&
          res.messages.length > 0 &&
          res.messages.length <= 2 &&
          res.messages.some((m) => m.role === 'mentor' && m.command === 'explain');
        const hasHistoryOrStream = res.messages.length > 0 || hasStream;
        pendingScrollActionRef.current = onlyExplainArticle
          ? 'instant_top'
          : hasHistoryOrStream
          ? 'instant_bottom'
          : 'instant_top';
        initialSnapUntilRef.current =
          hasHistoryOrStream && !onlyExplainArticle ? performance.now() + 450 : 0;
        messagesLoadedKeyRef.current = targetKey;
        setMessages(res.messages);
      })
      .catch(() => {
        // ignore
      })
      .finally(() => {
        if (!cancelled && activeThreadKeyRef.current === targetKey) {
          setLoadingMessages(false);
        }
      });

    // If backend already has an in-flight generation for this unit (e.g. after PWA reopen), re-attach smoothly
    if (!streamsByThreadRef.current[targetKey]) {
      api
        .getChatStatus(targetTopicId, targetConceptId)
        .then((st) => {
          if (cancelled || activeThreadKeyRef.current !== targetKey) return;
          if (st.status === 'running' && !streamsByThreadRef.current[targetKey]) {
            const cmd: MentorCommand = st.command || 'explain';
            if (targetConceptId) {
              setUnitTabByThread((prev) => ({
                ...prev,
                [targetKey]: cmd === 'explain' ? 'article' : 'chat',
              }));
            }
            const optimisticUser: ChatMessage = {
              id: `tmp_reattach_${Date.now()}`,
              topic_id: targetTopicId,
              concept_id: targetConceptId,
              role: 'user',
              command: cmd,
              strategy_tags: [],
              content: `[${cmd}]`,
              thoughts: '',
              closed_book: false,
              created_at: new Date().toISOString(),
            };
            setStreamsByThread((prev) => ({
              ...prev,
              [targetKey]: {
                threadKey: targetKey,
                topicId: targetTopicId,
                conceptId: targetConceptId,
                unitTitle: concept ? concept.title : topic.title,
                optimisticUser,
                knownMsgIds: [],
                streamText: st.partial_text || '',
                streamThoughts: '',
                command: cmd,
                reconnecting: true,
              },
            }));
            startRecovery(
              targetTopicId,
              targetConceptId,
              targetKey,
              concept ? concept.title : topic.title,
              cmd,
              {
                prevExplainUpdatedAt: st.explain_updated_at,
                prevLatestMentorId: st.mentor_message_id,
              }
            );
          }
        })
        .catch(() => {});
    }

    return () => {
      cancelled = true;
    };
  }, [topic.id, concept?.id, isTopicOverview]);

  const stopRecovery = (targetKey: string) => {
    const rec = recoveryRef.current[targetKey];
    if (rec) {
      rec.cancel();
      delete recoveryRef.current[targetKey];
    }
  };

  const clearThreadStreamByKey = (targetKey: string) => {
    setStreamsByThread((prev) => {
      if (!prev[targetKey]) return prev;
      const next = { ...prev };
      delete next[targetKey];
      return next;
    });
  };

  const reloadThreadMessages = async (
    targetTopicId: string,
    targetConceptId: string | null,
    targetKey: string
  ) => {
    if (activeThreadKeyRef.current !== targetKey) return;
    const seq = ++msgFetchSeqRef.current;
    try {
      const res = await api.listMessages(targetTopicId, targetConceptId);
      if (activeThreadKeyRef.current === targetKey && msgFetchSeqRef.current === seq) {
        messagesLoadedKeyRef.current = targetKey;
        setMessages(res.messages);
        setLoadingMessages(false);
      }
    } catch {
      // ignore
    }
  };

  const startRecovery = (
    targetTopicId: string,
    targetConceptId: string | null,
    targetKey: string,
    targetTitle: string,
    cmd: MentorCommand,
    baseline: {
      prevExplainUpdatedAt: string | null;
      prevLatestMentorId: string | null;
    }
  ) => {
    stopRecovery(targetKey);
    const startedAt = Date.now();
    const MAX_WAIT_MS = 6 * 60 * 1000;
    let cancelled = false;
    let inFlight = false;
    let idleStrikes = 0;

    setStreamsByThread((prev) => {
      const cur = prev[targetKey];
      if (!cur) return prev;
      return {
        ...prev,
        [targetKey]: { ...cur, reconnecting: true },
      };
    });

    const scheduleNext = (delayMs: number) => {
      if (cancelled) return;
      const entry = recoveryRef.current[targetKey];
      if (!entry) return;
      if (entry.timer !== null) window.clearTimeout(entry.timer);
      entry.timer = window.setTimeout(() => {
        if (!cancelled) void pollOnce();
      }, delayMs);
    };

    const pollOnce = async () => {
      if (cancelled || inFlight) return;
      inFlight = true;
      try {
        const st = await api.getChatStatus(targetTopicId, targetConceptId);
        if (cancelled) return;

        const dbExplainUpdated =
          Boolean(st.explain_updated_at) &&
          st.explain_updated_at !== baseline.prevExplainUpdatedAt;
        const dbMentorUpdated =
          Boolean(st.mentor_message_id) &&
          st.mentor_message_id !== baseline.prevLatestMentorId;

        if (st.status === 'running') {
          idleStrikes = 0;
          if (st.partial_text) {
            setStreamsByThread((prev) => {
              const cur = prev[targetKey];
              if (!cur) return prev;
              const nextText =
                st.partial_text.length >= cur.streamText.length ? st.partial_text : cur.streamText;
              return {
                ...prev,
                [targetKey]: { ...cur, streamText: nextText, reconnecting: true },
              };
            });
          }
          if (Date.now() - startedAt < MAX_WAIT_MS) {
            scheduleNext(2500);
          } else {
            stopRecovery(targetKey);
            clearThreadStreamByKey(targetKey);
            setErrorMsg('生成時間較長，稍後請重新開啟本單元查看結果', targetKey);
          }
          return;
        }

        if (st.status === 'done' || dbExplainUpdated || dbMentorUpdated) {
          stopRecovery(targetKey);
          clearThreadStreamByKey(targetKey);
          setErrorMsg('', targetKey);
          await onRefreshTopicRef.current().catch(() => {});
          await reloadThreadMessages(targetTopicId, targetConceptId, targetKey);
          if (activeThreadKeyRef.current === targetKey) {
            if (cmd === 'explain' || st.explain_saved) {
              onNotifyRef.current?.(
                st.obsidian_synced
                  ? '白話講解已固定保存並同步至 Shaodian'
                  : '白話講解已生成完成'
              );
            }
          } else {
            onNotifyRef.current?.(`《${targetTitle}》的導師回覆已完成`);
          }
          return;
        }

        if (st.status === 'error') {
          stopRecovery(targetKey);
          clearThreadStreamByKey(targetKey);
          setErrorMsg(st.error || '生成過程發生錯誤', targetKey);
          return;
        }

        // status === 'idle' and DB hasn't changed yet: re-check briefly before declaring failure
        idleStrikes += 1;
        if (idleStrikes < 2 && Date.now() - startedAt < 15000) {
          scheduleNext(2000);
        } else {
          stopRecovery(targetKey);
          clearThreadStreamByKey(targetKey);
          setErrorMsg('網路連線中斷，請確認網路後再試一次', targetKey);
        }
      } catch {
        // Still offline (e.g. phone waking from lock screen / switching cellular); keep waiting calmly
        if (!cancelled) {
          if (Date.now() - startedAt < MAX_WAIT_MS) {
            scheduleNext(3000);
          } else {
            stopRecovery(targetKey);
            clearThreadStreamByKey(targetKey);
            setErrorMsg('網路暫時中斷，恢復連線後重新開啟即可同步結果', targetKey);
          }
        }
      } finally {
        inFlight = false;
      }
    };

    recoveryRef.current[targetKey] = {
      timer: null,
      triggerNow: () => {
        if (!cancelled) void pollOnce();
      },
      cancel: () => {
        cancelled = true;
        const entry = recoveryRef.current[targetKey];
        if (entry && entry.timer !== null) {
          window.clearTimeout(entry.timer);
          entry.timer = null;
        }
      },
    };

    void pollOnce();
  };

  // Respond immediately to global SSE chat_turn_done or PWA foreground/online resume
  useEffect(() => {
    if (!chatSyncSignal || isTopicOverview) return;
    const targetTopicId = topic.id;
    const targetConceptId = concept?.id ?? null;
    const targetKey = buildThreadKey(targetTopicId, targetConceptId);

    // If recovery polling is active for this thread, trigger an immediate check
    const activeRec = recoveryRef.current[targetKey];
    if (activeRec) {
      activeRec.triggerNow();
      return;
    }

    // If a live SSE stream is currently active (not reconnecting), leave it untouched
    const curStream = streamsByThreadRef.current[targetKey];
    if (curStream && !curStream.reconnecting) return;

    // Otherwise sync messages & check if backend is running or just finished a generation
    void reloadThreadMessages(targetTopicId, targetConceptId, targetKey);
    api
      .getChatStatus(targetTopicId, targetConceptId)
      .then((st) => {
        if (activeThreadKeyRef.current !== targetKey) return;
        if (st.status === 'done' || st.has_explain_article) {
          setErrorMsg('', targetKey);
        } else if (st.status === 'running' && !streamsByThreadRef.current[targetKey]) {
          const cmd: MentorCommand = st.command || 'explain';
          if (targetConceptId) {
            setUnitTabByThread((prev) => ({
              ...prev,
              [targetKey]: cmd === 'explain' ? 'article' : 'chat',
            }));
          }
          const optimisticUser: ChatMessage = {
            id: `tmp_reattach_${Date.now()}`,
            topic_id: targetTopicId,
            concept_id: targetConceptId,
            role: 'user',
            command: cmd,
            strategy_tags: [],
            content: `[${cmd}]`,
            thoughts: '',
            closed_book: false,
            created_at: new Date().toISOString(),
          };
          setStreamsByThread((prev) => ({
            ...prev,
            [targetKey]: {
              threadKey: targetKey,
              topicId: targetTopicId,
              conceptId: targetConceptId,
              unitTitle: concept ? concept.title : topic.title,
              optimisticUser,
              knownMsgIds: [],
              streamText: st.partial_text || '',
              streamThoughts: '',
              command: cmd,
              reconnecting: true,
            },
          }));
          startRecovery(
            targetTopicId,
            targetConceptId,
            targetKey,
            concept ? concept.title : topic.title,
            cmd,
            {
              prevExplainUpdatedAt: st.explain_updated_at,
              prevLatestMentorId: st.mentor_message_id,
            }
          );
        }
      })
      .catch(() => {});
  }, [chatSyncSignal?.seq]);

  // Clear stale error automatically once the fixed explain article arrives in state
  useEffect(() => {
    if (fixedExplainArticle && errorByThread[currentThreadKey]) {
      setErrorMsg('', currentThreadKey);
    }
  }, [fixedExplainArticle, currentThreadKey]);

  // Synchronous pre-paint jump (0ms, zero scroll animation when switching units or sending a turn)
  useLayoutEffect(() => {
    const el = scrollContainerRef.current;
    const action = pendingScrollActionRef.current;
    if (!el || !action) return;
    pendingScrollActionRef.current = null;
    if (action === 'instant_bottom') {
      el.scrollTop = el.scrollHeight;
    } else if (action === 'instant_top') {
      el.scrollTop = 0;
    }
  }, [displayedMessages]);

  // Keep bottom anchored instantly if async diagrams (e.g. Mermaid) expand right after opening a unit
  useEffect(() => {
    const container = scrollContainerRef.current;
    const inner = contentInnerRef.current;
    if (!container || !inner || typeof ResizeObserver === 'undefined') return;

    const cancelSnap = () => {
      initialSnapUntilRef.current = 0;
    };
    container.addEventListener('wheel', cancelSnap, { passive: true });
    container.addEventListener('touchmove', cancelSnap, { passive: true });

    const ro = new ResizeObserver(() => {
      if (initialSnapUntilRef.current > performance.now()) {
        container.scrollTop = container.scrollHeight;
      }
    });
    ro.observe(inner);

    return () => {
      ro.disconnect();
      container.removeEventListener('wheel', cancelSnap);
      container.removeEventListener('touchmove', cancelSnap);
    };
  }, [isTopicOverview]);

  // Follow active streaming output instantly without smooth-scroll lag (unless user scrolled up to read)
  useLayoutEffect(() => {
    if (!streamText) return;
    const el = scrollContainerRef.current;
    if (!el) return;
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    if (distFromBottom < 180) {
      el.scrollTop = el.scrollHeight;
    }
  }, [streamText]);

  const sendTurn = async (
    cmd: MentorCommand,
    text: string,
    opts?: { closedBookOverride?: boolean; capstoneIdxOverride?: number | null }
  ) => {
    const targetTopicId = topic.id;
    const targetConceptId = concept?.id ?? null;
    const targetKey = buildThreadKey(targetTopicId, targetConceptId);
    const targetTitle = concept ? concept.title : topic.title;

    if (streamsByThreadRef.current[targetKey]) return;

    const isClosed = opts?.closedBookOverride ?? closedBook;
    const capIdx =
      opts?.capstoneIdxOverride !== undefined ? opts.capstoneIdxOverride : capstoneIndex;

    if (opts?.closedBookOverride !== undefined && opts.closedBookOverride !== closedBook) {
      onToggleClosedBook(opts.closedBookOverride);
    }

    const knownMsgIds =
      messagesLoadedKeyRef.current === targetKey ? messages.map((m) => m.id) : [];
    const prevExplainUpdatedAt = concept?.explain_updated_at || null;
    const prevLatestMentorId =
      messagesLoadedKeyRef.current === targetKey
        ? ([...messages].reverse().find((m) => m.role === 'mentor')?.id ?? null)
        : null;

    stopRecovery(targetKey);

    const optimisticUser: ChatMessage = {
      id: `tmp_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
      topic_id: targetTopicId,
      concept_id: targetConceptId,
      role: 'user',
      command: cmd,
      strategy_tags: [],
      content: text.trim() || `[${cmd}]`,
      thoughts: '',
      closed_book: isClosed,
      created_at: new Date().toISOString(),
    };

    setErrorMsg('', targetKey);
    setCmdByThread((prev) => ({ ...prev, [targetKey]: cmd }));
    if (targetConceptId) {
      setUnitTabByThread((prev) => ({
        ...prev,
        [targetKey]: cmd === 'explain' ? 'article' : 'chat',
      }));
    }
    setInput('', targetKey);
    pendingScrollActionRef.current = cmd === 'explain' ? 'instant_top' : 'instant_bottom';

    setStreamsByThread((prev) => ({
      ...prev,
      [targetKey]: {
        threadKey: targetKey,
        topicId: targetTopicId,
        conceptId: targetConceptId,
        unitTitle: targetTitle,
        optimisticUser,
        knownMsgIds,
        streamText: '',
        streamThoughts: '',
        command: cmd,
      },
    }));

    const ctrl = new AbortController();
    abortMapRef.current[targetKey] = ctrl;

    const clearThreadStream = () => {
      setStreamsByThread((prev) => {
        if (!prev[targetKey]) return prev;
        const next = { ...prev };
        delete next[targetKey];
        return next;
      });
    };

    try {
      await api.streamChat(
        {
          topic_id: targetTopicId,
          concept_id: targetConceptId,
          command: cmd,
          message: text,
          closed_book: isClosed,
          capstone_index: capIdx,
        },
        {
          onTextDelta: (delta) =>
            setStreamsByThread((prev) => {
              const cur = prev[targetKey];
              if (!cur) return prev;
              return {
                ...prev,
                [targetKey]: { ...cur, streamText: cur.streamText + delta },
              };
            }),
          onThoughtDelta: (delta) =>
            setStreamsByThread((prev) => {
              const cur = prev[targetKey];
              if (!cur) return prev;
              return {
                ...prev,
                [targetKey]: { ...cur, streamThoughts: cur.streamThoughts + delta },
              };
            }),
          onDone: async (data) => {
            clearThreadStream();
            if (data.assessor_pending) {
              setAssessorPendingIds((prev) => ({
                ...prev,
                [data.mentor_message.id]: true,
              }));
            }

            if (activeThreadKeyRef.current === targetKey) {
              if (data.explain_saved && data.obsidian_synced) {
                onNotify?.('白話講解已固定保存並即時同步至 Shaodian');
              }
              const seq = ++msgFetchSeqRef.current;
              if (messagesLoadedKeyRef.current === targetKey) {
                setMessages((prev) =>
                  mergeMessagesById(prev, [data.user_message, data.mentor_message])
                );
              } else {
                try {
                  const res = await api.listMessages(targetTopicId, targetConceptId);
                  if (
                    activeThreadKeyRef.current === targetKey &&
                    msgFetchSeqRef.current === seq
                  ) {
                    messagesLoadedKeyRef.current = targetKey;
                    setMessages(res.messages);
                    setLoadingMessages(false);
                  }
                } catch {
                  // ignore
                }
              }
            } else {
              onNotify?.(`《${targetTitle}》的導師回覆已完成`);
            }

            await onRefreshTopic();
          },
          onError: (detail) => {
            clearThreadStream();
            setErrorMsg(detail, targetKey);
          },
        },
        ctrl.signal
      );
    } catch (err) {
      if ((err as Error).name === 'AbortError') {
        stopRecovery(targetKey);
        clearThreadStream();
      } else {
        // Mobile PWA / cellular disconnect while backend is still generating or already finished:
        // silently switch to resilient status recovery instead of flashing a false error!
        startRecovery(targetTopicId, targetConceptId, targetKey, targetTitle, cmd, {
          prevExplainUpdatedAt,
          prevLatestMentorId,
        });
      }
    } finally {
      if (abortMapRef.current[targetKey] === ctrl) {
        delete abortMapRef.current[targetKey];
      }
    }
  };

  useEffect(() => {
    if (pendingTrigger && !streaming) {
      const trig = pendingTrigger;
      onConsumedTrigger?.();
      sendTurn(trig.command, trig.message, {
        closedBookOverride: trig.closedBook,
        capstoneIdxOverride: trig.capstoneIndex,
      });
    }
  }, [pendingTrigger, streaming]);

  const handleStopStream = () => {
    const targetTopicId = topic.id;
    const targetConceptId = concept?.id ?? null;
    const targetKey = currentThreadKey;
    stopRecovery(targetKey);
    abortMapRef.current[targetKey]?.abort();
    delete abortMapRef.current[targetKey];
    setStreamsByThread((prev) => {
      if (!prev[targetKey]) return prev;
      const next = { ...prev };
      delete next[targetKey];
      return next;
    });
    const seq = ++msgFetchSeqRef.current;
    api
      .listMessages(targetTopicId, targetConceptId)
      .then((res) => {
        if (activeThreadKeyRef.current === targetKey && msgFetchSeqRef.current === seq) {
          messagesLoadedKeyRef.current = targetKey;
          setMessages(res.messages);
        }
      })
      .catch(() => {});
  };

  const handleClear = async () => {
    if (!confirm('確定要清空目前概念的對話視窗？（不會刪除 SQLite 知識庫、分數與費曼筆記）')) return;
    const targetKey = currentThreadKey;
    stopRecovery(targetKey);
    abortMapRef.current[targetKey]?.abort();
    delete abortMapRef.current[targetKey];
    setStreamsByThread((prev) => {
      if (!prev[targetKey]) return prev;
      const next = { ...prev };
      delete next[targetKey];
      return next;
    });
    ++msgFetchSeqRef.current;
    await api.clearMessages(topic.id, concept?.id ?? null);
    if (activeThreadKeyRef.current === targetKey) {
      setMessages([]);
    }
  };

  const handlePinInlineWidget = async (title: string, html: string) => {
    await api.pinWidget({
      topic_id: topic.id,
      concept_id: concept?.id ?? null,
      title,
      html_content: html,
      source: 'ai_generated',
    });
    await onRefreshTopic();
  };

  const handleVeto = async (auditId: string) => {
    await api.vetoAudit(auditId);
    await onRefreshTopic();
  };

  // ---------------- Voice Input ----------------
  const startVoice = async () => {
    const recThreadKey = currentThreadKey;
    setErrorMsg('', recThreadKey);
    const mode = meta.settings.voice_mode;
    const useWhisper =
      (mode === 'whisper' || (mode === 'auto' && meta.whisper_available)) &&
      typeof navigator !== 'undefined' &&
      !!navigator.mediaDevices?.getUserMedia;

    if (useWhisper) {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
        const rec = new MediaRecorder(stream);
        chunksRef.current = [];
        rec.ondataavailable = (ev) => {
          if (ev.data.size > 0) chunksRef.current.push(ev.data);
        };
        rec.onstop = async () => {
          stream.getTracks().forEach((t) => t.stop());
          const blob = new Blob(chunksRef.current, { type: rec.mimeType || 'audio/webm' });
          setTranscribing(true);
          try {
            const res = await api.transcribeAudio(blob, 'voice.webm');
            if (res.text) {
              setInput((prev) => (prev ? `${prev} ${res.text}` : res.text), recThreadKey);
            }
          } catch (err) {
            setErrorMsg(
              err instanceof Error ? err.message : 'Whisper 語音轉錄失敗',
              recThreadKey
            );
          } finally {
            setTranscribing(false);
          }
        };
        mediaRecRef.current = rec;
        rec.start();
        setRecording(true);
        return;
      } catch (err) {
        if (mode === 'whisper') {
          setErrorMsg(
            err instanceof Error ? `麥克風權限失敗：${err.message}` : '無法開啟麥克風',
            recThreadKey
          );
          return;
        }
      }
    }

    const SpeechRec =
      (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition;
    if (!SpeechRec) {
      setErrorMsg(
        '目前瀏覽器不支援語音輸入，請確認已透過 HTTPS 連線或改用 Chrome/Safari。',
        recThreadKey
      );
      return;
    }
    const sr = new SpeechRec();
    sr.lang = 'zh-TW';
    sr.interimResults = false;
    sr.continuous = false;
    sr.onresult = (ev: any) => {
      const transcript = ev.results?.[0]?.[0]?.transcript || '';
      if (transcript) {
        setInput((prev) => (prev ? `${prev} ${transcript}` : transcript), recThreadKey);
      }
    };
    sr.onerror = (ev: any) => setErrorMsg(`語音辨識錯誤：${ev.error}`, recThreadKey);
    sr.onend = () => setRecording(false);
    speechRecRef.current = sr;
    sr.start();
    setRecording(true);
  };

  const stopVoice = () => {
    setRecording(false);
    if (mediaRecRef.current && mediaRecRef.current.state !== 'inactive') {
      mediaRecRef.current.stop();
      mediaRecRef.current = null;
    }
    if (speechRecRef.current) {
      try {
        speechRecRef.current.stop();
      } catch {
        // ignore
      }
      speechRecRef.current = null;
    }
  };

  if (isTopicOverview) {
    return (
      <TopicOverview
        topic={topic}
        onSelectConcept={(cid) => onSelectConcept?.(cid)}
        onOpenSubunitsInspector={onOpenSubunitsInspector}
        onOpenCapstoneOverview={onOpenCapstoneOverview}
        onRefreshTopic={onRefreshTopic}
        onNotify={onNotify}
        backgroundStreams={backgroundStreams}
      />
    );
  }

  return (
    <div className="h-full flex flex-col min-h-0" style={{ background: 'var(--bg-canvas)' }}>
      {/* Minimal Notion Sub-Toolbar: 3-Step Unit Loop + Subunit & Tools */}
      <div
        className="px-3 sm:px-5 py-1.5 border-b flex items-center justify-between gap-2 shrink-0"
        style={{ borderColor: 'var(--border-subtle)', background: 'var(--bg-canvas)' }}
      >
        {/* Left: Uniform 3-Step Loop */}
        <div className="flex items-center gap-0.5 overflow-x-auto min-w-0 py-0.5">
          {capstoneIndex !== null && !concept ? (
            <span
              className="text-[12.5px] font-medium px-1.5"
              style={{ color: 'var(--accent-emerald)' }}
            >
              閉卷通關口試 · Q{capstoneIndex + 1}
            </span>
          ) : (
            journey.steps.map((step, idx) => {
              const isRec = capstoneIndex === null && journey.recommendedIdx === step.num;
              const pillColor = isRec
                ? 'var(--text-primary)'
                : step.done
                ? 'var(--text-secondary)'
                : 'var(--text-muted)';

              return (
                <React.Fragment key={step.num}>
                  <button
                    disabled={streaming}
                    onClick={() =>
                      sendTurn(step.def.cmd, input.trim() || step.def.defaultMsg)
                    }
                    title={step.def.shortDesc}
                    className="inline-flex items-center gap-1.5 px-2 py-1 rounded-[6px] text-[12.5px] whitespace-nowrap cursor-pointer transition-colors hover:bg-[var(--bg-hover)] disabled:opacity-50"
                    style={{
                      background: activeCommand === step.def.cmd ? 'var(--bg-active)' : 'transparent',
                      color: pillColor,
                      fontWeight: isRec ? 600 : 400,
                    }}
                  >
                    <span
                      className="w-4 h-4 rounded-full text-[10px] font-mono-tech font-semibold inline-flex items-center justify-center shrink-0"
                      style={{
                        background: step.done
                          ? 'var(--tag-green-bg)'
                          : isRec
                          ? 'var(--tag-blue-bg)'
                          : 'transparent',
                        color: step.done
                          ? 'var(--accent-emerald)'
                          : isRec
                          ? 'var(--accent-cyan)'
                          : 'var(--text-muted)',
                      }}
                    >
                      {step.done ? <Check size={10} strokeWidth={2.8} /> : step.num}
                    </span>
                    <span className="sm:hidden">{step.short}</span>
                    <span className="hidden sm:inline">{step.def.label}</span>
                  </button>
                  {idx < journey.steps.length - 1 && (
                    <ChevronRight size={12} className="shrink-0 opacity-35" style={{ color: 'var(--text-muted)' }} />
                  )}
                </React.Fragment>
              );
            })
          )}
        </div>

        {/* Right: Background Stream Indicator, Subunit, Tools Menu */}
        <div className="flex items-center gap-1 shrink-0">
          {backgroundStreams.length > 0 && (
            <button
              type="button"
              onClick={() => {
                const bg = backgroundStreams[0];
                if (onSelectConcept) {
                  onSelectConcept(bg.conceptId);
                }
              }}
              className="notion-ghost-btn px-2 py-1 text-[12px] max-w-[180px]"
              style={{ color: 'var(--accent-cyan)' }}
              title={`《${backgroundStreams[0].unitTitle}》正在背景生成回覆（點擊切回該單元）`}
            >
              <Loader2 size={11.5} className="animate-spin shrink-0" />
              <span className="truncate">
                背景回覆中
                {backgroundStreams.length > 1
                  ? ` (${backgroundStreams.length})`
                  : `：${backgroundStreams[0].unitTitle}`}
              </span>
            </button>
          )}

          {concept && (
            <button
              type="button"
              disabled={streaming}
              onClick={() => openSpawnModal()}
              aria-label="展開新子單元"
              title="對不懂的觀念遞迴拆出新子單元（先反白文章內專有名詞可自動帶入）"
              className="notion-ghost-btn px-2 py-1 text-[12.5px] disabled:opacity-50"
            >
              <GitBranch size={13} style={{ color: 'var(--accent-violet)' }} />
              <span className="hidden md:inline">展開子單元</span>
            </button>
          )}

          <div ref={toolsMenuRef} className="relative shrink-0">
            <button
              type="button"
              disabled={streaming}
              onClick={() => setToolsMenuOpen((v) => !v)}
              aria-label="開啟進階工具選單"
              aria-expanded={toolsMenuOpen}
              data-active={toolsMenuOpen ? 'true' : 'false'}
              className="notion-ghost-btn px-2 py-1 text-[12.5px] disabled:opacity-50"
            >
              <SlidersHorizontal size={13} />
              <span className="hidden lg:inline">指令</span>
              <ChevronDown size={12} />
            </button>

            {toolsMenuOpen && (
              <div className="notion-popover absolute right-0 mt-1.5 w-68 p-1.5 z-40 space-y-0.5">
                <div
                  className="px-2.5 py-1 text-[11px] font-medium"
                  style={{ color: 'var(--text-muted)' }}
                >
                  進階教學指令
                </div>
                {EXTRA_TOOLS.map((tool) => (
                  <button
                    key={tool.cmd}
                    type="button"
                    disabled={streaming}
                    onClick={() => {
                      setToolsMenuOpen(false);
                      sendTurn(tool.cmd, input.trim() || tool.defaultMsg);
                    }}
                    className="w-full text-left px-2.5 py-1.5 rounded-[6px] flex items-start gap-2.5 cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                    style={{
                      background: activeCommand === tool.cmd ? 'var(--bg-active)' : undefined,
                      color: 'var(--text-primary)',
                    }}
                  >
                    <span className="mt-0.5 shrink-0" style={{ color: 'var(--text-secondary)' }}>
                      {tool.icon}
                    </span>
                    <div className="min-w-0">
                      <div className="text-[12.5px] font-medium">{tool.label}</div>
                      <div className="text-[11px] leading-snug" style={{ color: 'var(--text-muted)' }}>
                        {tool.shortDesc}
                      </div>
                    </div>
                  </button>
                ))}
                <div className="my-1 border-t" style={{ borderColor: 'var(--border-subtle)' }} />
                <button
                  type="button"
                  onClick={() => {
                    setToolsMenuOpen(false);
                    handleClear();
                  }}
                  className="w-full text-left px-2.5 py-1.5 rounded-[6px] flex items-center gap-2.5 cursor-pointer transition-colors hover:bg-[var(--bg-hover)] text-[12.5px]"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  <Trash2 size={13} />
                  <span>清空對話視窗</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Notion Document Stream Canvas */}
      <div ref={scrollContainerRef} className="flex-1 overflow-y-auto px-4 sm:px-8 py-6">
        <div ref={contentInnerRef} className="max-w-3xl mx-auto space-y-6">
          {/* Clean Notion Page Header Block (Title + Summary only, zero tag clutter) */}
          <div className="space-y-2 pb-4 border-b" style={{ borderColor: 'var(--border-subtle)' }}>
            <h1
              className="text-[22px] sm:text-[26px] font-semibold tracking-tight leading-snug"
              style={{ color: 'var(--text-primary)' }}
            >
              {capstoneIndex !== null
                ? `閉卷口試總檢核 Q${capstoneIndex + 1}`
                : concept
                ? concept.title
                : topic.title}
            </h1>

            {capstoneIndex !== null && topic.capstone_questions[capstoneIndex] ? (
              <div className="notion-callout p-3.5 text-[13.5px] flex items-start justify-between gap-3">
                <span style={{ color: 'var(--text-primary)' }}>
                  {topic.capstone_questions[capstoneIndex].question}
                </span>
                <button
                  onClick={() => onSelectCapstoneIndex(null)}
                  className="text-[12px] underline shrink-0 cursor-pointer"
                  style={{ color: 'var(--text-muted)' }}
                >
                  結束口試
                </button>
              </div>
            ) : (
              !closedBook &&
              (concept?.summary || (!concept && topic.description)) && (
                <p className="text-[14px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {concept ? concept.summary : topic.description}
                </p>
              )
            )}

            {concept && (researchActive || unitSources.job?.status === 'specifying') && (
              <div
                className="flex items-center gap-1.5 text-[12px] pt-0.5"
                style={{ color: 'var(--text-muted)' }}
              >
                <Loader2 size={12} className="animate-spin shrink-0" />
                <span>
                  {unitSources.job?.status === 'specifying'
                    ? '正在自動定義單元規格...'
                    : RESEARCH_STATUS_LABEL[unitSources.job?.status || ''] || '正在搜尋本單元來源...'}
                </span>
              </div>
            )}
          </div>

          {/* Pinned Interactive Lab Toggle Block (Hidden during Closed-Book) */}
          {!closedBook && pinnedWidgets.length > 0 && (
            <div className="notion-callout overflow-hidden">
              <div
                className="px-3.5 py-2.5 flex items-center justify-between gap-2 cursor-pointer transition-colors hover:bg-[var(--bg-hover)]"
                onClick={() => setShowWidgetsDock((v) => !v)}
              >
                <div className="flex items-center gap-2 text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                  <Zap size={14} style={{ color: 'var(--accent-amber)' }} />
                  <span>互動硬體實驗台 ({pinnedWidgets.length})</span>
                  <span className="text-[12px] hidden sm:inline" style={{ color: 'var(--text-muted)' }}>
                    — 可親手操作狀態並向導師解釋因果
                  </span>
                </div>
                <span style={{ color: 'var(--text-muted)' }}>
                  {showWidgetsDock ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                </span>
              </div>

              {showWidgetsDock && (
                <div className="px-3.5 pb-3.5 pt-1 border-t" style={{ borderColor: 'var(--border-subtle)' }}>
                  {pinnedWidgets.length > 1 && (
                    <div className="flex flex-wrap gap-1 my-2">
                      {pinnedWidgets.map((w, idx) => (
                        <button
                          key={w.id}
                          onClick={() => setActiveWidgetIdx(idx)}
                          data-active={activeWidgetIdx === idx ? 'true' : 'false'}
                          className="notion-ghost-btn px-2.5 py-1 text-[12px]"
                        >
                          {w.title}
                        </button>
                      ))}
                    </div>
                  )}
                  {pinnedWidgets[activeWidgetIdx] && (
                    <SandboxedWidget
                      title={pinnedWidgets[activeWidgetIdx].title}
                      description={pinnedWidgets[activeWidgetIdx].description}
                      htmlContent={pinnedWidgets[activeWidgetIdx].html_content}
                      theme={theme}
                      source={pinnedWidgets[activeWidgetIdx].source}
                      isPinned={true}
                      defaultHeight={390}
                    />
                  )}
                </div>
              )}
            </div>
          )}

          {/* Notion Unit Mode Switcher: Fixed Explain Article vs Feynman Dialogue */}
          {concept && capstoneIndex === null && (
            <div
              className="flex items-center justify-between gap-2 border-b -mt-2"
              style={{ borderColor: 'var(--border-subtle)' }}
            >
              <div className="flex items-center gap-1 -mb-px overflow-x-auto">
                <button
                  type="button"
                  onClick={() => setActiveUnitTab('article')}
                  className="px-3 py-2 text-[13px] font-medium inline-flex items-center gap-1.5 border-b-2 transition-colors cursor-pointer whitespace-nowrap"
                  style={{
                    borderColor:
                      activeUnitTab === 'article' ? 'var(--accent-primary)' : 'transparent',
                    color:
                      activeUnitTab === 'article'
                        ? 'var(--text-primary)'
                        : 'var(--text-muted)',
                  }}
                >
                  {isStreamingExplain ? (
                    <Loader2 size={13.5} className="animate-spin" style={{ color: 'var(--accent-cyan)' }} />
                  ) : (
                    <FileText size={13.5} />
                  )}
                  <span>白話講義</span>
                </button>

                <button
                  type="button"
                  onClick={() => setActiveUnitTab('chat')}
                  className="px-3 py-2 text-[13px] font-medium inline-flex items-center gap-1.5 border-b-2 transition-colors cursor-pointer whitespace-nowrap"
                  style={{
                    borderColor:
                      activeUnitTab === 'chat' ? 'var(--accent-primary)' : 'transparent',
                    color:
                      activeUnitTab === 'chat'
                        ? 'var(--text-primary)'
                        : 'var(--text-muted)',
                  }}
                >
                  <MessageSquare size={13.5} />
                  <span>費曼學習與對話</span>
                </button>
              </div>

              {obsidianLinks?.enabled && (
                <div className="flex items-center gap-0.5 pb-1 shrink-0">
                  <button
                    type="button"
                    onClick={handleSyncUnitObsidian}
                    disabled={syncingObsidian}
                    className="notion-ghost-btn p-1.5 disabled:opacity-60"
                    title="從 Shaodian 同步最新筆記"
                    aria-label="從 Shaodian 同步最新筆記"
                  >
                    <RefreshCw size={12.5} className={syncingObsidian ? 'animate-spin' : ''} />
                  </button>
                  <a
                    href={
                      activeUnitTab === 'article'
                        ? obsidianLinks.explain_url
                        : obsidianLinks.feynman_url
                    }
                    target="_blank"
                    rel="noopener noreferrer"
                    className="notion-ghost-btn px-2 py-1 text-[12px] inline-flex items-center gap-1"
                    style={{ color: 'var(--text-secondary)' }}
                    title={`在 Shaodian 開啟：${obsidianLinks.note_path}`}
                  >
                    <ExternalLink size={12} />
                    <span>Shaodian</span>
                  </a>
                </div>
              )}
            </div>
          )}

          {/* TAB 1: Fixed Obsidian-Synced Explain Article View */}
          {concept && capstoneIndex === null && activeUnitTab === 'article' && (
            <div
              className="space-y-5"
              onMouseUp={handleArticleMouseUp}
              onMouseDown={() => {
                if (selectionPopup) setSelectionPopup(null);
              }}
            >
              {closedBook ? (
                <div
                  className="rounded-[10px] p-5 border space-y-2.5"
                  style={{
                    background: 'var(--tag-red-bg)',
                    borderColor: 'rgba(255, 115, 105, 0.25)',
                  }}
                >
                  <div
                    className="text-[13.5px] font-semibold flex items-center gap-2"
                    style={{ color: 'var(--accent-coral)' }}
                  >
                    <EyeOff size={15} /> 閉卷模式啟動中，白話講義已暫時遮罩
                  </div>
                  <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    請切到「費曼學習與對話」純靠主動回想作答，或解除閉卷模式後再檢視白話講義。
                  </p>
                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="button"
                      onClick={() => setActiveUnitTab('chat')}
                      className="notion-primary-btn px-3 py-1.5 text-[12.5px]"
                    >
                      <MessageSquare size={13} /> 切換至費曼對話
                    </button>
                    <button
                      type="button"
                      onClick={() => onToggleClosedBook(false)}
                      className="notion-outline-btn px-3 py-1.5 text-[12.5px]"
                    >
                      解除閉卷模式
                    </button>
                  </div>
                </div>
              ) : isStreamingExplain ? (
                <div className="space-y-3">
                  <div
                    className="px-3.5 py-2.5 rounded-[8px] border flex items-center justify-between gap-2"
                    style={{
                      background: 'var(--bg-sidebar)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <div className="flex items-center gap-2 text-[12.5px]">
                      <Loader2 size={13.5} className="animate-spin" style={{ color: 'var(--accent-cyan)' }} />
                      <span style={{ color: 'var(--text-primary)' }}>
                        {currentStream?.reconnecting
                          ? '連線曾短暫中斷，後端仍在背景撰寫白話講解，完成後將自動顯示...'
                          : '正在撰寫 15 分鐘白話講解，完成後將自動固定並同步寫入 Shaodian 筆記...'}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={handleStopStream}
                      className="notion-outline-btn px-2 py-0.5 text-[11.5px] shrink-0"
                      style={{ color: 'var(--accent-coral)' }}
                    >
                      <Square size={10} /> 停止
                    </button>
                  </div>
                  {streamText ? (
                    <RichMarkdown
                      content={streamText}
                      theme={theme}
                      citations={citationMap}
                      onCite={handleCite}
                    />
                  ) : (
                    <div className="text-[13px] animate-pulse py-4" style={{ color: 'var(--text-muted)' }}>
                      正在融合本單元來源筆記本與專業知識，建構模組化骨幹文章...
                    </div>
                  )}
                </div>
              ) : fixedExplainArticle ? (
                <>
                  {/* Subtle single-line article meta (no box, no pills) */}
                  <div
                    className="flex items-center justify-between gap-2 text-[12px]"
                    style={{ color: 'var(--text-muted)' }}
                  >
                    <span className="truncate">
                      約 {fixedArticleReadMins} 分鐘閱讀
                      {concept.explain_updated_at
                        ? ` · 更新於 ${concept.explain_updated_at.slice(0, 16).replace('T', ' ')}`
                        : ''}
                    </span>

                    <button
                      type="button"
                      disabled={streaming}
                      onClick={() => {
                        if (
                          confirm(
                            '確定重新生成此單元的白話講解？（會覆蓋目前的白話講解區，但完整保留你在 Shaodian 或右側欄寫的所有費曼白話筆記）'
                          )
                        ) {
                          sendTurn(STEP_COMMANDS.explain.cmd, STEP_COMMANDS.explain.defaultMsg);
                        }
                      }}
                      className="notion-ghost-btn px-2 py-0.5 text-[12px] shrink-0 disabled:opacity-50"
                      title="重新生成 15 分鐘白話講解（保留所有費曼筆記）"
                    >
                      <Sparkles size={11.5} /> 重新生成
                    </button>
                  </div>

                  {/* Fixed Article Markdown Body */}
                  <RichMarkdown
                    content={fixedExplainArticle}
                    theme={theme}
                    onPinInlineWidget={handlePinInlineWidget}
                    citations={citationMap}
                    onCite={handleCite}
                  />

                  {/* Post-Reading Two-Branch Card */}
                  <div
                    className="rounded-[10px] p-4 sm:p-5 border space-y-3"
                    style={{
                      background: 'var(--bg-sidebar)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <div className="flex items-center justify-between gap-2 flex-wrap">
                      <span className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                        讀完講義後，選擇下一步
                      </span>
                      <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                        閱讀中途反白名詞也能直接開子單元
                      </span>
                    </div>

                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                      <div
                        className="rounded-[8px] p-3.5 border flex flex-col justify-between gap-3"
                        style={{
                          background: 'var(--bg-elevated)',
                          borderColor: 'var(--border-subtle)',
                        }}
                      >
                        <div className="space-y-1">
                          <div
                            className="text-[13px] font-semibold flex items-center gap-1.5"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            <GitBranch size={13.5} style={{ color: 'var(--accent-violet)' }} /> 有不懂的概念
                          </div>
                          <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                            開出獨立子學習單元，自動搜尋來源並遞迴深學，學完再回來接續。
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => openSpawnModal('', '')}
                          className="notion-outline-btn px-3 py-1.5 text-[12.5px] justify-center"
                        >
                          開出子學習單元
                        </button>
                      </div>

                      <div
                        className="rounded-[8px] p-3.5 border flex flex-col justify-between gap-3"
                        style={{
                          background: 'var(--bg-elevated)',
                          borderColor: 'var(--border-subtle)',
                        }}
                      >
                        <div className="space-y-1">
                          <div
                            className="text-[13px] font-semibold flex items-center gap-1.5"
                            style={{ color: 'var(--text-primary)' }}
                          >
                            <MessageSquare size={13.5} style={{ color: 'var(--accent-cyan)' }} /> 整篇都搞懂了
                          </div>
                          <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                            {journey.feynmanStarted
                              ? '切回費曼學習對話，繼續由 AI 依講義骨幹提問檢驗。'
                              : '進入第二階段「費曼學習」：由 AI 依講義骨幹主動提問、你用白話作答。'}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => {
                            if (journey.feynmanStarted) {
                              setActiveUnitTab('chat');
                            } else {
                              sendTurn(
                                STEP_COMMANDS.feynman_check.cmd,
                                STEP_COMMANDS.feynman_check.defaultMsg
                              );
                            }
                          }}
                          className="notion-primary-btn px-3 py-1.5 text-[12.5px] justify-center"
                        >
                          {journey.feynmanStarted
                            ? '繼續費曼學習對話'
                            : '開始第二階段費曼學習'}
                        </button>
                      </div>
                    </div>
                  </div>
                </>
              ) : (
                <div className="notion-callout p-5 space-y-3.5">
                  <p className="text-[13.5px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                    整合本單元來源與核心架構，生成一篇約 15 分鐘閱讀份量的模組化白話講義，完成後固定保存並同步至 Shaodian。
                  </p>

                  <button
                    type="button"
                    disabled={streaming}
                    onClick={() =>
                      sendTurn(STEP_COMMANDS.explain.cmd, STEP_COMMANDS.explain.defaultMsg)
                    }
                    className="notion-primary-btn px-4 py-2 text-[13px]"
                  >
                    <Play size={13} /> 開始生成 15 分鐘白話講解
                  </button>
                </div>
              )}

              {errorMsg && (
                <div
                  className="rounded-[8px] px-3.5 py-2.5 text-[12.5px]"
                  style={{
                    background: 'var(--tag-red-bg)',
                    color: 'var(--accent-coral)',
                  }}
                >
                  {errorMsg}
                </div>
              )}
            </div>
          )}

          {/* TAB 2 (or Capstone Mode): Conversation Thread */}
          {(!concept || capstoneIndex !== null || activeUnitTab === 'chat') && (
          <>
          {/* Empty State Callout */}
          {chatViewMessages.length === 0 && !streaming && !loadingMessages && (
            <div className="notion-callout p-4 sm:p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div className="space-y-1">
                <div className="text-[13px] font-medium" style={{ color: 'var(--text-primary)' }}>
                  建議下一步
                </div>
                <p className="text-[13.5px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                  {journey.guideReason}
                </p>
              </div>

              <button
                type="button"
                disabled={streaming}
                onClick={() =>
                  sendTurn(journey.primaryCmd.cmd, journey.primaryCmd.defaultMsg, {
                    closedBookOverride: journey.primaryCmd.autoClosedBook ? true : undefined,
                  })
                }
                className="notion-primary-btn px-4 py-2 text-[13px] whitespace-nowrap shrink-0"
              >
                <Play size={13} /> 開始{journey.primaryCmd.label}
              </button>
            </div>
          )}

          {/* Notion Document-Style Conversation Thread */}
          <div
            className="space-y-6"
            onMouseUp={handleArticleMouseUp}
            onMouseDown={() => {
              if (selectionPopup) setSelectionPopup(null);
            }}
          >
            {chatViewMessages.map((m) => {
              const audit = auditByMsgId[m.id];
              const isPendingAudit = Boolean(assessorPendingIds[m.id]) && !audit;

              if (m.role === 'user') {
                return (
                  <div key={m.id} className="flex justify-end group">
                    <div
                      className="max-w-2xl rounded-[10px] px-4 py-2.5 border relative"
                      style={{
                        background: 'var(--bg-elevated)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 flex-wrap">
                          {m.closed_book && (
                            <span
                              className="text-[11px] font-medium"
                              style={{ color: 'var(--accent-coral)' }}
                            >
                              閉卷作答
                            </span>
                          )}
                        </div>
                        {!m.id.startsWith('tmp_') && (
                          <button
                            type="button"
                            onClick={() => handleDeleteSingleMessage(m.id)}
                            className="opacity-50 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity p-1 -mr-1 rounded hover:bg-[var(--bg-hover)] cursor-pointer"
                            style={{ color: 'var(--text-muted)' }}
                            title="刪除此則訊息"
                            aria-label="刪除此則訊息"
                          >
                            <X size={12.5} />
                          </button>
                        )}
                      </div>
                      <div
                        className="text-[14.5px] whitespace-pre-wrap leading-relaxed"
                        style={{ color: 'var(--text-primary)' }}
                      >
                        {m.content}
                      </div>
                    </div>
                  </div>
                );
              }

              const isOfflineNotice = m.content.includes('離線自檢模式（`agy acp` 暫時不可用）');

              // Keep the Feynman dialogue focused by collapsing pinned explain articles into a compact jump card
              if (concept && m.command === 'explain' && fixedExplainArticle && !isOfflineNotice) {
                return (
                  <div
                    key={m.id}
                    className="group rounded-[8px] px-3.5 py-2 border flex items-center justify-between gap-3 flex-wrap"
                    style={{
                      background: 'var(--bg-sidebar)',
                      borderColor: 'var(--border-subtle)',
                    }}
                  >
                    <div className="flex items-center gap-2 min-w-0 text-[12.5px]">
                      <FileText size={13.5} className="shrink-0" style={{ color: 'var(--text-muted)' }} />
                      <span className="truncate" style={{ color: 'var(--text-secondary)' }}>
                        白話講解已固定於「白話講義」分頁
                      </span>
                    </div>
                    <div className="flex items-center gap-1 shrink-0">
                      <button
                        type="button"
                        onClick={() => setActiveUnitTab('article')}
                        className="notion-ghost-btn px-2 py-0.5 text-[12px]"
                      >
                        檢視講義
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDeleteSingleMessage(m.id)}
                        className="opacity-50 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity p-1 rounded hover:bg-[var(--bg-hover)] cursor-pointer"
                        style={{ color: 'var(--text-muted)' }}
                        title="刪除此對話紀錄（不影響已固定的白話講義）"
                      >
                        <X size={12.5} />
                      </button>
                    </div>
                  </div>
                );
              }

              return (
                <div key={m.id} className="space-y-2.5 group">
                  {/* Mentor Document Block Header */}
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <div
                        className="w-5 h-5 rounded-[4px] flex items-center justify-center shrink-0"
                        style={{ background: 'var(--bg-active)', color: 'var(--text-primary)' }}
                      >
                        <BookOpen size={11.5} />
                      </div>
                      <span className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                        Mentor
                      </span>
                    </div>

                    <div className="flex items-center gap-1 shrink-0">
                      {isOfflineNotice ? (
                        <button
                          type="button"
                          onClick={() => handleDeleteSingleMessage(m.id)}
                          className="notion-outline-btn px-2 py-0.5 text-[11.5px]"
                          style={{ color: 'var(--accent-coral)' }}
                        >
                          <Trash2 size={11} /> 移除離線提示
                        </button>
                      ) : (
                        <button
                          type="button"
                          onClick={() => handleDeleteSingleMessage(m.id)}
                          className="opacity-50 sm:opacity-0 sm:group-hover:opacity-100 transition-opacity p-1 rounded hover:bg-[var(--bg-hover)] cursor-pointer"
                          style={{ color: 'var(--text-muted)' }}
                          title="刪除此則回覆"
                          aria-label="刪除此則回覆"
                        >
                          <X size={13} />
                        </button>
                      )}
                    </div>
                  </div>

                  {/* Clean Unboxed Document Content */}
                  <div className="pl-0 sm:pl-7">
                    <RichMarkdown
                      content={m.content}
                      theme={theme}
                      onPinInlineWidget={handlePinInlineWidget}
                      citations={citationMap}
                      onCite={handleCite}
                    />

                    {/* Subtle Notion Inline Assessor Receipt */}
                    {isPendingAudit && (
                      <div
                        className="mt-3 pl-3 border-l-2 text-[12px] animate-pulse"
                        style={{
                          borderColor: 'var(--border-strong)',
                          color: 'var(--text-muted)',
                        }}
                      >
                        背景 Assessor 正在核對原話證據並更新學習紀錄...
                      </div>
                    )}

                    {audit && (
                      <div
                        className="mt-3 pl-3 py-1 border-l-2 text-[12px] space-y-1.5"
                        style={{
                          borderColor:
                            audit.status === 'applied'
                              ? 'var(--accent-emerald)'
                              : audit.status === 'vetoed'
                              ? 'var(--accent-coral)'
                              : 'var(--border-strong)',
                        }}
                      >
                        <div className="flex items-center justify-between gap-2 flex-wrap">
                          <span
                            className="font-medium inline-flex items-center gap-1.5"
                            style={{
                              color:
                                audit.status === 'applied'
                                  ? 'var(--accent-emerald)'
                                  : audit.status === 'vetoed'
                                  ? 'var(--accent-coral)'
                                  : 'var(--text-muted)',
                            }}
                          >
                            <CheckCircle2 size={12.5} />
                            {audit.status === 'applied'
                              ? '評估紀錄已同步至 SQLite'
                              : audit.status === 'vetoed'
                              ? '已否決並還原此次評估'
                              : audit.status === 'failed'
                              ? '評估格式異常已略過'
                              : '本回合僅導引追問，分數未變動'}
                          </span>
                          {audit.status === 'applied' && (
                            <button
                              onClick={() => handleVeto(audit.id)}
                              className="text-[11.5px] hover:underline cursor-pointer"
                              style={{ color: 'var(--text-muted)' }}
                            >
                              否決還原
                            </button>
                          )}
                        </div>

                        {audit.summary && (
                          <div style={{ color: 'var(--text-secondary)' }}>{audit.summary}</div>
                        )}

                        <div className="flex flex-wrap gap-1.5">
                          {(audit.applied_changes.dimension_updates || []).map((u, idx) => (
                            <span
                              key={idx}
                              className="notion-pill font-mono-tech"
                              style={{
                                background: 'var(--tag-blue-bg)',
                                color: 'var(--accent-cyan)',
                              }}
                              title={`引用原話：「${u.evidence_quote}」\n理由：${u.reasoning}`}
                            >
                              {u.dimension} {u.old_score}→{u.new_score}
                              {u.clamped ? ' (±1)' : ''}
                            </span>
                          ))}
                          {audit.applied_changes.stage_change && (
                            <span
                              className="notion-pill font-mono-tech"
                              style={{
                                background: 'var(--tag-purple-bg)',
                                color: 'var(--accent-violet)',
                              }}
                            >
                              {audit.applied_changes.stage_change.from} →{' '}
                              {audit.applied_changes.stage_change.to}
                            </span>
                          )}
                          {audit.applied_changes.review_recorded && (
                            <span
                              className="notion-pill font-mono-tech"
                              style={{
                                background: 'var(--tag-green-bg)',
                                color: 'var(--accent-emerald)',
                              }}
                            >
                              SRS +{audit.applied_changes.review_recorded.interval_days}d · Retention{' '}
                              {audit.applied_changes.review_recorded.retention_score}/4
                            </span>
                          )}
                        </div>

                        {/* Suggested Recursive Subunits */}
                        {(audit.applied_changes.suggested_subunits || []).map((sub, sIdx) => {
                          const key = `${audit.id}_${sIdx}`;
                          if (dismissedSubs[key] || !concept) return null;
                          const alreadyExists = topic.concepts.some(
                            (c) => c.title.trim().toLowerCase() === sub.title.trim().toLowerCase()
                          );
                          if (alreadyExists) return null;
                          return (
                            <div
                              key={key}
                              className="notion-callout mt-2 p-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5"
                            >
                              <div className="space-y-0.5">
                                <div
                                  className="text-[12.5px] font-medium flex items-center gap-1.5"
                                  style={{ color: 'var(--accent-violet)' }}
                                >
                                  <GitBranch size={13} /> 建議拆出子單元：{sub.title}
                                </div>
                                <div className="text-[11.5px]" style={{ color: 'var(--text-secondary)' }}>
                                  {sub.reason}
                                  {sub.summary ? ` — ${sub.summary}` : ''}
                                </div>
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0 flex-wrap">
                                <button
                                  type="button"
                                  disabled={spawning}
                                  onClick={() => handleSpawnSubunit(sub.title, sub.summary, sub.reason)}
                                  className="notion-primary-btn px-2.5 py-1 text-[11.5px]"
                                >
                                  <Plus size={11} /> 展開並進入
                                </button>
                                <button
                                  type="button"
                                  disabled={spawning}
                                  onClick={() => {
                                    setSpawnError('');
                                    setSpawnParentId(concept.id);
                                    setSpawnTitle(sub.title);
                                    setSpawnReason(
                                      [sub.reason, sub.summary].filter(Boolean).join(' — ')
                                    );
                                    setSpawnModalOpen(true);
                                  }}
                                  className="notion-outline-btn px-2 py-1 text-[11.5px]"
                                  title="先選擇要掛在哪個子單元底下再展開"
                                >
                                  選位置展開…
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setDismissedSubs((prev) => ({ ...prev, [key]: true }))}
                                  className="notion-ghost-btn px-2 py-1 text-[11.5px]"
                                >
                                  略過
                                </button>
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}

            {/* Active Streaming Block */}
            {streaming && !isStreamingExplain && (
              <div className="space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <div
                      className="w-5 h-5 rounded-[4px] flex items-center justify-center shrink-0"
                      style={{ background: 'var(--bg-active)', color: 'var(--text-primary)' }}
                    >
                      <BookOpen size={11.5} />
                    </div>
                    <span className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                      Mentor
                    </span>
                    <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      {currentStream?.reconnecting ? '重新連線同步中...' : '撰寫中...'}
                    </span>
                  </div>
                  <button
                    onClick={handleStopStream}
                    className="notion-outline-btn px-2 py-0.5 text-[11.5px]"
                    style={{ color: 'var(--accent-coral)' }}
                  >
                    <Square size={10} /> 停止
                  </button>
                </div>

                <div className="pl-0 sm:pl-7">
                  {streamThoughts && !streamText && (
                    <div className="text-[12.5px] mb-2" style={{ color: 'var(--text-muted)' }}>
                      正在推演教學脈絡...
                    </div>
                  )}
                  {streamText ? (
                    <RichMarkdown content={streamText} theme={theme} citations={citationMap} onCite={handleCite} />
                  ) : (
                    <div className="text-[13px] animate-pulse" style={{ color: 'var(--text-muted)' }}>
                      {activeCommand === 'explain'
                        ? '正在融合來源筆記本與專業知識，整理約 15 分鐘的模組化骨幹文章...'
                        : activeCommand === 'feynman_check'
                        ? '正在依文章核心骨幹準備費曼提問...'
                        : '正在整理心智模型與追問...'}
                    </div>
                  )}
                </div>
              </div>
            )}

            {errorMsg && (
              <div
                className="rounded-[8px] px-3.5 py-2.5 text-[12.5px]"
                style={{
                  background: 'var(--tag-red-bg)',
                  color: 'var(--accent-coral)',
                }}
              >
                {errorMsg}
              </div>
            )}

            {/* Post-Reading Two-Branch Decision Card (After Step 1 Article, Before Step 2 Feynman Q&A) */}
            {!streaming &&
              displayedMessages.length > 0 &&
              capstoneIndex === null &&
              concept &&
              journey.step1Done &&
              !journey.feynmanStarted &&
              !journey.step2Done && (
                <div
                  className="rounded-[10px] p-4 sm:p-5 border space-y-3.5"
                  style={{
                    background: 'var(--bg-sidebar)',
                    borderColor: 'var(--border-strong)',
                  }}
                >
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <span className="text-[13px] font-semibold" style={{ color: 'var(--text-primary)' }}>
                      導讀完成，選擇下一步
                    </span>
                    <span className="text-[11.5px]" style={{ color: 'var(--text-muted)' }}>
                      反白任何名詞也能直接開子單元
                    </span>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div
                      className="rounded-[8px] p-3.5 border flex flex-col justify-between gap-3"
                      style={{
                        background: 'var(--bg-elevated)',
                        borderColor: 'var(--border-subtle)',
                      }}
                    >
                      <div className="space-y-1">
                        <div
                          className="text-[13px] font-semibold flex items-center gap-1.5"
                          style={{ color: 'var(--accent-violet)' }}
                        >
                          <GitBranch size={14} /> 分支 1：中間有不懂的概念
                        </div>
                        <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                          開出獨立子學習單元，自動搜尋來源並遞迴深學，學完再回來接續本單元。
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => openSpawnModal('', '')}
                        className="notion-outline-btn px-3 py-1.5 text-[12.5px] justify-center"
                      >
                        <GitBranch size={13} style={{ color: 'var(--accent-violet)' }} /> 開出子學習單元
                      </button>
                    </div>

                    <div
                      className="rounded-[8px] p-3.5 border flex flex-col justify-between gap-3"
                      style={{
                        background: 'var(--bg-elevated)',
                        borderColor: 'rgba(35, 131, 226, 0.35)',
                      }}
                    >
                      <div className="space-y-1">
                        <div
                          className="text-[13px] font-semibold flex items-center gap-1.5"
                          style={{ color: 'var(--accent-cyan)' }}
                        >
                          <MessageSquare size={14} /> 分支 2：整篇文章都搞懂了
                        </div>
                        <p className="text-[12px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
                          進入第二階段「費曼學習」：由 AI 依文章骨幹逐題主動提問、你用白話回答檢驗。
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() =>
                          sendTurn(STEP_COMMANDS.feynman_check.cmd, STEP_COMMANDS.feynman_check.defaultMsg)
                        }
                        className="notion-primary-btn px-3 py-1.5 text-[12.5px] justify-center"
                      >
                        <MessageSquare size={13} /> 開始第二階段費曼學習（AI 提問、我答）
                      </button>
                    </div>
                  </div>
                </div>
              )}

            {/* Milestone Completion Callout (Clear Finish Line for Step 2 Feynman Check & Step 3 Quiz) */}
            {!streaming &&
              displayedMessages.length > 0 &&
              capstoneIndex === null &&
              concept &&
              journey.step2Done &&
              !journey.step3Done &&
              !journey.quizStarted && (
                <div
                  className="rounded-[10px] p-4 border flex flex-col sm:flex-row sm:items-center justify-between gap-3.5"
                  style={{
                    background: 'var(--bg-sidebar)',
                    borderColor: 'rgba(77, 171, 154, 0.35)',
                  }}
                >
                  <div className="space-y-1 min-w-0">
                    <div
                      className="text-[13px] font-semibold flex items-center gap-1.5"
                      style={{ color: 'var(--accent-emerald)' }}
                    >
                      <Check size={13} strokeWidth={2.5} /> 費曼檢驗已通過
                    </div>
                    <p
                      className="text-[13px] leading-relaxed"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      你已經把本單元的核心因果講通了！可以出 1 題綜合題完成第 3 拍「理解驗收」，或直接前往下一單元。
                    </p>
                  </div>

                  <div className="flex items-center gap-2 shrink-0 flex-wrap">
                    <button
                      type="button"
                      onClick={() =>
                        sendTurn(STEP_COMMANDS.quiz.cmd, STEP_COMMANDS.quiz.defaultMsg)
                      }
                      className="notion-primary-btn px-3.5 py-1.5 text-[12.5px]"
                    >
                      {STEP_COMMANDS.quiz.icon} 開始第 3 拍：理解驗收
                    </button>
                    {nextConcept && onSelectConcept && (
                      <button
                        type="button"
                        onClick={() => onSelectConcept(nextConcept.id)}
                        className="notion-outline-btn px-3 py-1.5 text-[12.5px]"
                      >
                        {parentUnit && nextConcept.id === parentUnit.id ? '回到母單元' : '前往下一單元'}{' '}
                        <ArrowRight size={12} />
                      </button>
                    )}
                  </div>
                </div>
              )}

            {!streaming &&
              displayedMessages.length > 0 &&
              capstoneIndex === null &&
              concept &&
              journey.step3Done && (
                <div
                  className="rounded-[10px] p-4 border flex flex-col sm:flex-row sm:items-center justify-between gap-3.5"
                  style={{
                    background: 'var(--bg-sidebar)',
                    borderColor: 'rgba(77, 171, 154, 0.42)',
                  }}
                >
                  <div className="space-y-1 min-w-0">
                    <div
                      className="text-[13px] font-semibold flex items-center gap-1.5"
                      style={{ color: 'var(--accent-emerald)' }}
                    >
                      <Check size={13} strokeWidth={2.5} /> 本單元三拍閉環已完成
                    </div>
                    <p
                      className="text-[13px] leading-relaxed"
                      style={{ color: 'var(--text-secondary)' }}
                    >
                      《{concept.title}》的講解、費曼自述與理解驗收皆已過關。
                    </p>
                  </div>

                  <div className="flex items-center gap-2 shrink-0 flex-wrap">
                    {nextConcept && onSelectConcept && (
                      <button
                        type="button"
                        onClick={() => onSelectConcept(nextConcept.id)}
                        className="notion-primary-btn px-3.5 py-1.5 text-[12.5px]"
                      >
                        {parentUnit && nextConcept.id === parentUnit.id
                          ? `完成並回母單元：${parentUnit.title}`
                          : '前往下一單元'}{' '}
                        <ArrowRight size={12.5} />
                      </button>
                    )}
                    <button
                      type="button"
                      onClick={() =>
                        sendTurn(EXTRA_TOOLS[2].cmd, EXTRA_TOOLS[2].defaultMsg)
                      }
                      className="notion-outline-btn px-3 py-1.5 text-[12.5px]"
                    >
                      {EXTRA_TOOLS[2].icon} 挑戰工程難題
                    </button>
                  </div>
                </div>
              )}
          </div>
          </>
          )}

          <div ref={bottomRef} />
        </div>
      </div>

      {/* Clean Notion Bottom Composer Area */}
      <div className="px-4 sm:px-8 pwa-safe-composer pt-2 shrink-0" style={{ background: 'var(--bg-canvas)' }}>
        <div className="max-w-3xl mx-auto">
          {/* Unified Notion Prompt Box */}
          <div
            className="rounded-[10px] border px-2.5 py-2 flex items-end gap-2 transition-colors focus-within:border-[var(--border-strong)]"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--border-subtle)',
            }}
          >
            <button
              type="button"
              onClick={recording ? stopVoice : startVoice}
              disabled={transcribing || streaming}
              className="notion-ghost-btn p-2 shrink-0"
              style={
                recording
                  ? { background: 'var(--tag-red-bg)', color: 'var(--accent-coral)' }
                  : undefined
              }
              title={
                meta.whisper_available
                  ? '語音口述（本機 faster-whisper 離線轉錄）'
                  : '語音口述（瀏覽器 Web Speech API）'
              }
            >
              {recording ? <MicOff size={16} /> : <Mic size={16} />}
            </button>

            <textarea
              id="mentor-chat-input"
              name="mentor_message"
              aria-label="學習者訊息輸入框"
              rows={2}
              enterKeyHint={isMobileTouch ? 'enter' : 'send'}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                const composing = Boolean(e.nativeEvent.isComposing || e.keyCode === 229);
                if (!isMobileTouch && e.key === 'Enter' && !e.shiftKey && !composing) {
                  e.preventDefault();
                  if (input.trim() && !streaming) {
                    sendTurn(capstoneIndex !== null ? 'capstone_viva' : 'free', input);
                  }
                }
              }}
              placeholder={
                recording
                  ? '錄音中... 再按一次麥克風送出轉錄'
                  : transcribing
                  ? '本機 faster-whisper 轉錄中...'
                  : activeUnitTab === 'article'
                  ? isMobileTouch
                    ? '對白話講義有疑問？直接提問（送出後切至對話）...'
                    : '對白話講義有疑問？直接提問（Enter 送出並切至對話，Shift+Enter 換行）...'
                  : isMobileTouch
                  ? '用白話解釋、回答追問或提問（Enter 換行，按右側送出）...'
                  : '用白話解釋、回答追問或提問（Enter 送出，Shift+Enter 換行）...'
              }
              className="flex-1 bg-transparent py-1 text-[14px] outline-none resize-none max-h-40 leading-relaxed"
              style={{ color: 'var(--text-primary)' }}
            />

            <button
              type="button"
              disabled={streaming || !input.trim()}
              onClick={() => sendTurn(capstoneIndex !== null ? 'capstone_viva' : 'free', input)}
              className="notion-primary-btn px-3 py-1.5 text-[13px] shrink-0"
            >
              <Send size={13.5} />
              <span className="hidden sm:inline">送出</span>
            </button>
          </div>
        </div>
      </div>

      {/* Recursive Sub-Unit Spawning Modal */}
      {spawnModalOpen && concept && (() => {
        const chosenParent =
          topic.concepts.find((u) => u.id === (spawnParentId || concept.id)) || concept;
        return (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              handleSpawnSubunit(spawnTitle, '', spawnReason, chosenParent.id);
            }}
            className="notion-modal w-full max-w-md p-5 space-y-4"
          >
            <div className="flex items-center justify-between">
              <div className="text-[15px] font-semibold flex items-center gap-2">
                <GitBranch size={16} style={{ color: 'var(--accent-violet)' }} />
                <span>展開新子單元</span>
              </div>
              <button
                type="button"
                aria-label="關閉展開子單元視窗"
                onClick={() => setSpawnModalOpen(false)}
                className="notion-ghost-btn p-1"
              >
                <X size={15} />
              </button>
            </div>

            <p className="text-[13px] leading-relaxed" style={{ color: 'var(--text-secondary)' }}>
              將在《<span style={{ color: 'var(--text-primary)' }}>{chosenParent.title}</span>》（L{chosenParent.depth}）底下建立獨立子單元（L{chosenParent.depth + 1}），使用相同的「講解 → 費曼 → 驗收」三拍閉環深度理解。
            </p>

            <div className="space-y-3">
              <div>
                <label
                  htmlFor="spawn-subunit-parent"
                  className="block text-[12px] font-medium mb-1"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  掛載於哪個母單元底下
                </label>
                <select
                  id="spawn-subunit-parent"
                  value={chosenParent.id}
                  onChange={(e) => setSpawnParentId(e.target.value)}
                  className="notion-input w-full px-3 py-2 text-[13px]"
                >
                  {topic.concepts.map((u) => (
                    <option key={u.id} value={u.id}>
                      {'　'.repeat(Math.min(u.depth, 6))}
                      {u.depth > 0 ? '└ ' : ''}
                      [L{u.depth}] {u.title}
                      {u.id === concept.id ? '（目前所在單元）' : ''}
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label
                  htmlFor="spawn-subunit-title"
                  className="block text-[12px] font-medium mb-1"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  想拆出來弄懂的觀念 *
                </label>
                <input
                  id="spawn-subunit-title"
                  name="subunit_title"
                  type="text"
                  required
                  autoFocus
                  value={spawnTitle}
                  onChange={(e) => setSpawnTitle(e.target.value)}
                  placeholder="例如：時脈上升緣與 Setup/Hold Time、FIFO 指標繞回..."
                  className="notion-input w-full px-3 py-2 text-[13.5px]"
                />
              </div>

              <div>
                <label
                  htmlFor="spawn-subunit-reason"
                  className="block text-[12px] font-medium mb-1"
                  style={{ color: 'var(--text-secondary)' }}
                >
                  卡住的地方、原話摘錄或想釐清的問題（選填）
                </label>
                <textarea
                  id="spawn-subunit-reason"
                  name="subunit_reason"
                  rows={3}
                  value={spawnReason}
                  onChange={(e) => setSpawnReason(e.target.value)}
                  placeholder="可直接貼上導師講解中看不懂的段落，例如：不確定為什麼跨時脈域會造成亞穩態..."
                  className="notion-input w-full px-3 py-2 text-[13px] leading-relaxed resize-y"
                />
              </div>
            </div>

            {spawnError && (
              <div
                className="rounded-[8px] px-3 py-2 text-[12.5px]"
                style={{
                  background: 'var(--tag-red-bg)',
                  color: 'var(--accent-coral)',
                }}
              >
                {spawnError}
              </div>
            )}

            <div className="flex justify-end gap-2 pt-1">
              <button
                type="button"
                onClick={() => setSpawnModalOpen(false)}
                className="notion-ghost-btn px-3 py-1.5 text-[13px]"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={spawning || !spawnTitle.trim()}
                className="notion-primary-btn px-3.5 py-1.5 text-[13px]"
              >
                <Plus size={14} /> {spawning ? '建立中...' : '展開並進入'}
              </button>
            </div>
          </form>
        </div>
        );
      })()}
      {selectionPopup && concept && !streaming && (
        <div
          className="fixed z-50 -translate-x-1/2 pointer-events-auto"
          style={{ top: selectionPopup.top, left: selectionPopup.left }}
          onMouseDown={(e) => e.preventDefault()}
        >
          <button
            type="button"
            onClick={() => openSpawnModal(selectionPopup.text)}
            className="notion-modal px-2.5 py-1.5 text-[12px] font-medium flex items-center gap-1.5 shadow-lg hover:brightness-110 cursor-pointer whitespace-nowrap max-w-[260px]"
            style={{
              background: 'var(--bg-elevated)',
              borderColor: 'var(--accent-violet)',
              color: 'var(--text-primary)',
            }}
            title={`將「${selectionPopup.text}」拆出成獨立子學習單元`}
          >
            <GitBranch size={12.5} className="shrink-0" style={{ color: 'var(--accent-violet)' }} />
            <span className="truncate">開子單元：「{selectionPopup.text}」</span>
          </button>
        </div>
      )}
      {viewingSource && <SourceViewerModal source={viewingSource} onClose={() => setViewingSource(null)} />}
    </div>
  );
};
