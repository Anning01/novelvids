export enum AssetTypeEnum { PERSON = 1, SCENE = 2, ITEM = 3, PRODUCT = 4, STYLE = 5 }
export enum TaskStatusEnum { PENDING = 1, PROCESSING = 2, COMPLETED = 3, FAILED = 4, CANCELLED = 5, QUEUED = 6 }
export interface AutoEnhancement { config_version?: string | null; model_config_id: number; resolution: '720p' | '1080p' | '2k' | '4k' }
export interface AutoAudioEnhancement { enabled: boolean; model_config_id?: number | null; output_format?: 'wav' | 'mp3' | 'ogg_opus'; sample_rate?: number }
export interface VideoDefaults { model_config_id: number; resolution: string; aspect_ratio: string; output_format?: string | null; return_last_frame: boolean; auto_enhancement: AutoEnhancement | null; auto_audio_enhancement?: AutoAudioEnhancement | null }

export type ProjectVideoDefaults = Omit<VideoDefaults, 'model_config_id'> & { model_config_id?: number | null }

export interface WorkbenchCapabilities {
  upload_media: boolean
  generate_asset: boolean
  generate_video: boolean
  apply_watermark: boolean
  compose_video: boolean
  prompt_editors?: Array<{
    editor_key: string
    node_kind: 'asset' | 'shot'
    field_key: string
    label: string
    placeholder: string
    hint: string
    allowed_asset_types: string[] | null
    excluded_asset_types: string[] | null
    reference_limits: { image: number; video: number; audio: number }
    allow_prompt_injection: boolean
  }>
  refresh_policy?: {
    poll_interval_ms: number
    poll_max_interval_ms: number
  }
}

export interface NovelMeta {
  active_cover_task_id?: string | null
  episodes_managed?: boolean
  shot_duration_max?: number; audiovisual_guidance?: string | null
  storyboard_enabled?: boolean
  video_generation_defaults?: ProjectVideoDefaults | null
  id: number
  name: string
  author?: string
  description?: string
  cover?: string
  cover_thumbnail?: string | null
  cover_preview?: string | null
  total_chapters?: number
  tags?: string[] | null
  style_key?: string | null
  workflow_kind?: 'script' | 'remake'
  aspect_ratio?: string | null
  resolution?: string | null
  custom_style_prompt?: string | null
  video_model_config_id?: number | null
  narrator_audio_reference_id?: number | null
  storyboard_strategy?: string | null
  storyboard_setting?: string | null
  content_length: number
  created_at: string
  updated_at: string
}
export interface StoryboardStrategy { key: string; name: string; description: string; is_default: boolean }
export interface Novel {
  episodes_managed?: boolean; shot_duration_max?: number; audiovisual_guidance?: string | null; storyboard_enabled?: boolean; video_generation_defaults?: ProjectVideoDefaults | null; id: number; name: string; author?: string; style_key?: string | null; workflow_kind?: 'script' | 'remake'; aspect_ratio?: string | null; resolution?: string | null; custom_style_prompt?: string | null; video_model_config_id?: number | null; narrator_audio_reference_id?: number | null; description?: string; cover?: string; cover_thumbnail?: string | null; cover_preview?: string | null; total_chapters?: number; content?: string; tags?: string[] | null; story_outline?: string | null; project_type?: string | null; project_setting?: string | null; storyboard_strategy?: string | null; storyboard_setting?: string | null; created_at: string; updated_at: string }
export interface ProjectProduction {
  chapter_count: number
  storyboard_chapter_count: number
  completed_episode_count: number
  pending_composition_count?: number
  finished_seconds?: number
  unknown_finished_duration_count?: number
  completed_shot_count: number
  shot_count: number
  asset_count: number
  video_seconds: number
  unknown_duration_count: number
  latest_episode_number: number | null
  latest_activity_at: string
  state: 'not_started' | 'in_progress' | 'ready'
}
export interface ProjectOverviewItem extends Novel {
  remake?: {
    source_count: number
    analyzed_count: number
    source_duration_seconds?: number
    source_resolution?: string | null
    source_filename?: string | null
  } | null
  portfolio_status?: 'private' | 'pending' | 'public' | 'withdrawn' | null
  portfolio_featured?: boolean
  production: ProjectProduction
  clip?: { kind?: 'image' | 'gif' | 'video' | null; resolution?: string | null; preview?: string | null; thumbnail?: string | null } | null
}
export type EpisodeSegmentState = 'ready' | 'active' | 'failed' | 'pending'
export type EpisodeProgressState = 'finished' | 'ready_to_compose' | 'generating' | 'failed' | 'in_progress' | 'not_started'
export interface EpisodeExportSummary {
  id: number
  revision: number | null
  completed_at: string
  duration: number | null
  width: number | null
  height: number | null
  fps: number | null
  published: boolean
}
export interface ProjectEpisodeSummary {
  chapter_id: number
  number: number
  title: string
  has_content: boolean
  has_script: boolean
  shot_count: number
  ready_shot_count: number
  active_shot_count: number
  failed_shot_count: number
  duration_seconds: number
  segments: EpisodeSegmentState[]
  state: EpisodeProgressState
  latest_export: EpisodeExportSummary | null
}
export interface ProjectEpisodesOverview {
  novel_id: number
  asset_count: number
  completed_episode_count: number
  total_chapter_count: number
  failed_shot_total: number
  active_shot_total: number
  portfolio_status?: 'private' | 'pending' | 'public' | 'withdrawn' | null
  portfolio_featured?: boolean
  portfolio_featured_order?: number
  portfolio_revision?: number
  episodes: ProjectEpisodeSummary[]
}
export interface ProjectOverviewSummary {
  finished_seconds?: number
  unknown_finished_duration_count?: number
  project_count: number
  chapter_count: number
  asset_count: number
  video_seconds: number
  unknown_duration_count: number
}
export interface ProjectOverview { items: ProjectOverviewItem[]; summary: ProjectOverviewSummary }
export interface EpisodePacing {
  preset: 'compact' | 'fast' | 'smart' | 'slow' | 'detailed'
  max_seconds?: number | null
}

