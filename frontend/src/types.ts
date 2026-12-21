export type DifficultyLevel = 'beginner' | 'intermediate' | 'advanced' | 'expert';
export type CognitiveStage = 'unread' | 'read' | 'understood' | 'explained' | 'applied' | 'mastered';
export type SourceStatus = 'verified_pack' | 'user_outline' | 'ai_draft_unverified';
export type DimensionKey =
  | 'conceptual'
  | 'mechanism'
  | 'analytical'
  | 'practical'
  | 'problem_solving'
  | 'retention';

export type MentorCommand =
  | 'free'
  | 'start_learning'
  | 'diagnose_prereqs'
  | 'explain'
  | 'feynman_check'
  | 'quiz'
  | 'challenge'
  | 'review'
  | 'roadmap'
  | 'deep_dive'
  | 'generate_widget'
  | 'capstone_viva';

export interface DimensionScore {
  dimension: DimensionKey;
  label_en: string;
  label_zh: string;
  score: number;
  evidence_quote: string;
  reasoning: string;
  source: string;
  updated_at: string;
  avg_all_concepts?: number;
  avg_engaged_concepts?: number;
  engaged_count?: number;
  total_concepts?: number;
}

export interface ReferenceDoc {
  chapters: string;
  title: string;
  focus: string;
}

export interface CapstoneQuestion {
  id?: string;
  question: string;
  rubric_focus?: string;
  related_chapters?: number[];
}

export interface Prerequisite {
  id: string;
  topic_id: string;
  title: string;
  description: string;
  status: 'unknown' | 'known' | 'gap' | 'remediated';
  diagnostic_note: string;
  order_idx: number;
}

export interface FeynmanNote {
  id: string;
  title: string;
  content: string;
  created_at: string;
  updated_at: string;
}

export interface Concept {
  id: string;
  topic_id: string;
  parent_concept_id: string | null;
  depth: number;
  slug: string;
  chapter_num: number;
  chapter_title: string;
  order_idx: number;
  title: string;
  summary: string;
  analogy: string;
  core_mechanisms: string[];
  scope_exclusions: string[];
  context_links: string[];
  practical_applications: string[];
  common_misconceptions: string[];
  learning_objectives: string[];
  depends_on: string[];
  reference_hint: string;
  blueprint_status: '' | 'draft' | 'auto' | 'edited';
  stage: CognitiveStage;
  difficulty: DifficultyLevel;
  srs_step: number;
  srs_interval_days: number;
  next_review_at: string | null;
  last_reviewed_at: string | null;
  is_due: boolean;
  feynman_note: string;
  feynman_notes: FeynmanNote[];
  explain_article?: string;
  explain_updated_at?: string;
  obsidian_note_path?: string;
  obsidian_mtime_ns?: number;
  source_status: SourceStatus;
  dimension_scores: Record<DimensionKey, DimensionScore>;
  updated_at: string;
}

export interface Misconception {
  id: string;
  topic_id: string;
  concept_id: string | null;
  description: string;
  evidence_quote: string;
  status: 'active' | 'resolved';
  resolution_note: string;
  created_at: string;
  resolved_at: string | null;
}

export interface UnresolvedQuestion {
  id: string;
  topic_id: string;
  concept_id: string | null;
  question: string;
  status: 'open' | 'answered';
  answer_note: string;
  created_at: string;
}

export interface SavedWidget {
  id: string;
  topic_id: string;
  concept_id: string | null;
  slug: string;
  title: string;
  description: string;
  html_content: string;
  source: 'verified_pack' | 'ai_generated';
  pinned: boolean;
  created_at: string;
}

export interface AssessmentAudit {
  id: string;
  topic_id: string;
  concept_id: string | null;
  message_id: string | null;
  assessor_model: string;
  summary: string;
  applied_changes: {
    dimension_updates?: Array<{
      dimension: string;
      old_score: number;
      new_score: number;
      proposed_score: number;
      clamped: boolean;
      evidence_quote: string;
      reasoning: string;
    }>;
    rejected_updates?: Array<{
      dimension: string;
      proposed: number;
      reason: string;
      evidence_quote: string;
    }>;
    stage_change?: { from: string; to: string } | null;
    difficulty_change?: { from: string; to: string } | null;
    new_misconceptions?: Array<{ id: string; description: string; evidence_quote: string }>;
    resolved_misconceptions?: string[];
    new_unresolved_questions?: Array<{ id: string; question: string }>;
    suggested_subunits?: Array<{
      title: string;
      summary: string;
      reason: string;
      evidence_quote: string;
    }>;
    prerequisite_updates?: Array<{ id: string; from: string; to: string }>;
    review_recorded?: {
      recall_score: number;
      interval_days: number;
      next_review_at: string;
      retention_score: number;
    } | null;
  };
  status: 'applied' | 'vetoed' | 'skipped' | 'failed';
  created_at: string;
}

