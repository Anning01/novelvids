import type { VideoGenerationOptions } from '@/types'

export interface AgentTarget {
  kind: 'asset' | 'variant' | 'scene'
  id: number
}

export interface AgentAttachment {
  kind: 'document' | 'image'
  name: string
  url: string
  key?: string | null
  mime_type?: string | null
}

export interface PromptTargetStatus extends AgentTarget {
  pending_constraints: { id: number; content: string }[]
}

export interface AgentChangeItem {
  kind: AgentTarget['kind'] | 'chapter' | 'project'
  target_id: number
  asset_id?: number | null
  target_label?: string | null
  before: Record<string, unknown>
  after: Record<string, unknown>
  after_version: string
  operation?: 'create' | 'update' | 'delete'
  chapter_id?: number | null
  recovery?: Record<string, unknown>
}

export interface AgentQueryItem {
  kind: AgentTarget['kind'] | 'chapter'
  id: number
  name: string
  asset_id?: number | null
  chapter_id?: number | null
}

export interface AgentQueryResult {
  items: AgentQueryItem[]
  total: number
  has_more: boolean
}

export interface AgentChange {
  id: number
  task_id: string
  changes: AgentChangeItem[]
  reverted_at: string | null
  created_at: string
}

export interface AgentConversation {
  id: number
  novel_id: number
  active_task_id: string | null
  created_at: string
  updated_at: string
  title?: string
}

export interface ProductionReceipt {
  scene_id?: number
  asset_id?: number
  variant_id?: number
  target_kind?: 'asset' | 'variant' | 'scene' | 'chapter'
  target_id?: number
  target_label?: string
  input_images?: string[]
  output_images?: string[]
  output_video?: string
  edit_instruction?: string
  saved?: boolean
  task_id: string
  operation: string
  status: number
  progress?: number
  stage?: string | null
  error?: string | null
  started_at?: string | null
  finished_at?: string | null
  story_review_progress?: { completed: number; total: number }
}

export interface AgentActivityStep {
  id: string
  kind: 'thinking' | 'tool' | 'status'
  tool_name?: string | null
  label: string
  status: 'running' | 'completed' | 'failed'
  detail?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface AgentProgress {
  recovery?: AgentRecovery | null
  activity?: AgentActivityStep[]
  started_at?: string | null
  finished_at?: string | null
}

export interface AgentRecovery {
  can_resume_production?: boolean
  failure_step: string | null
  error_code: string | null
  reusable_count: number
  pending_count: number
  responses_saved: number
  can_resume: boolean
  draft_id?: number | null
}

export interface PendingProduction {
  plan_confirmation?: { task_id: string; revision: string }
  summary?: string
  read_chapters?: string[]
  confirmation_request_id: string
  message: string
  labels: { operation: string; target_label: string; mode?: 'fill_missing' | 'regenerate' | 'revise'; instructions?: string }[]
  intents: ProductionIntent[]
  chapter_id: number | null
  targets: AgentTarget[]
  write_scope: 'selected' | 'chapter' | 'project' | 'read_only'
  model_config_id: number | null
}

export interface AgentMessage extends AgentProgress {
  pending_production?: PendingProduction | null
  production?: ProductionReceipt[]
  attachments?: AgentAttachment[]
  id: number
  role: 'user' | 'assistant'
  content: string
  task_id: string
  status: number
  changes: AgentChange[]
  usage: Record<string, unknown>
  created_at: string
  query_results?: AgentQueryResult[]
}

export interface AgentRun extends AgentProgress {
  background?: boolean
  pending_production?: PendingProduction | null
  production?: ProductionReceipt[]
  task_id: string
  conversation_id: number
  status: number
  content: string
  error_message: string | null
  changes: AgentChange[]
  usage: Record<string, unknown>
  event_count: number
  query_results?: AgentQueryResult[]
}

export interface AgentCapabilities {
  enabled: boolean
  can_write: boolean
  max_targets: number
  models: { id: number; name: string; model: string; concurrency: number; pricing?: Record<string, unknown> | null; group_id?: number | null; group_key?: string | null; group_name?: string | null; group_multiplier?: number | null; is_default?: boolean; sort_order?: number | null; popularity_tag?: string | null }[]
}

export interface StoryboardProductionOptions {
  skill_id?: number | null
  shot_duration_max?: number | null
  video_model_config_id?: number | null
  generate_blocking_maps?: boolean | null
  sheet_model_config_id?: number | null
}

export interface ProductionIntent {
  operation: 'story' | 'assets' | 'image' | 'storyboard' | 'remake' | 'video' | 'compose' | 'prepare_export' | 'enhance_export'
  enhancement?: { model_config_id: number; source_sha256: string; quote_version: string } | null
  target_id: number
  request_id: string
  media_model_config_id?: number | null
  variant_id?: number | null
  video_options?: Partial<VideoGenerationOptions> | null
  storyboard_options?: StoryboardProductionOptions | null
  replace_existing?: boolean
}

export interface AgentRunInput {
  resume_from_task_id?: string
  plan_confirmation?: { task_id: string; revision: string }
  production_intents?: ProductionIntent[]
  request_id: string
  message: string
  chapter_id: number | null
  model_config_id: number | null
  skill_id?: number | null
  skill_task?: 'story' | 'screenplay' | 'assets' | 'storyboard' | 'image' | 'video' | null
  targets: AgentTarget[]
  focus_targets?: AgentTarget[]
  attachments?: AgentAttachment[]
  workspace_context?: { phase: 'script' | 'settings' | 'storyboard' | 'video' } | null
  write_scope?: 'selected' | 'chapter' | 'project' | 'read_only'
}

export interface AgentConfiguration {
  runtime?: 'deepagents' | 'pydantic_ai'
  enabled: boolean
  request_limit: number | null
  tool_calls_limit: number | null
  max_targets: number
  timeout_seconds: number | null
  max_context_characters: number | null
  working_input_tokens?: number
  compaction_trigger_ratio?: number
  compaction_target_ratio?: number
  summary_output_tokens?: number
  summary_timeout_seconds?: number | null
  context_page_characters?: number
  history_runs: number
  max_output_tokens: number | null
  total_tokens_limit: number | null
}