export interface Chapter { episode_pacing?: EpisodePacing | null; id: number; novel_id: number; number: number; name: string; content?: string; screenplay?: string | null; status?: TaskStatusEnum; workflow_status?: number; created_at: string; updated_at: string }
export interface AssetVariant { id: number; asset_id: number; name: string; description?: string; base_traits?: string; chapter_numbers?: number[]; images: string[]; image_thumbnails?: Array<string | null>; image_previews?: Array<string | null>; metadata?: Record<string, unknown>; created_at: string; updated_at: string }
export interface AssetVariantDraft { id: number | null; name: string; description: string; chapter_numbers: number[]; is_new: boolean }
export interface Asset { id: number; novel_id: number; asset_type: AssetTypeEnum; canonical_name: string; aliases?: string[]; description?: string; base_traits?: string; main_image?: string; main_image_thumbnail?: string | null; main_image_preview?: string | null; angle_image_1?: string; angle_image_1_thumbnail?: string | null; angle_image_1_preview?: string | null; angle_image_2?: string; angle_image_2_thumbnail?: string | null; angle_image_2_preview?: string | null; image_source?: number; metadata?: Record<string, unknown>; is_global?: boolean; source_chapters?: number[]; last_updated_chapter?: number; variants?: AssetVariant[]; created_at: string; updated_at: string }
export interface AssetGenerationReferenceBinding { asset_id?: number; variant_id?: number | null; image_number: number; name: string }
export interface AssetGenerationRecord { id: string; status: TaskStatusEnum; is_current?: boolean; images: string[]; image_thumbnails?: Array<string | null>; image_previews?: Array<string | null>; error_message?: string; model?: string; clarity?: string; aspect_ratio?: string; output_format?: string; reference_images?: string[]; image_reference_bindings?: AssetGenerationReferenceBinding[]; created_at: string; finished_at?: string }
export interface AssetActiveGeneration { asset_id: number; variant_id?: number | null; task_id: string; status: TaskStatusEnum }
export interface AssetReferencePromptPreview { prompt: string; prompt_language: 'zh' | 'en' }
export interface AssetMergeResult { asset: Asset; removed_asset_id: number; data_source_asset_id: number; image_source_asset_id?: number; summary: string[] }
export interface Scene { blocking_reference?: (VideoReferenceMedia & {rules: Record<string, {line: string; headings: string[]}>}) | null; storyboard_binding_rules?: Record<string, {line: string; headings: string[]}> | null; id: number; chapter_id?: number; sequence: number; description?: string; prompt?: string; prompt_params?: Record<string, unknown>; metadata?: Record<string, unknown>; duration?: number; status?: TaskStatusEnum; asset_ids?: number[]; assets?: Asset[]; created_at: string; updated_at: string }
export interface Video { id: number; scene_id: number; model_type: number; url?: string; external_task_id?: string; status: TaskStatusEnum; progress?: number; metadata?: Record<string, unknown>; created_at: string; updated_at: string }
export interface VideoMergeResult { chapter_id: number; merged_url: string; poster_url?: string | null; poster_thumbnail_url?: string | null; video_count: number; total_duration: number }
export interface WorkbenchProjectConfig {
  storyboard_enabled?: boolean
  workflow_kind: 'script' | 'remake'
  aspect_ratio?: string | null
  resolution?: string | null
  style_key?: string | null
  custom_style_prompt?: string | null
}
export interface WorkbenchRemakeTask {
  id: string
  status: TaskStatusEnum
  stage?: string | null
  progress: number
  error_message?: string | null
  created_at: string
  updated_at: string
}
export interface WorkbenchRemakeSource {
  id: number
  episode_number: number
  source_kind: 'upload' | 'history'
  media_url: string
  original_filename: string
  mime_type?: string | null
  size_bytes: number
  duration_seconds: number
  width: number
  height: number
  media_status: 'ready' | 'processing' | 'completed' | 'failed'
  analysis_task?: WorkbenchRemakeTask | null
}
export interface WorkbenchBootstrap {
  canvas_layout?: Record<string, unknown> | null
  chapter: Chapter
  project_config?: WorkbenchProjectConfig
  remake_source?: WorkbenchRemakeSource | null
  assets: Asset[]
  scenes: Scene[]
  videos: Record<number, Video[]>
}
export interface AiTask {
  id: string
  task_type: number
  status: TaskStatusEnum
  request_params?: Record<string, unknown>
  response_data?: Record<string, unknown>
  error_message?: string
  stage?: string | null
  progress?: number
  started_at?: string
  finished_at?: string
  created_at: string
  updated_at?: string
}
export type ImageApiProtocol = 'novelvids' | 'openai_compatible' | 'openrouter_compatible' | 'volcengine_ark' | 'minimax' | 'autodl' | 'guangying' | 'dashscope' | 'volcengine_mediakit' | 'volcengine_openspeech' | 'mimo_voice_design' | 'wenew_erasure' | 'volcengine_seed_audio'
export type ImageModelType = 'seedream_5_5' | 'seedream_5_lite' | 'seedream_5_pro' | 'seedream_5_flash' | 'gpt_image_2' | 'gpt_image_2_5' | 'gpt_image_2_6' | 'gpt_image_2_6_sunburst' | 'gpt_image_2_6_flare' | 'nano_banana_pro' | 'grok_imagine_image' | (string & {})
export interface ImageGenerationCapabilities { sizes?: Record<string, string[]>; clarities: string[]; aspect_ratios: string[]; output_formats: string[]; generation_counts: number[]; default_clarity: string; default_aspect_ratio: string; default_output_format: string; default_generation_count: number; frame_counts?: number[]; default_frame_count?: number; frame_duration_ms_min?: number; frame_duration_ms_max?: number; frame_duration_ms_step?: number; default_frame_duration_ms?: number; clarities_by_format?: Record<string, string[]>; max_reference_images?: number | null; reference_image_max_size_mb?: number | null }
export interface ImageGenerationModel { config_id: number; name: string; model: string; model_type: ImageModelType; concurrency: number; pricing?: ModelPricing | null; group_id?: number | null; group_key?: string | null; group_name?: string | null; group_multiplier?: number | null; group_description?: string | null; is_default?: boolean; sort_order?: number | null; popularity_tag?: string | null; capabilities: ImageGenerationCapabilities }
export type VideoGenerationModelType = 'seedance_2' | 'seedance_2_fast' | 'seedance_2_mini' | 'seedance_2_5' | 'seedance_2_5_flash' | 'minimax_h3' | 'minimax_h3_autodl' | 'guangying_100' | 'wan_3' | 'happywan'
export interface VideoGenerationOptions {
  auto_enhancement?: AutoEnhancement | null
  auto_audio_enhancement?: AutoAudioEnhancement | null
  generation_mode?: 'reference' | 'keyframes'
  first_frame_url?: string
  last_frame_url?: string
  resolution?: string
  aspect_ratio?: string
  duration?: number
  output_format?: string
  generate_audio?: boolean
  return_last_frame?: boolean
  reference_media?: VideoReferenceMedia[]
}
export interface VideoReferenceMedia { library_resource_id?: number | null; mention_name?: string | null; type: 'image' | 'video' | 'audio'; url: string; mention_url?: string; name?: string; content_type?: string; size_bytes?: number; width?: number; height?: number; duration?: number; fps?: number; codec?: string; source?: string; source_scene_id?: number; source_video_id?: number }
export interface VideoInputImageReference {
  number: number
  url: string
  label: string
  source: 'asset' | 'upload'
  assetId?: number
  mediaIndex?: number
  assetImageIndex?: number
}
export interface VideoGenerationCapabilities {
  resolutions: string[]
  aspect_ratios: string[]
  aspect_ratios_by_mode: Record<string, string[]>
  output_formats: string[]
  generation_modes: string[]
  duration_choices?: number[]
  duration_min: number
  duration_max: number
  duration_max_by_resolution?: Record<string, number>
  supports_auto_duration: boolean
  supports_audio: boolean
  supports_return_last_frame: boolean
  max_reference_images: number | null
  max_reference_videos: number | null
  max_reference_audios: number | null
  max_total_references?: number | null
  reference_audio_without_output_toggle?: boolean
  reference_video_duration_max: number
  reference_video_total_duration_max: number
  reference_audio_duration_max: number
  reference_audio_total_duration_max: number
  reference_audio_duration_min?: number
  max_request_size_mb?: number | null
  supports_audio_data_uri?: boolean
  supports_temporary_file_upload?: boolean
  input_output_video_duration_max?: number | null
  reference_video_side_min?: number | null
  reference_video_side_max?: number | null
  reference_image_formats: string[]
  reference_video_formats: string[]
  reference_video_codecs: string[]
  reference_video_audio_codecs: string[]
  reference_video_resolutions: string[]
  reference_image_max_size_mb: number | null
  reference_video_max_size_mb: number | null
  reference_audio_max_size_mb?: number | null
  reference_media_duration_min: number
  reference_media_ratio_min: number
  reference_media_ratio_max: number
  reference_media_side_min: number
  reference_media_side_max: number
  reference_video_pixels_min: number
  reference_video_pixels_max: number
  reference_video_fps_min: number
  reference_video_fps_max: number
  default_resolution: string
  default_aspect_ratio: string
  default_output_format: string
  default_generate_audio: boolean
}
export interface VideoGenerationModel { config_id: number; name: string; model: string; model_type: string; concurrency: number; pricing?: ModelPricing | null; group_id?: number | null; group_key?: string | null; group_name?: string | null; group_multiplier?: number | null; group_description?: string | null; is_default?: boolean; sort_order?: number | null; popularity_tag?: string | null; optimizer_skill?: string | null; capabilities: VideoGenerationCapabilities }
export interface ModelPricing {
  type: 'text' | 'image' | 'video' | 'media_processing' | 'asr' | 'voice_design' | 'remove_watermark' | 'remove_subtitles' | 'audio_enhancement' | 'drama_dubbing'
  currency: string
  input_price_per_1m?: number
  cache_input_price_per_1m?: number
  output_price_per_1m?: number
  price_per_minute?: number
  price_per_second?: number
  prices?: Record<string, number>
  input_image?: { first_free: number; price_per_image: number }
  video_reference_prices?: Record<string, number>
  reference_video_rounding?: 'nearest_second'
  reference_video_free?: boolean
  billing_unit?: 'pixel_tier' | 'token' | 'second' | 'per_video' | 'minute'
  tiers?: Array<{ short_side_max: number; fps_max: number; price: number }>
  discount?: number
  discount_description?: string
  local_pricing_override?: boolean
}
export interface GenerationCapabilities {
  text_pricing?: Record<string, ModelPricing>
  audio_recognition?: { base_url: string; model: string; api_protocol: ImageApiProtocol; pricing: ModelPricing }
  media_processing?: { base_url: string; model: string; api_protocol: ImageApiProtocol; processing_options: Record<string, unknown>; pricing: ModelPricing; resolutions?: Array<{ value: string; short_side: number }> }
  image: Record<string, string[]>
  image_protocols?: Partial<Record<ImageModelType, ImageApiProtocol[]>>
  video: Record<string, string[]>
  video_protocols?: Partial<Record<VideoGenerationModelType, Array<{ value: ImageApiProtocol; label: string; resolutions: string[] }>>>
  video_pricing?: Partial<Record<VideoGenerationModelType, ModelPricing>>
}
export interface AiModelConfig { id: number; task_type: number; task_types?: number[]; name: string; base_url?: string; api_key?: string; model?: string; api_protocol: string; image_model_type?: ImageModelType | null; video_model_type?: string | null; is_active: boolean; is_default?: boolean; sort_order?: number | null; popularity_tag?: string | null; local_enabled?: boolean; local_pricing_override?: boolean; platform_pricing?: ModelPricing | null; group_id?: number | null; group_key?: string | null; group_name?: string | null; group_multiplier?: number | null; group_description?: string | null; concurrency: number; supports_json_output: boolean; supports_tool_calls?: boolean; supports_strict_output?: boolean; schema_in_prompt?: boolean; text_api?: 'chat_completions' | 'responses'; max_context_characters?: number | null; thinking?: string | null; reasoning_effort?: string | null; max_tokens?: number | null; pricing?: ModelPricing | null; processing_options?: Record<string, unknown> | null; scope?: 'official' | 'team' | 'studio_platform'; team_id?: number | null; created_at: string; updated_at: string }
export interface GeneralConfig { id: number; prompt_language: 'zh' | 'en'; created_at: string; updated_at: string }
export interface AudioReference { id: number; nickname: string; gender: string; audio_url: string; avatar_url: string; asset_id: string; source?: 'system' | 'upload'; duration?: number | null; team_id?: number | null; is_active: boolean; created_at: string; updated_at: string }
export interface ProjectVoiceVideoSource { video_id: number; chapter_id: number; chapter_number: number; chapter_name: string; scene_id: number; scene_sequence: number; scene_description: string; version_number: number; is_current: boolean; tag: string; video_url: string; duration: number | null }
export interface DigitalHuman { id: number; country: string; age: number; gender: string; occupation: string; asset_id: string; image_url: string; is_active: boolean; created_at: string; updated_at: string }
export interface EnumItem {
  value: number
  label: string
  description?: string
  searchKeywords?: string
  groupKey?: string
  groupName?: string
  groupPillLabel?: string
  discountBadge?: string
  discountTone?: 'emerald' | 'sky' | 'amber' | 'neutral'
  discountSort?: number
  billingModeBadge?: string
  pricingDetail?: string
  perkNote?: string
  priceBadge?: string
  isDefault?: boolean
  popularityBadge?: string
  popularityTone?: 'hot' | 'popular' | 'recommended'
}
export interface ConfigEnumItem { value: string | number; label: string; name?: string }
export interface AllEnums {
  task_status: EnumItem[]
  asset_type: EnumItem[]
  image_source: EnumItem[]
  workflow_status: EnumItem[]
  ai_task_type: EnumItem[]
  video_model_type: ConfigEnumItem[]
  image_model_type: ConfigEnumItem[]
  [key: string]: ConfigEnumItem[]
}
export interface PaginationResponse<T> {
  code: number
  message: string
  data: {
    items: T[]
    pagination: { total: number; page: number; page_size: number; pages: number }
    member_limit?: number | null
    summary?: Record<string, unknown> | null
  }
}
export interface SingleResponse<T> { code: number; message: string; data: T }

