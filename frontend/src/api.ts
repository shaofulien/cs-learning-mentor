import type {
  AgyModel,
  AssessmentAudit,
  ChatMessage,
  Concept,
  DimensionKey,
  DueReviewItem,
  FeynmanNote,
  MentorCommand,
  MetaInfo,
  Misconception,
  ObsidianConceptLinks,
  ObsidianConceptSyncResult,
  ObsidianTopicLinks,
  ObsidianTopicSyncResult,
  Prerequisite,
  SavedWidget,
  SubunitReorgResult,
  LayoutSnapshotItem,
  TopicDetail,
  TopicSummary,
  UnresolvedQuestion,
  UnitSource,
  SourceChunk,
  ResearchJob,
  UnitSourceOverview,
} from './types';

export function formatApiErrorDetail(detail: unknown, fallback: string): string {
  if (!detail) return fallback;
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const obj = item as { loc?: unknown[]; msg?: unknown };
          const field = Array.isArray(obj.loc)
            ? obj.loc.filter((x) => x !== 'body' && x !== 'query' && x !== 'path').join('.')
            : '';
          const msg = obj.msg ? String(obj.msg) : JSON.stringify(item);
          return field ? `${field}: ${msg}` : msg;
        }
        return String(item);
      })
      .filter(Boolean);
    return parts.length > 0 ? parts.join('；') : fallback;
  }
  if (typeof detail === 'object') {
    const maybeMsg = (detail as { message?: unknown; error?: unknown }).message
      ?? (detail as { error?: unknown }).error;
    return maybeMsg ? String(maybeMsg) : JSON.stringify(detail);
  }
  return String(detail);
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'same-origin',
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    let msg = `HTTP ${res.status}`;
    try {
      const err = await res.json();
      msg = formatApiErrorDetail(err?.detail ?? err, msg);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // Auth
  authMe: () => req<{ authenticated: boolean; username: string | null }>('/api/auth/me'),
  login: (username: string, password: string) =>
    req<{ ok: boolean; username: string }>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    }),
  logout: () => req<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),
  changePassword: (current_password: string, new_password: string, new_username?: string) =>
    req<{ ok: boolean; username: string }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password, new_username }),
    }),

  // Meta & Settings
  getMeta: () => req<MetaInfo>('/api/meta'),
  getModels: (refresh = false) =>
    req<{ models: AgyModel[]; cached?: boolean; error?: string }>(
      `/api/models${refresh ? '?refresh=true' : ''}`
    ),
  updateSettings: (payload: Partial<MetaInfo['settings']>) =>
    req<{ settings: MetaInfo['settings'] }>('/api/settings', {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),

  // Due Reviews
  getDueReviews: (includeUpcoming = false) =>
    req<{ due_count: number; items: DueReviewItem[] }>(
      `/api/reviews/due?include_upcoming=${includeUpcoming}`
    ),

  // Topics
  listTopics: () => req<{ topics: TopicSummary[] }>('/api/topics'),
  getTopic: (id: string) => req<{ topic: TopicDetail }>(`/api/topics/${encodeURIComponent(id)}`),
  createTopic: (payload: {
    title: string;
    domain: string;
    characteristics: string[];
    description?: string;
    difficulty?: string;
    outline_markdown?: string;
    use_ai_roadmap?: boolean;
  }) =>
    req<{ topic: TopicDetail; ai_generated: boolean; warning?: string }>('/api/topics', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteTopic: (id: string) =>
    req<{ ok: boolean }>(`/api/topics/${encodeURIComponent(id)}`, { method: 'DELETE' }),
  generateRoadmap: (id: string) =>
    req<{ topic: TopicDetail }>(`/api/topics/${encodeURIComponent(id)}/generate-roadmap`, {
      method: 'POST',
    }),

  // Concepts & Prerequisites
  createConcept: (topicId: string, payload: Record<string, unknown>) =>
    req<{ concept: Concept }>(`/api/topics/${encodeURIComponent(topicId)}/concepts`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  updateConcept: (conceptId: string, payload: Record<string, unknown>) =>
    req<{ concept: Concept }>(`/api/concepts/${encodeURIComponent(conceptId)}`, {
      method: 'PATCH',
      body: JSON.stringify(payload),
    }),
  generateBlueprint: (conceptId: string, alsoResearch = false) =>
    req<{ concept: Concept; job: ResearchJob | null }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/blueprint/generate`,
      {
        method: 'POST',
        body: JSON.stringify({ also_research: alsoResearch }),
      }
    ),
  createFeynmanNote: (conceptId: string, payload: { title: string; content: string }) =>
    req<{ note: FeynmanNote; concept: Concept }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/notes`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  updateFeynmanNote: (
    conceptId: string,
    noteId: string,
    payload: { title?: string; content?: string }
  ) =>
    req<{ note: FeynmanNote; concept: Concept }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/notes/${encodeURIComponent(noteId)}`,
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      }
    ),
  deleteFeynmanNote: (conceptId: string, noteId: string) =>
    req<{ ok: boolean; concept: Concept }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/notes/${encodeURIComponent(noteId)}`,
      {
        method: 'DELETE',
      }
    ),
  spawnSubunit: (
    parentConceptId: string,
    payload: { title: string; summary?: string; reason?: string }
  ) =>
    req<{ concept: Concept }>(`/api/concepts/${encodeURIComponent(parentConceptId)}/subunits`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  moveConcept: (
    conceptId: string,
    payload: {
      parent_concept_id?: string | null;
      position?: 'inside' | 'before' | 'after';
      anchor_concept_id?: string | null;
    }
  ) =>
    req<{ concept: Concept; concepts: Concept[] }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/move`,
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),
  reorganizeSubunits: (conceptId: string) =>
    req<SubunitReorgResult>(
      `/api/concepts/${encodeURIComponent(conceptId)}/reorganize-subunits`,
      {
        method: 'POST',
      }
    ),
  reorganizeTopicUnits: (topicId: string) =>
    req<SubunitReorgResult>(
      `/api/topics/${encodeURIComponent(topicId)}/reorganize-units`,
      {
        method: 'POST',
      }
    ),
  restoreLayout: (topicId: string, snapshot: LayoutSnapshotItem[]) =>
    req<{ ok: boolean; concepts: Concept[] }>(
      `/api/topics/${encodeURIComponent(topicId)}/restore-layout`,
      {
        method: 'POST',
        body: JSON.stringify({ snapshot }),
      }
    ),
  deleteConcept: (conceptId: string) =>
    req<{ ok: boolean }>(`/api/concepts/${encodeURIComponent(conceptId)}`, {
      method: 'DELETE',
    }),
  recordConceptReview: (conceptId: string, recall_score: number, note = '') =>
    req<{ review: Record<string, unknown>; concept: Concept }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/review`,
      { method: 'POST', body: JSON.stringify({ recall_score, note }) }
    ),
  updatePrerequisite: (prereqId: string, status: Prerequisite['status'], diagnostic_note?: string) =>
    req<{ prerequisite: Prerequisite }>(`/api/prerequisites/${encodeURIComponent(prereqId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status, diagnostic_note }),
    }),

  // Manual Score Overrides
  overrideDimension: (
    topicId: string,
    payload: { concept_id?: string | null; dimension: DimensionKey; score: number; note?: string }
  ) =>
    req<{ dimension: unknown; rollup: unknown }>(
      `/api/topics/${encodeURIComponent(topicId)}/dimensions/override`,
      { method: 'POST', body: JSON.stringify(payload) }
    ),

  // Misconceptions & Unresolved Questions
  addMisconception: (topicId: string, description: string, concept_id?: string | null) =>
    req<{ misconception: Misconception }>(
      `/api/topics/${encodeURIComponent(topicId)}/misconceptions`,
      { method: 'POST', body: JSON.stringify({ description, concept_id }) }
    ),
  updateMisconception: (mid: string, status: 'active' | 'resolved', resolution_note = '') =>
    req<{ misconception: Misconception }>(`/api/misconceptions/${encodeURIComponent(mid)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status, resolution_note }),
    }),
  addQuestion: (topicId: string, question: string, concept_id?: string | null) =>
    req<{ question: UnresolvedQuestion }>(
      `/api/topics/${encodeURIComponent(topicId)}/questions`,
      { method: 'POST', body: JSON.stringify({ question, concept_id }) }
    ),
  updateQuestion: (qid: string, status: 'open' | 'answered', answer_note = '') =>
    req<{ question: UnresolvedQuestion }>(`/api/questions/${encodeURIComponent(qid)}`, {
      method: 'PATCH',
      body: JSON.stringify({ status, answer_note }),
    }),

  // Messages & Audits
  listMessages: (topicId: string, conceptId?: string | null) => {
    const qs = conceptId ? `?concept_id=${encodeURIComponent(conceptId)}` : '';
    return req<{ messages: ChatMessage[] }>(`/api/topics/${encodeURIComponent(topicId)}/messages${qs}`);
  },
  deleteMessage: (messageId: string) =>
    req<{ ok: boolean }>(`/api/messages/${encodeURIComponent(messageId)}`, {
      method: 'DELETE',
    }),
  clearMessages: (topicId: string, conceptId?: string | null) => {
    const qs = conceptId ? `?concept_id=${encodeURIComponent(conceptId)}` : '';
    return req<{ ok: boolean }>(`/api/topics/${encodeURIComponent(topicId)}/messages${qs}`, {
      method: 'DELETE',
    });
  },
  listAudits: (topicId: string) =>
    req<{ audits: AssessmentAudit[] }>(`/api/topics/${encodeURIComponent(topicId)}/audits`),
  vetoAudit: (auditId: string) =>
    req<{ audit: AssessmentAudit }>(`/api/audits/${encodeURIComponent(auditId)}/veto`, {
      method: 'POST',
    }),

  // Widgets
  pinWidget: (payload: {
    topic_id: string;
    concept_id?: string | null;
    title: string;
    description?: string;
    html_content: string;
    source?: 'verified_pack' | 'ai_generated';
  }) =>
    req<{ widget: SavedWidget }>('/api/widgets', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  toggleWidgetPin: (id: string, pinned: boolean) =>
    req<{ widget: SavedWidget }>(`/api/widgets/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ pinned }),
    }),
  deleteWidget: (id: string) =>
    req<{ ok: boolean }>(`/api/widgets/${encodeURIComponent(id)}`, { method: 'DELETE' }),

  // NotebookLM-style per-unit sources
  listUnitSources: (conceptId: string) =>
    req<{ sources: UnitSource[]; job: ResearchJob | null; tier_labels: Record<string, string>; research_enabled: boolean }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/sources`
    ),
  getSourcesOverview: (topicId: string) =>
    req<{ units: Record<string, UnitSourceOverview>; research_enabled: boolean }>(
      `/api/topics/${encodeURIComponent(topicId)}/sources-overview`
    ),
  researchUnit: (conceptId: string) =>
    req<{ job: ResearchJob | null }>(`/api/concepts/${encodeURIComponent(conceptId)}/research`, { method: 'POST' }),
  researchMissing: (topicId: string) =>
    req<{ queued: number }>(`/api/topics/${encodeURIComponent(topicId)}/research-missing`, { method: 'POST' }),
  getSourceDetail: (sourceId: string) =>
    req<{ source: UnitSource; chunks: SourceChunk[] }>(`/api/sources/${encodeURIComponent(sourceId)}`),

  // Shaodian / Obsidian Two-Way Sync
  getConceptObsidian: (conceptId: string, ensure = true) =>
    req<ObsidianConceptSyncResult>(
      `/api/concepts/${encodeURIComponent(conceptId)}/obsidian?ensure=${ensure ? 'true' : 'false'}`
    ),
  syncConceptObsidian: (conceptId: string, direction: 'both' | 'pull' | 'push' = 'both') =>
    req<ObsidianConceptSyncResult>(
      `/api/concepts/${encodeURIComponent(conceptId)}/obsidian/sync`,
      {
        method: 'POST',
        body: JSON.stringify({ direction }),
      }
    ),
  updateConceptExplain: (conceptId: string, content: string) =>
    req<{ concept: Concept; obsidian: ObsidianConceptLinks | null }>(
      `/api/concepts/${encodeURIComponent(conceptId)}/explain`,
      {
        method: 'PATCH',
        body: JSON.stringify({ content }),
      }
    ),
  getTopicObsidian: (topicId: string) =>
    req<{ links: ObsidianTopicLinks }>(`/api/topics/${encodeURIComponent(topicId)}/obsidian`),
  syncTopicObsidian: (topicId: string) =>
    req<ObsidianTopicSyncResult>(`/api/topics/${encodeURIComponent(topicId)}/obsidian/sync`, {
      method: 'POST',
    }),

  // Whisper STT
  transcribeAudio: async (blob: Blob, filename = 'voice.webm') => {
    const form = new FormData();
    form.append('file', blob, filename);
    return req<{ text: string; engine: string }>('/api/audio/transcribe', {
      method: 'POST',
      body: form,
    });
  },

  // Chat Turn Background Status (for mobile/PWA stream recovery)
  getChatStatus: (topicId: string, conceptId?: string | null) => {
    const qs = new URLSearchParams({ topic_id: topicId });
    if (conceptId) qs.set('concept_id', conceptId);
    return req<{
      status: 'idle' | 'running' | 'done' | 'error';
      command: MentorCommand | null;
      started_at: number | null;
      updated_at: number | null;
      partial_text: string;
      error: string | null;
      explain_saved: boolean;
      obsidian_synced: boolean;
      mentor_message_id: string | null;
      latest_mentor_created_at: string | null;
      has_explain_article: boolean;
      explain_updated_at: string | null;
    }>(`/api/chat/status?${qs.toString()}`);
  },

  // Streaming Mentor Chat SSE
  streamChat: async (
    payload: {
      topic_id: string;
      concept_id?: string | null;
      command: MentorCommand;
      message: string;
      closed_book?: boolean;
      capstone_index?: number | null;
    },
    handlers: {
      onTextDelta: (delta: string) => void;
      onThoughtDelta?: (delta: string) => void;
      onDone: (data: {
        user_message: ChatMessage;
        mentor_message: ChatMessage;
        strategies: string[];
        offline_fallback: boolean;
        assessor_pending: boolean;
        explain_saved?: boolean;
        obsidian_synced?: boolean;
        obsidian_note_url?: string;
      }) => void;
      onError: (detail: string) => void;
    },
    signal?: AbortSignal
  ) => {
    const res = await fetch('/api/chat/stream', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal,
    });
    if (!res.ok || !res.body) {
      let msg = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        msg = formatApiErrorDetail(j?.detail ?? j, msg);
      } catch {
        // ignore
      }
      handlers.onError(msg);
      return;
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let receivedTerminal = false;

    const processBlock = (block: string) => {
      if (!block.trim() || block.startsWith(':')) return;
      let eventName = 'message';
      let dataStr = '';
      for (const line of block.split('\n')) {
        if (line.startsWith('event:')) eventName = line.slice(6).trim();
        else if (line.startsWith('data:')) dataStr += line.slice(5).trim();
      }
      if (!dataStr) return;
      try {
        const parsed = JSON.parse(dataStr);
        if (eventName === 'text_delta') handlers.onTextDelta(parsed.delta || '');
        else if (eventName === 'thought_delta') handlers.onThoughtDelta?.(parsed.delta || '');
        else if (eventName === 'done') {
          receivedTerminal = true;
          handlers.onDone(parsed);
        } else if (eventName === 'error') {
          receivedTerminal = true;
          handlers.onError(parsed.detail || 'Unknown error');
        }
      } catch {
        // ignore malformed keepalive
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split('\n\n');
      buffer = blocks.pop() || '';
      for (const block of blocks) {
        processBlock(block);
      }
    }

    // Flush any remaining buffered bytes after stream closes
    buffer += decoder.decode();
    if (buffer.trim()) {
      for (const block of buffer.split('\n\n')) {
        processBlock(block);
      }
    }

    if (!receivedTerminal && !signal?.aborted) {
      throw new Error('STREAM_INTERRUPTED');
    }
  },
};
