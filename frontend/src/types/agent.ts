export interface HardwareTierInfo {
  tier_number: number;
  code: string;
  label: string;
  vendor_note: string;
  vram_mb: number;
  ram_mb: number;
}

export interface ModelFitInfo {
  fit_status: 'OPTIMAL_GPU' | 'PARTIAL_OFFLOAD' | 'CPU_FEASIBLE' | 'INCOMPATIBLE_LOCAL';
  estimated_vram_mb: number;
  reason: string;
}

export interface CostEstimateItem {
  duration_minutes: number;
  asr_provider: string;
  asr_model: string;
  asr_usd: number;
  llm_provider: string;
  llm_model: string;
  llm_usd: number;
  total_usd: number;
  input_tokens_est: number;
  output_tokens_est: number;
  gemini_free_tier_warning: boolean;
}

export interface RecommendationPayload {
  tier: HardwareTierInfo;
  profile: 'economy' | 'balanced' | 'performance' | 'privacy_first';
  recommended_mode: 'local_embedded' | 'ollama' | 'gemini' | 'hybrid' | 'auto';
  asr_provider: string;
  llm_provider: string;
  recommended_asr_model_id: string;
  recommended_llm_model_id: string;
  vram_budget: { total_vram_mb: number; live_call_policy: string };
  model_fits: Record<string, ModelFitInfo>;
  cost_estimates: Record<'30m' | '60m' | '120m', CostEstimateItem>;
  cloud_comparison_60m: Record<string, CostEstimateItem>;
  rationale: string[];
  warnings: string[];
}

export interface CloudProviderStatus {
  id: 'gemini' | 'openai' | 'groq' | 'cerebras';
  name: string;
  supports_asr: boolean;
  supports_llm: boolean;
  default_llm_model: string;
  default_asr_model: string | null;
  available_llm_models: string[];
  available_asr_models: string[];
  free_tier_available: boolean;
  training_warning: string;
  configured: boolean;
  stored_in_vault: boolean;
  masked_key: string | null;
  standing_consent_scopes: string[];
}

export interface CloudConsentGrantItem {
  id: string;
  provider_id: string;
  data_scope: 'transcript_only' | 'audio_and_transcript';
  meeting_id: string | null;
  granted_by: string;
  acknowledged_training_policy: boolean;
  created_at: string | null;
}

export interface LiveResourceSnapshot {
  cpu_percent: number | null;
  ram_used_mb: number;
  ram_total_mb: number;
  ram_percent: number;
  gpu: {
    name: string;
    vram_used_mb: number;
    vram_total_mb: number;
    vram_percent: number;
    gpu_util_percent: number;
  } | null;
  disk_free_gb: number | null;
  pressure_level: 'normal' | 'elevated' | 'critical';
  advice: string[];
}

export interface ScheduledMeetingItem {
  id: string;
  title: string;
  platform: 'google_meet' | 'zoom' | 'teams' | 'other';
  meeting_url: string;
  has_passcode: boolean;
  scheduled_start: string;
  scheduled_end: string | null;
  auto_join_enabled: boolean;
  status: string;
  display_name: string;
  last_error: string | null;
  meeting_id: string | null;
}

export interface CalendarConnectionItem {
  id: string;
  provider: 'google_oauth' | 'ics_url';
  label: string;
  account_email: string | null;
  sync_enabled: boolean;
  auto_join_default: boolean;
  last_synced_at: string | null;
  last_error: string | null;
}

export interface AgentSessionItem {
  id: string;
  scheduled_meeting_id: string | null;
  meeting_id: string | null;
  platform: string;
  meeting_url: string;
  state: string;
  audio_source: string;
  joined_at: string | null;
  left_at: string | null;
  chunks_captured: number;
  segments_transcribed: number;
  participant_count: number;
  leave_reason: string | null;
  error_detail: string | null;
}

export interface BriefingDocItem {
  id: string;
  scheduled_meeting_id: string | null;
  title: string;
  content_text: string;
  tags: string[];
  created_at: string | null;
}