export interface RemakeCapabilities {
  shot_duration?: { default: number; minimum: number; maximum: number }
  analysis_models: Array<{ id: number; name: string; model?: string; pricing?: ModelPricing | null; group_id?: number | null; group_key?: string | null; group_name?: string | null; group_multiplier?: number | null; is_default?: boolean; sort_order?: number | null; popularity_tag?: string | null }>
  media: { extensions: string[]; max_bytes: number; max_duration_seconds: number }
  aspect_ratios: string[]
  resolutions: string[]
  styles: VisualStyleItem[]
  episode_patterns?: string[]
  source_modes: Record<'single_upload' | 'folder_upload' | 'history', boolean>
}
export interface RemakeUpload {
  upload_token: string
  storage_provider: 'local' | 'aliyun' | 's3' | 'hybrid' | 'oss'
  object_key: string
  original_filename: string
  mime_type?: string | null
  size_bytes: number
  duration_seconds: number
  width: number
  height: number
  container_format: string
  checksum: string
  status: 'uploading' | 'validating' | 'ready' | 'failed' | 'expired' | 'committed'
  expires_at: string
}
export interface RemakeProjectCreate {
  shot_duration_max?: number
  model_config_id?: number
  name: string
  source_mode: 'single_upload' | 'folder_upload' | 'history'
  aspect_ratio: string
  resolution: string
  style_key: string | null
  custom_style_prompt: string | null
  idempotency_key: string
  sources: Array<{ episode_number?: number; upload_token?: string; source_chapter_id?: number }>
}
export interface RemakeHistoryProject {
  id: number
  name: string
  cover?: string | null
  available_episode_count: number
}
export interface RemakeHistoryEpisode {
  chapter_id: number
  episode_number: number
  name: string
  duration_seconds: number
  size_bytes: number
  scene_count: number
  available: boolean
  unavailable_reason?: string | null
}
export interface RemakeProjectCreateResult {
  novel_id: number
  workflow_kind: 'remake'
  entry_path: string
  sources: Array<{
    source_id: number
    chapter_id: number
    episode_number: number
    task_id: string
    status: string
  }>
  warnings?: Array<{ code: string; missing_episode_numbers?: number[] }>
}
export type RemakeAggregateStatus = 'queued' | 'processing' | 'completed' | 'failed' | 'partial_failed'
export interface RemakeProgressTask {
  model_config_id?: number | null
  failed_stage?: string | null
  shot_states?: Record<number, string>
  completed_clips?: number
  total_clips?: number | null
  retryable_clips?: number
  awaiting_platform_result?: boolean
  id: string
  status: TaskStatusEnum
  stage: string
  progress: number
  error_message?: string | null
  updated_at: string
}
export interface RemakeProgressSource {
  saved_scene_count?: number | null
  source_id: number
  chapter_id: number
  episode_number: number
  original_filename: string
  media_status: 'ready' | 'processing' | 'completed' | 'failed'
  task?: RemakeProgressTask | null
}
export interface RemakeProgressSnapshot {
  novel_id: number
  name: string
  aggregate_status: RemakeAggregateStatus
  terminal: boolean
  overall_progress: number
  source_summary: { total: number; queued: number; processing: number; completed: number; failed: number }
  sources: RemakeProgressSource[]
  entry_path: string
  updated_at: string
}

