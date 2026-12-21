import { useEffect, useSyncExternalStore } from 'react';
import { api } from './api';
import type { ResearchJob, UnitSource, UnitSourceOverview } from './types';

/**
 * Tiny global store for NotebookLM-style per-unit sources.
 * Shared by the right-side Sources panel, the chat citation chips and the topic overview.
 * Live research progress arrives via SSE `unit_research` events (wired in App.tsx).
 */

export interface UnitSourcesState {
  sources: UnitSource[];
  job: ResearchJob | null;
  loaded: boolean;
  loading: boolean;
  error: string;
}

const EMPTY: UnitSourcesState = { sources: [], job: null, loaded: false, loading: false, error: '' };

const byConcept = new Map<string, UnitSourcesState>();
const overviewByTopic = new Map<string, Record<string, UnitSourceOverview>>();
const listeners = new Set<() => void>();
let version = 0;
let researchEnabled = true;

function notify() {
  version += 1;
  listeners.forEach((l) => l());
}

function subscribe(cb: () => void) {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function getVersion() {
  return version;
}

export function getUnitSourcesState(conceptId: string | null | undefined): UnitSourcesState {
  if (!conceptId) return EMPTY;
  return byConcept.get(conceptId) || EMPTY;
}

export function isResearchEnabled() {
  return researchEnabled;
}

export async function refreshUnitSources(conceptId: string): Promise<void> {
  const prev = byConcept.get(conceptId) || EMPTY;
  byConcept.set(conceptId, { ...prev, loading: true, error: '' });
  notify();
  try {
    const res = await api.listUnitSources(conceptId);
    researchEnabled = res.research_enabled;
    byConcept.set(conceptId, { sources: res.sources, job: res.job, loaded: true, loading: false, error: '' });
  } catch (e) {
    byConcept.set(conceptId, { ...prev, loaded: true, loading: false, error: e instanceof Error ? e.message : String(e) });
  }
  notify();
}

export async function refreshTopicSourcesOverview(topicId: string): Promise<void> {
  try {
    const res = await api.getSourcesOverview(topicId);
    researchEnabled = res.research_enabled;
    overviewByTopic.set(topicId, res.units);
    notify();
  } catch {
    // ignore
  }
}

export function getTopicSourcesOverview(topicId: string | null | undefined): Record<string, UnitSourceOverview> {
  if (!topicId) return {};
  return overviewByTopic.get(topicId) || {};
}

/** Apply an SSE `unit_research` event. */
export function applyResearchEvent(ev: { topic_id: string; concept_id: string; job: ResearchJob }) {
  const cur = byConcept.get(ev.concept_id);
  if (cur) {
    byConcept.set(ev.concept_id, { ...cur, job: ev.job });
  }
  const ov = overviewByTopic.get(ev.topic_id);
  if (ov) {
    const prev = ov[ev.concept_id] || { source_count: 0, enabled_count: 0 };
    overviewByTopic.set(ev.topic_id, {
      ...ov,
      [ev.concept_id]: { ...prev, research_status: ev.job.status, research_message: ev.job.message },
    });
  }
  notify();
  if (ev.job.status === 'done' || ev.job.status === 'failed' || ev.job.status === 'selecting') {
    if (cur) void refreshUnitSources(ev.concept_id);
    if (ev.job.status !== 'selecting') void refreshTopicSourcesOverview(ev.topic_id);
  }
}

export function useUnitSources(conceptId: string | null | undefined): UnitSourcesState {
  useSyncExternalStore(subscribe, getVersion);
  useEffect(() => {
    if (!conceptId) return;
    const st = byConcept.get(conceptId);
    if (!st || (!st.loaded && !st.loading)) {
      void refreshUnitSources(conceptId);
    }
  }, [conceptId]);
  return getUnitSourcesState(conceptId);
}

export function useTopicSourcesOverview(topicId: string | null | undefined): Record<string, UnitSourceOverview> {
  useSyncExternalStore(subscribe, getVersion);
  useEffect(() => {
    if (!topicId) return;
    if (!overviewByTopic.has(topicId)) void refreshTopicSourcesOverview(topicId);
  }, [topicId]);
  return getTopicSourcesOverview(topicId);
}

export const RESEARCH_STATUS_LABEL: Record<string, string> = {
  queued: '排隊中',
  specifying: '定義規格中',
  searching: '搜尋中',
  fetching: '抓取原文',
  selecting: '挑選段落',
  done: '完成',
  failed: '失敗',
};

export function isResearchActive(status?: string | null) {
  return (
    status === 'queued' ||
    status === 'specifying' ||
    status === 'searching' ||
    status === 'fetching' ||
    status === 'selecting'
  );
}