export interface TopicSummary {
  id: string;
  slug: string;
  title: string;
  domain: string;
  characteristics: string[];
  dimension_weights: Record<DimensionKey, number>;
  description: string;
  difficulty: DifficultyLevel;
  source_status: SourceStatus;
  reference_docs: ReferenceDoc[];
  capstone_questions: CapstoneQuestion[];
  obsidian_folder?: string;
  created_at: string;
  updated_at: string;
  stats?: {
    total_concepts: number;
    learned_concepts: number;
    mastered_concepts: number;
    due_reviews: number;
  };
  dimension_scores: Record<DimensionKey, DimensionScore>;
}

export interface TopicDetail extends TopicSummary {
  prerequisites: Prerequisite[];
  concepts: Concept[];
  misconceptions: Misconception[];
  unresolved_questions: UnresolvedQuestion[];
  widgets: SavedWidget[];
  recent_audits: AssessmentAudit[];
  obsidian?: ObsidianTopicLinks;
}

export interface ChatMessage {
  id: string;
  topic_id: string;
  concept_id: string | null;
  role: 'user' | 'mentor' | 'system';
  command: string;
  strategy_tags: string[];
  content: string;
  thoughts: string;
  closed_book: boolean;
  created_at: string;
}

export interface DueReviewItem {
  concept_id: string;
  topic_id: string;
  topic_title: string;
  topic_domain: string;
  chapter_num: number;
  title: string;
  stage: CognitiveStage;
  srs_step: number;
  srs_interval_days: number;
  next_review_at: string;
  last_reviewed_at: string | null;
  is_due: boolean;
  overdue_days: number;
  retention_score: number;
}

export interface MetaInfo {
  domains: string[];
  characteristics: string[];
  strategies: string[];
  dimensions: Array<{ key: DimensionKey; en: string; zh: string }>;
  whisper_available: boolean;
  settings: {
    teacher_model: string;
    assessor_model: string;
    voice_mode: 'whisper' | 'webspeech' | 'auto';
  };
  security: {
    acp_sandbox: boolean;
    permission_policy: string;
    denied_permission_count: number;
    teacher_alive: boolean;
    assessor_alive: boolean;
  };
  obsidian?: {
    enabled: boolean;
    base_url: string;
    graph_url: string;
  };
}

export interface AgyModel {
  id: string;
  name: string;
}

export interface LayoutSnapshotItem {
  id: string;
  parent_concept_id: string | null;
  order_idx: number;
  depth: number;
  chapter_num: number;
  chapter_title: string;
  depends_on: string[];
}

export interface SubunitReorgChange {
  id: string;
  title: string;
  old_parent_id: string | null;
  new_parent_id: string | null;
  old_depth: number;
  new_depth: number;
  old_order_idx: number;
  new_order_idx: number;
}

export interface SubunitReorgResult {
  summary: string;
  total_subunits: number;
  changed_count: number;
  reparented_count: number;
  reordered_count: number;
  changes: SubunitReorgChange[];
  previous_layout: LayoutSnapshotItem[];
  concepts: Concept[];
}

// ---------------- NotebookLM-style per-unit sources ----------------
export type ResearchStatus = 'queued' | 'specifying' | 'searching' | 'fetching' | 'selecting' | 'done' | 'failed';

export interface UnitSource {
  id: string;
  topic_id: string;
  concept_id: string;
  seq: number;
  label: string; // "S1"
  kind: 'web' | 'pdf' | 'text';
  origin: 'auto' | 'user';
  title: string;
  url: string;
  domain: string;
  tier: number; // 1 official .. 4 community
  status: 'ready' | 'failed';
  enabled: boolean;
  relevance: number; // 0..3
  note: string;
  error: string;
  char_count: number;
  chunk_count?: number;
  selected_count?: number;
  meta: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface SourceChunk {
  id: string;
  idx: number;
  heading: string;
  text: string;
  selected: boolean;
}

export interface ResearchJob {
  concept_id: string;
  topic_id: string;
  status: ResearchStatus;
  message: string;
  queries: string[];
  candidates_count: number;
  sources_added: number;
  started_at: string | null;
  finished_at: string | null;
  updated_at: string;
}

export interface UnitSourceOverview {
  source_count: number;
  enabled_count: number;
  research_status?: ResearchStatus;
  research_message?: string;
}

// ---------------- Shaodian / Obsidian Two-Way Sync ----------------
export interface ObsidianTopicLinks {
  enabled: boolean;
  folder: string;
  moc_path: string;
  moc_exists: boolean;
  moc_url: string;
  graph_url: string;
  tag_url: string;
}

export interface ObsidianConceptLinks {
  enabled: boolean;
  note_path: string;
  file_exists: boolean;
  note_url: string;
  explain_url: string;
  feynman_url: string;
  moc_url: string;
  graph_url: string;
}

export interface ObsidianConceptSyncResult {
  synced: boolean;
  changed: boolean;
  changed_fields: string[];
  concept: Concept;
  links: ObsidianConceptLinks;
}

export interface ObsidianTopicSyncResult {
  synced: boolean;
  total: number;
  pulled: number;
  pushed: number;
  links: ObsidianTopicLinks;
}