// ---- 登录与团队（AUTH_ENABLED=true 时生效） ----

export type TeamRole = 'admin' | 'creator' | 'viewer'

export interface AuthUser {
  id: number
  username: string
  nickname: string
  bio?: string
  email?: string | null
  avatar_url: string
  is_super_admin: boolean
  created_at?: string
}

export interface Membership {
  team_id: number
  team_name: string
  role: TeamRole
  status?: number
  team_status?: number
  is_owner?: boolean
  total_cost?: number | string
  cost_limit?: number | string | null
  team_balance?: number | string | null
  joined_at?: string
  member_limit?: number | null
}

export interface AuthMe {
  user: AuthUser
  memberships: Membership[]
  is_super_admin: boolean
  total_cost?: number | string
  qiling_bound?: boolean
  owns_team?: boolean
}

export interface LoginAgreementDoc {
  id: string
  title: string
  content_md?: string
}

export interface AuthOAuthProviders {
  wechat?: boolean
  wechat_mode?: 'mp' | 'open' | string
  linuxdo?: boolean
  github?: boolean
  google?: boolean
}

export interface AuthStatus {
  deployment_role?: 'studio' | 'platform'
  enabled: boolean
  provider?: 'password' | 'qiling'
  qiling_enabled?: boolean
  legal_ready?: boolean
  legal_missing?: string[]
  registration_enabled?: boolean
  email_verify_enabled?: boolean
  password_reset_enabled?: boolean
  login_agreement_mode?: 'checkbox' | 'modal' | string
  login_agreements?: LoginAgreementDoc[]
  oauth_providers?: AuthOAuthProviders
}
export interface RegisterInput {
  username?: string
  password: string
  nickname?: string
  invite_token?: string
  email?: string
  email_code?: string
  website?: string
  turnstile_token?: string
}
export interface LoginResult { token: string; user: AuthUser }
export interface QilingAttempt { attempt: string; authorization_url: string; expires_in: number }
export type QilingPoll = { status: 'completed'; session: LoginResult } | { status: 'pending' | 'expired' | 'failed' | 'bound' }

export interface TeamItem {
  id: number
  name: string
  balance: number
  model_config_source: 'official' | 'custom'
  status: number
  member_limit?: number | null
  owner_user_id?: number | null
  owner_username?: string
  member_count: number
  created_at?: string
  updated_at?: string
}

export interface UserItem {
  id: number
  username: string
  nickname: string
  is_super_admin: boolean
  status: number
  created_at?: string
  total_cost?: number | string
  team_count?: number
  owned_teams?: { id: number; name: string; balance: string }[]
}

export type VisualStyleCategory = 'realistic' | '3d' | '2d' | 'custom' | 'auto'

export interface VisualStyleItem {
  key: string
  label: string
  id?: number
  category?: VisualStyleCategory
  source?: 'system' | 'custom'
  thumbnail_url?: string
  feature_image_urls?: string[]
  image_prompt_preview?: string
  video_prompt_preview?: string
}

export interface CustomVisualStylePayload {
  name: string
  image_prompt: string
  video_prompt?: string
  cover_url?: string
  feature_image_urls?: string[]
}

export interface UploadPolicy {
  direct: boolean
  provider?: string
  key?: string
  method?: 'POST' | 'PUT'
  upload_url?: string
  headers?: Record<string, string>
  fields?: Record<string, string>
  public_url?: string
  filename?: string
}
export interface UploadResult {
  filename: string
  original_filename: string
  content_type: string
  file_path: string
  url?: string
  key?: string
  message?: string
  text_content?: string
  chapter_validation?: { valid: boolean; chapter_count: number; text_length: number; message: string } | null
}
export interface OssFinalizeResult {
  filename: string
  url: string
  key: string
  text_content?: string
  chapter_validation?: { valid: boolean; chapter_count: number; text_length: number; message: string } | null
}

export interface UserStats {
  user_count: number
  user_total_cost: number
  team_count: number
  team_balance_total: number
}

export interface MemberItem {
  user_id: number
  username: string
  nickname: string
  role: TeamRole
  status: number
  total_cost: number | string
  cost_limit?: number | string | null
  joined_at?: string | null
}

export interface InviteItem {
  token: string
  team_id: number
  team_name: string
  role: TeamRole
  expires_at: string
}
export interface BillingRecord {
  id: number
  novel_id: number
  task_type: number
  billing_type: 'text' | 'image' | 'video' | 'media_processing' | 'asr' | 'voice_design' | 'remove_watermark' | 'remove_subtitles' | string
  ai_task_id?: string | null
  video_id?: number | null
  model_config_id?: number | null
  model_name?: string | null
  model: string
  model_type?: string | null
  pricing_snapshot?: Record<string, unknown> | null
  usage: Record<string, unknown>
  cost: number
  platform_cost?: string | null
  local_charge?: string | null
  balance_after?: string | number | null
  settlement_status?: 'legacy' | 'pending' | 'settled' | 'review'
  currency: string
  status: number
  duration_seconds?: number | null
  cost_source?: 'balance' | 'team_key' | 'platform_key' | string
  team_id?: number | null
  user_id?: number | null
  created_at: string
  updated_at: string
  record_kind?: 'call' | 'agent_conversation'
  conversation_id?: number | null
  record_count?: number
  turn_count?: number
  statuses?: number[]
  task_display_id?: string | null
  submitted_at?: string | null
  finished_at?: string | null
  progress?: number
  stage?: string | null
  group_id?: number | null
  group_name?: string | null
  preview_kind?: 'video' | 'image' | 'audio' | 'text' | 'conversation' | 'none'
  media_urls?: string[]
  source_media_url?: string | null
  prompt_preview?: string | null
  error_message?: string | null
}

export interface BillingQueryFilters {
  novel_id?: number
  recent_days?: number
  start_date?: string
  end_date?: string
  modality?: string
  group_name?: string
  model_filter?: string
  status_filter?: string
  keyword?: string
}

export interface BillingDailyTrendPoint {
  date: string
  cost: number
  count?: number
  video_cost?: number
  image_cost?: number
  text_cost?: number
  other_cost?: number
}

export interface BillingGroupStat {
  group_id?: number | null
  group_name: string
  cost: number
  record_count: number
}

export interface BillingSummary {
  total_cost: number
  total_records: number
  platform_cost?: string | number
  local_charge?: string | number
  pending_records?: number
  completed_records?: number
  running_records?: number
  failed_records?: number
  avg_duration_seconds?: number | null
  by_billing_type: Array<{ billing_type: string; cost: number; record_count?: number }>
  by_task_type: Array<{ task_type: number; cost: number }>
  by_model: Array<{ model: string; billing_type?: string; group_name?: string | null; cost: number; record_count?: number }>
  by_group?: BillingGroupStat[]
  daily_trend: BillingDailyTrendPoint[]
  available_groups?: Array<{ group_key: string; group_name: string; count: number }>
  available_models?: string[]
}
export interface BillingProject { novel_id: number; novel_name: string; total_cost: number; record_count: number; pending_records?: number }
export interface BillingStatementFilters {
  team_id?: number
  user_id?: number
  start_date?: string
  end_date?: string
  snapshot_id?: number
}
export interface BillingStatementRow {
  id: number
  created_at: string
  team_id: number
  team_name: string
  user_id: number | null
  user_name: string | null
  novel_id: number | null
  novel_name: string | null
  usage_record_id: number | null
  billing_type: string | null
  task_type: number | null
  task_status: number | null
  video_id: number | null
  usage: Record<string, unknown>
  cost: string
  balance_after: string
}
export interface BillingStatement {
  items: BillingStatementRow[]
  pagination: { total: number; page: number; page_size: number; pages: number }
  summary: { total_cost: string; total_transactions: number; team_balance: string | null }
  snapshot_id: number
}
export interface BillingStatementParties {
  teams: Array<{ id: number; name: string }>
  users: Array<{ id: number; name: string }>
}
export interface BillingProjectDetail {
  novel_id: number
  novel_name: string
  total_cost: number
  record_count: number
  by_task_type: Array<{ task_type: number; cost: number }>
}

export interface RechargeOrder {
  id: number
  out_trade_no: string
  team_id: number
  amount: number | string
  payable_amount?: number | string | null
  status: 'pending' | 'paid' | 'expired' | 'closed' | 'failed' | 'refunding' | 'refunded'
  payment_method: string
  code_url?: string | null
  created_at: string
  expires_at?: string | null
}

export interface RechargeOrderDetail extends RechargeOrder {
  transaction_id?: string | null
  paid_at?: string | null
  balance_after?: number | string | null
}

export interface RechargeOrderItem {
  id: number
  out_trade_no: string
  team_id: number
  team_name: string
  user_id: number
  username: string
  nickname: string
  amount: number | string
  payable_amount?: number | string | null
  status: 'pending' | 'paid' | 'expired' | 'closed' | 'failed' | 'refunding' | 'refunded'
  payment_method: string
  code_url?: string | null
  transaction_id?: string | null
  paid_at?: string | null
  expires_at?: string | null
  note?: string
  refund_id?: string | null
  refunded_at?: string | null
  refund_reason?: string | null
  created_at: string
  updated_at?: string | null
}

export interface ShowcaseWork {
  cover_width?: number | null
  cover_height?: number | null
  id: string
  title: string
  cover: string
  video_url: string
  episodes_count: number
  duration: string
  category: string
  tags: string[]
  heat: string
  description: string
  author: string
  novel_id?: number | null
}

export type ErasureKind = 'remove_watermark' | 'remove_subtitles' | 'enhance_video' | 'enhance_audio'
export type ErasureMode = 'auto' | 'regions'
export type ErasureRegionRole = 'regions' | 'force_regions' | 'protect_regions'
export type VideoEnhanceResolution = '720p' | '1080p' | '2k' | '4k'
export type SeedAudioOutputFormat = 'wav' | 'mp3' | 'ogg_opus'
export type AudioPromptIntentPreset = 'auto_foley' | 'clean_dialogue' | 'cinematic_bgm' | 'action_impact'

export interface AudioPromptOptimizePayload {
  source_media_ref?: string | null
  chapter_id?: number | null
  duration_seconds?: number | null
  user_prompt?: string | null
  intent_preset?: AudioPromptIntentPreset
  output_format?: SeedAudioOutputFormat
  sample_rate?: number
}

export type AudioPromptOptimizeEvent =
  | { type: 'step'; step: string; message: string; skill?: string; model_name?: string; has_frames?: boolean }
  | { type: 'thinking'; delta: string }
  | { type: 'output'; delta: string }
  | { type: 'done'; prompt: string; skill: string; used_visual_frames: boolean }
  | { type: 'error'; message: string }

export interface ErasureRegion {
  unit?: 'ratio' | 'px'
  x: number
  y: number
  width: number
  height: number
  start_ms?: number
  end_ms?: number
}

export interface ErasureParams {
  mode?: ErasureMode
  regions?: ErasureRegion[]
  force_regions?: ErasureRegion[]
  protect_regions?: ErasureRegion[]
  resolution?: VideoEnhanceResolution
  source_fps?: number | null
  prompt?: string | null
  intent_preset?: AudioPromptIntentPreset
  initial_wish?: string | null
  chapter_id?: number | null
  agent_model_config_id?: number | null
  output_format?: SeedAudioOutputFormat
  sample_rate?: number
  loudness_rate?: number
  pitch_rate?: number
  parent_task_id?: string | null
}

export interface ErasurePriceTier {
  short_side_max?: number
  fps_max?: number
  resolution?: VideoEnhanceResolution
  max_fps?: number
  price_per_minute: number
}

export interface ErasureModelOption {
  id: number
  name: string
  model: string
  api_protocol: string
  price_per_second: number
  price_per_minute?: number | null
  billing_unit?: 'second' | 'minute'
  discount: number
  discount_description?: string | null
  concurrency: number
  group_id?: number | null
  group_key?: string | null
  group_name?: string | null
  group_multiplier?: number | null
  group_description?: string | null
  is_default?: boolean
  output_resolutions?: VideoEnhanceResolution[]
  input_short_side_min?: number | null
  input_short_side_max?: number | null
  input_long_side_max?: number | null
  input_fps_min?: number | null
  input_fps_max?: number | null
  input_min_short_side?: number | null
  input_max_short_side?: number | null
  input_max_long_side?: number | null
  input_max_fps?: number | null
  max_duration_seconds?: number | null
  price_tiers?: ErasurePriceTier[]
}

export interface ErasureCapabilities {
  kind: ErasureKind
  extensions: string[]
  max_bytes: number
  max_width: number
  max_height: number
  min_duration_seconds?: number | null
  max_duration_seconds?: number | null
  default_prompt?: string | null
  output_formats?: SeedAudioOutputFormat[]
  sample_rates?: number[]
  models: ErasureModelOption[]
}

export interface ErasureUploadResult {
  source_media_ref: string
  source_url?: string
  source_filename: string
  size_bytes: number
  duration_seconds: number
  width: number
  height: number
  fps?: number | null
  poster_url?: string | null
  poster_thumbnail_url?: string | null
  default_audio_prompt?: string | null
  chapter_id?: number | null
}

export interface ErasureHistoryProject {
  id: number
  name: string
  cover?: string | null
  available_episode_count: number
}

export interface ErasureHistoryEpisode {
  chapter_id: number
  episode_number: number
  name: string
  duration_seconds: number
  size_bytes: number
  scene_count: number
  has_export: boolean
  available: boolean
  unavailable_reason?: string | null
}

export interface ErasureTaskCreatePayload {
  kind: ErasureKind
  model_config_id: number
  source_media_ref: string
  source_filename: string
  size_bytes: number
  duration_seconds: number
  width: number
  height: number
  start_immediately?: boolean
  params?: ErasureParams
}

export interface AudioDraftPatchPayload {
  prompt?: string | null
  intent_preset?: AudioPromptIntentPreset | null
  initial_wish?: string | null
  output_format?: SeedAudioOutputFormat | null
  sample_rate?: number | null
  loudness_rate?: number | null
  pitch_rate?: number | null
  agent_model_config_id?: number | null
}

export interface AudioTaskStartPayload {
  model_config_id?: number | null
  prompt: string
  output_format?: SeedAudioOutputFormat | null
  sample_rate?: number | null
  loudness_rate?: number | null
  pitch_rate?: number | null
}

export interface AudioAgentModelOption {
  id: number
  name: string
  model: string
  concurrency: number
  pricing?: Record<string, unknown> | null
  thinking?: boolean | string | null
  reasoning_effort?: string | null
  group_id?: number | null
  group_key?: string | null
  group_name?: string | null
  group_multiplier?: number | null
  group_description?: string | null
  is_default?: boolean
}

export interface AudioAgentCapabilities {
  enabled: boolean
  skill: string
  models: AudioAgentModelOption[]
}

export interface AudioAgentStepItem {
  id: string
  kind: 'thinking' | 'tool' | 'status'
  label: string
  status: 'running' | 'completed' | 'failed'
  detail?: string | null
  started_at?: string | null
  finished_at?: string | null
}

export interface AudioAgentPromptChange {
  id: string
  before: string
  after: string
  reverted: boolean
}

export interface AudioAgentMessage {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: number
  steps?: AudioAgentStepItem[]
  prompt_change?: AudioAgentPromptChange | null
  usage?: Record<string, unknown>
  started_at?: string | null
  finished_at?: string | null
  created_at: string
}

export interface AudioAgentTurnPayload {
  message?: string
  current_prompt?: string | null
  model_config_id?: number | null
  intent_preset?: AudioPromptIntentPreset | null
  auto_initial?: boolean
}

export type AudioAgentStreamEvent =
  | { type: 'user_message'; message: AudioAgentMessage }
  | { type: 'steps'; steps: AudioAgentStepItem[]; started_at?: string }
  | { type: 'prompt_delta'; prompt: string }
  | { type: 'reply_preview'; content: string }
  | { type: 'done'; prompt: string | null; message: AudioAgentMessage }
  | { type: 'error'; message: string }

export interface ErasureTaskItem {
  id: string
  kind: ErasureKind
  status: TaskStatusEnum
  stage: string
  progress: number
  source_filename: string
  source_media_ref: string
  source_url: string
  source_size_bytes: number
  source_duration_seconds: number
  source_width: number
  source_height: number
  result_media_ref?: string | null
  result_url?: string | null
  result_size_bytes?: number | null
  result_width?: number | null
  result_height?: number | null
  result_duration_seconds?: number | null
  poster_url?: string | null
  poster_thumbnail_url?: string | null
  source_poster_url?: string | null
  source_poster_thumbnail_url?: string | null
  model_config_id?: number | null
  model_name?: string | null
  estimated_cost: number
  actual_cost?: number | null
  price_per_second?: number | null
  discount?: number | null
  params?: ErasureParams | null
  root_task_id?: string | null
  parent_task_id?: string | null
  version_number?: number
  error_message?: string | null
  created_at: string
  updated_at: string
  finished_at?: string | null
}

export interface PublicLegalSoftwareInfo {
  site_name: string
  site_short_name: string
  site_subtitle: string
  product_type: string
  capabilities: string
  ip_ownership_summary: string
  version: string
  site_url: string
  site_logo: string
  contact_info: string
  icp_beian: string
  updated_at: string
}

export interface PublicLegalDocumentItem {
  id: string
  title: string
  content_md: string
  public_url: string
}

export interface PublicLegalDocumentsPayload {
  software: PublicLegalSoftwareInfo
  documents: PublicLegalDocumentItem[]
}

export interface PublicSystemSettings {
  site_name: string
  site_short_name: string
  site_subtitle: string
  page_title: string
  site_url: string
  api_endpoint: string
  site_logo: string
  prompt_language: 'zh' | 'en' | string
  contact_info: string
  doc_url: string
  icp_beian: string
  login_agreement_enabled: boolean
  login_agreement_mode: 'checkbox' | 'modal' | string
  login_agreement_updated_at: string
  login_agreements: LoginAgreementDoc[]
  registration_enabled: boolean
  email_verify_enabled: boolean
  password_reset_enabled: boolean
  turnstile_enabled?: boolean
  turnstile_site_key?: string
  oauth_providers: AuthOAuthProviders
  payment_enabled: boolean
  payment_methods: string[]
  payment_min_amount: number
  payment_max_amount: number
  payment_quick_amounts: number[]
  release_banner_enabled?: boolean
  team_model_config_enabled?: boolean
}

export interface PlatformModelSummary {
  team_model_config_enabled: boolean
  official_active_count: number
  official_active_task_groups: number[][]
}

export interface StudioReleaseLatest {
  online: boolean
  version: string
  required: string[]
  summary: string
  summary_en: string
  published_at?: string
  html_url?: string
}

export interface StudioReleaseStatus {
  installed: string
  installed_summary?: string
  installed_summary_en?: string
  has_update?: boolean
  busy?: boolean
  runtime?: {
    mode: 'source' | 'release' | string
    branch?: string
    commit?: string
  }
  latest: StudioReleaseLatest | null
  updater: { phase: string; version?: string } | null
}

export interface EmailTemplateItem {
  event: string
  title: string
  category: string
  description: string
  placeholders: string[]
  subject: string
  html: string
  is_custom: boolean
  updated_at: string
  preview: {
    subject: string
    html: string
  }
}

export type DialogueEnhancementLevel = 'off' | 'low' | 'medium' | 'high'
export type AudioOutputFormat = 'wav' | 'mp3' | 'ogg_opus'
export type DubbingMode = 'auto' | 'custom_subtitle'

export interface SeedAudioModelOption {
  id: number
  name: string
  model: string
  price_per_minute: number
  price_per_second: number
  discount: number
  currency: string
  group_id?: number | null
  group_key?: string | null
  group_name?: string | null
  group_description?: string | null
  group_multiplier?: number | null
  is_default?: boolean
}

export interface AudioEnhancementVoiceRef {
  tag: string
  nickname: string
  subjects: string[]
}

export interface AudioEnhancementVersion {
  video_id: number
  is_original: boolean
  applied_to_scene: boolean
  status: number
  url?: string | null
  poster_url?: string | null
  prompt?: string | null
  output_format?: string | null
  actual_cost?: number | null
  created_at?: string | null
}

export interface AudioEnhancementActiveTask {
  task_id: string
  stage: string
  progress: number
  error?: string | null
}

export interface AudioEnhancementDraft {
  video_id: number
  root_source_video_id?: number | null
  scene_id: number
  current_scene_video_id?: number | null
  duration_seconds: number
  default_prompt: string
  source_prompt: string
  voice_references: AudioEnhancementVoiceRef[]
  models: SeedAudioModelOption[]
  versions?: AudioEnhancementVersion[]
  active_task?: AudioEnhancementActiveTask | null
}

export interface VideoAudioEnhancePayload {
  model_config_id?: number | null
  prompt: string
  output_format?: AudioOutputFormat
  sample_rate?: 8000 | 16000 | 24000 | 32000 | 44100 | 48000
  loudness_rate?: number
  pitch_rate?: number
}

export interface DubbingLanguageItem {
  code: string
  name: string
  native_name: string
  region: string
  popular: boolean
}

export interface DubbingGlossaryEntry {
  source: string
  target?: string | null
}

export interface DubbingCapabilities {
  available: boolean
  models: SeedAudioModelOption[]
  languages: DubbingLanguageItem[]
  dialogue_enhancements: DialogueEnhancementLevel[]
  output_formats: AudioOutputFormat[]
  sample_rates: number[]
  max_duration_seconds: number
  min_duration_seconds: number
  max_bytes: number
  max_glossaries: number
  extensions: string[]
}

export interface SubtitleUploadResult {
  subtitle_ref: string
  filename: string
  cue_count: number
  max_end_seconds: number
}

export interface DubbingSourceItemInput {
  source_media_ref?: string | null
  source_filename?: string | null
  chapter_id?: number | null
}

export interface DubbingBatchCreatePayload {
  items: DubbingSourceItemInput[]
  target_languages: string[]
  model_config_id?: number | null
  mode: DubbingMode
  dialogue_enhancement: DialogueEnhancementLevel
  output_format: AudioOutputFormat
  sample_rate: 8000 | 16000 | 24000 | 32000 | 44100 | 48000
  custom_subtitle_ref?: string | null
  glossaries: DubbingGlossaryEntry[]
  include_subtitles: boolean
  include_source_subtitles: boolean
}

export interface DubbingTaskItem {
  id: string
  status: TaskStatusEnum
  stage: string
  progress: number
  novel_id?: number | null
  novel_name?: string | null
  chapter_id?: number | null
  episode_number?: number | null
  episode_title?: string | null
  source_filename: string
  source_url?: string | null
  poster_url?: string | null
  poster_thumbnail_url?: string | null
  source_size_bytes: number
  source_duration_seconds: number
  source_width: number
  source_height: number
  target_language: string
  target_language_label: string
  mode: DubbingMode | string
  dialogue_enhancement: DialogueEnhancementLevel | string
  output_format: AudioOutputFormat | string
  sample_rate: number
  glossaries: DubbingGlossaryEntry[]
  result_video_url?: string | null
  result_audio_url?: string | null
  result_subtitle_url?: string | null
  result_source_subtitle_url?: string | null
  download_video_url?: string | null
  download_audio_url?: string | null
  download_subtitle_url?: string | null
  download_source_subtitle_url?: string | null
  model_config_id?: number | null
  model_name?: string | null
  estimated_cost: string
  actual_cost?: string | null
  error_message?: string | null
  created_at: string
  updated_at: string
  finished_at?: string | null
}
