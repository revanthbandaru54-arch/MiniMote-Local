import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  CheckCircle2,
  Cloud,
  Cpu,
  Download,
  FolderOpen,
  HardDrive,
  KeyRound,
  Layers,
  Loader2,
  Lock,
  Monitor,
  RefreshCw,
  ShieldCheck,
  Square,
  Trash2,
  Upload,
  X,
  Zap,
} from 'lucide-react';
import type {
  CloudConsentGrantItem,
  CloudProviderStatus,
  CostEstimateItem,
  LiveResourceSnapshot,
  ModelFitInfo,
  RecommendationPayload,
} from '../types/agent';

export interface LocalHardwareInfo {
  cpu_name: string;
  cpu_cores: number;
  ram_total_mb: number;
  ram_available_mb: number;
  disk_free_gb?: number;
  avx2_supported?: boolean;
  max_vram_mb: number;
  has_gpu: boolean;
  vulkan_available: boolean;
  recommended_tier: 'lite' | 'balanced' | 'high';
  gpu_summary: string;
}

export interface LocalSettingsData {
  compute_mode: 'local_embedded' | 'ollama' | 'gemini' | 'hybrid' | 'auto';
  compute_profile?: 'economy' | 'balanced' | 'performance' | 'privacy_first';
  privacy_lock_local_only?: boolean;
  asr_provider?: 'local_embedded' | 'gemini' | 'openai' | 'groq';
  llm_provider?: 'local_embedded' | 'ollama' | 'gemini' | 'openai' | 'groq' | 'cerebras';
  asr_cloud_model?: string | null;
  llm_cloud_model?: string | null;
  active_llm_model_id: string | null;
  active_whisper_model_id: string | null;
  gpu_backend: 'auto' | 'vulkan' | 'cpu';
  idle_unload_seconds: number;
  vram_swap_threshold_mb: number;
  ollama_base_url: string;
  ollama_model: string;
  local_diarization_enabled: boolean;
  capture_source: 'mic_and_system' | 'mic_only';
  start_with_windows: boolean;
}

export interface LocalRuntimeInfo {
  binaries: {
    llama_server: boolean;
    whisper_cli: boolean;
    whisper_server?: boolean;
    ffmpeg: boolean;
  };
  llama_loaded: boolean;
  llama_model: string | null;
  llama_device: string;
  llama_idle_seconds: number;
  whisper_server_loaded?: boolean;
  whisper_server_device?: string;
  idle_unload_seconds: number;
  whisper_running: boolean;
  whisper_device: string;
}

export interface LocalStatusPayload {
  desktopMode: boolean;
  modelsDir: string;
  hardware: LocalHardwareInfo;
  recommendedTier: 'lite' | 'balanced' | 'high';
  recommendedPack: { llm: string; whisper: string };
  settings: LocalSettingsData;
  runtime: LocalRuntimeInfo;
  localReady: boolean;
  llmReady: boolean;
  whisperReady: boolean;
  activeLlmModel: string | null;
  activeWhisperModel: string | null;
  captureAvailable: boolean;
}

interface DownloadState {
  model_id: string;
  status: string;
  bytes_downloaded: number;
  total_bytes: number;
  percent: number;
  speed_mbps: number;
  error: string | null;
}

interface LocalModelEntry {
  id: string;
  name: string;
  kind: 'llm' | 'whisper';
  tier: string;
  filename: string;
  size_bytes: number;
  languages: string;
  description: string;
  custom: boolean;
  installed: boolean;
  active: boolean;
  has_partial: boolean;
  download: DownloadState | null;
}

type ModalTab = 'compute' | 'hybrid' | 'models' | 'vault' | 'desktop';

interface ComputeSettingsModalProps {
  open: boolean;
  initialTab?: ModalTab;
  status: LocalStatusPayload | null;
  geminiConfigured: boolean | null;
  onClose: () => void;
  onStatusChanged: () => void;
  onToast: (message: string) => void;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 MB';
  const gb = bytes / (1024 * 1024 * 1024);
  if (gb >= 1) return `${gb.toFixed(2)} GB`;
  return `${(bytes / (1024 * 1024)).toFixed(0)} MB`;
}

function getPywebviewApi(): {
  pick_model_file?: (kind: 'llm' | 'whisper') => Promise<string | null>;
  open_models_folder?: () => Promise<boolean>;
} | null {
  const w = window as unknown as {
    pywebview?: {
      api?: {
        pick_model_file?: (kind: 'llm' | 'whisper') => Promise<string | null>;
        open_models_folder?: () => Promise<boolean>;
      };
    };
  };
  return w.pywebview?.api ?? null;
}

function fitBadgeStyle(fit?: ModelFitInfo['fit_status']): string {
  if (fit === 'OPTIMAL_GPU') return 'bg-emerald-100 text-emerald-900 border-emerald-300';
  if (fit === 'PARTIAL_OFFLOAD') return 'bg-amber-100 text-amber-900 border-amber-300';
  if (fit === 'CPU_FEASIBLE') return 'bg-sky-100 text-sky-900 border-sky-300';
  return 'bg-rose-100 text-rose-900 border-rose-300';
}

export function ComputeSettingsModal({
  open,
  initialTab = 'compute',
  status,
  geminiConfigured,
  onClose,
  onStatusChanged,
  onToast,
}: ComputeSettingsModalProps) {
  const [tab, setTab] = useState<ModalTab>(initialTab);
  const [models, setModels] = useState<LocalModelEntry[]>([]);
  const [recommendedPack, setRecommendedPack] = useState<{ llm: string; whisper: string } | null>(null);
  const [recommendation, setRecommendation] = useState<RecommendationPayload | null>(null);
  const [providers, setProviders] = useState<CloudProviderStatus[]>([]);
  const [grants, setGrants] = useState<CloudConsentGrantItem[]>([]);
  const [resources, setResources] = useState<LiveResourceSnapshot | null>(null);
  const [costData, setCostData] = useState<Record<'30m' | '60m' | '120m', CostEstimateItem> | null>(null);
  const [loadingModels, setLoadingModels] = useState(false);
  const [saving, setSaving] = useState(false);

  // Local / Ollama / Import state
  const [ollamaUrl, setOllamaUrl] = useState('http://127.0.0.1:11434');
  const [ollamaModel, setOllamaModel] = useState('qwen2.5:7b');
  const [ollamaModels, setOllamaModels] = useState<Array<{ name: string; size: number }>>([]);
  const [ollamaStatus, setOllamaStatus] = useState('');
  const [manualImportPath, setManualImportPath] = useState('');
  const [manualImportKind, setManualImportKind] = useState<'llm' | 'whisper'>('llm');

  // Vault key drafts
  const [keyDrafts, setKeyDrafts] = useState<Record<string, string>>({});
  const [testResults, setTestResults] = useState<Record<string, string>>({});

  useEffect(() => {
    if (open) setTab(initialTab);
  }, [open, initialTab]);

  useEffect(() => {
    if (status?.settings) {
      setOllamaUrl(status.settings.ollama_base_url || 'http://127.0.0.1:11434');
      setOllamaModel(status.settings.ollama_model || 'qwen2.5:7b');
    }
  }, [status]);

  const fetchModels = useCallback(async () => {
    try {
      const res = await fetch('/api/local/models');
      if (!res.ok) return;
      const data = (await res.json()) as {
        models: LocalModelEntry[];
        recommendedPack: { llm: string; whisper: string };
      };
      setModels(data.models || []);
      setRecommendedPack(data.recommendedPack || null);
    } catch {
      // ignore transient poll error
    }
  }, []);

  const fetchInfra = useCallback(async (profile?: string) => {
    try {
      const prof = profile || status?.settings?.compute_profile || 'balanced';
      const [recRes, provRes, cgRes, resRes] = await Promise.all([
        fetch(`/api/infra/recommend?profile=${encodeURIComponent(prof)}`),
        fetch('/api/infra/providers'),
        fetch('/api/infra/consent'),
        fetch('/api/infra/resources'),
      ]);
      if (recRes.ok) {
        const d = (await recRes.json()) as RecommendationPayload;
        setRecommendation(d);
        setCostData(d.cost_estimates);
      }
      if (provRes.ok) {
        const d = (await provRes.json()) as { providers: CloudProviderStatus[] };
        setProviders(d.providers || []);
      }
      if (cgRes.ok) {
        const d = (await cgRes.json()) as { grants: CloudConsentGrantItem[] };
        setGrants(d.grants || []);
      }
      if (resRes.ok) {
        const d = (await resRes.json()) as { resources: LiveResourceSnapshot };
        setResources(d.resources || null);
      }
    } catch {
      // ignore offline error
    }
  }, [status?.settings?.compute_profile]);

  const fetchCosts = useCallback(async (asrP: string, llmP: string) => {
    try {
      const res = await fetch(
        `/api/infra/cost-estimate?duration_min=60&asr_provider=${encodeURIComponent(asrP)}&llm_provider=${encodeURIComponent(llmP)}`
      );
      if (res.ok) {
        const d = (await res.json()) as { durations: Record<'30m' | '60m' | '120m', CostEstimateItem> };
        setCostData(d.durations);
      }
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    setLoadingModels(true);
    void Promise.all([fetchModels(), fetchInfra()]).finally(() => setLoadingModels(false));
  }, [open, fetchModels, fetchInfra]);

  const hasActiveDownload = models.some((m) => m.download?.status === 'downloading');
  useEffect(() => {
    if (!open || !hasActiveDownload) return;
    const id = window.setInterval(() => {
      void fetchModels();
      onStatusChanged();
    }, 1000);
    return () => window.clearInterval(id);
  }, [open, hasActiveDownload, fetchModels, onStatusChanged]);

  if (!open) return null;

  const settings = status?.settings;
  const hw = status?.hardware;
  const runtime = status?.runtime;
  const activeMode = settings?.compute_mode || 'local_embedded';
  const privacyLocked = Boolean(settings?.privacy_lock_local_only);

  const updateSettings = async (patch: Partial<LocalSettingsData>, notice?: string) => {
    setSaving(true);
    try {
      const res = await fetch('/api/local/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (!res.ok) {
        onToast('Could not save settings.');
        return;
      }
      if (notice) onToast(notice);
      onStatusChanged();
      await fetchModels();
      await fetchInfra();
    } finally {
      setSaving(false);
    }
  };

  const applyInfraProfile = async (patch: Record<string, unknown>, notice: string) => {
    setSaving(true);
    try {
      const res = await fetch('/api/infra/profile', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (!res.ok) {
        onToast('Could not apply infrastructure profile.');
        return;
      }
      onToast(notice);
      onStatusChanged();
      await fetchInfra(typeof patch.compute_profile === 'string' ? patch.compute_profile : undefined);
    } finally {
      setSaving(false);
    }
  };

  const handleDownload = async (modelId: string) => {
    const res = await fetch(`/api/local/models/${encodeURIComponent(modelId)}/download`, {
      method: 'POST',
    });
    if (!res.ok) {
      onToast('Could not start download.');
      return;
    }
    onToast('Model download started.');
    await fetchModels();
  };

  const handleDownloadRecommended = async () => {
    if (!recommendedPack) return;
    await handleDownload(recommendedPack.whisper);
    await handleDownload(recommendedPack.llm);
    onToast('Downloading recommended on-device AI pack.');
  };

  const handleCancelDownload = async (modelId: string) => {
    await fetch(`/api/local/models/${encodeURIComponent(modelId)}/cancel`, { method: 'POST' });
    await fetchModels();
  };

  const handleActivate = async (modelId: string) => {
    const res = await fetch(`/api/local/models/${encodeURIComponent(modelId)}/activate`, {
      method: 'POST',
    });
    if (res.ok) {
      onToast('Active local model updated.');
      await fetchModels();
      onStatusChanged();
    }
  };

  const handleDeleteModel = async (modelId: string) => {
    const res = await fetch(`/api/local/models/${encodeURIComponent(modelId)}`, { method: 'DELETE' });
    if (res.ok) {
      onToast('Local model deleted.');
      await fetchModels();
      onStatusChanged();
    }
  };

  const handleImportModel = async (kind: 'llm' | 'whisper', pathOverride?: string) => {
    let sourcePath = pathOverride?.trim() || '';
    if (!sourcePath) {
      const api = getPywebviewApi();
      if (api?.pick_model_file) {
        const picked = await api.pick_model_file(kind);
        if (!picked) return;
        sourcePath = picked;
      }
    }
    if (!sourcePath) {
      onToast('Provide a full .gguf or .bin file path to import.');
      return;
    }
    const res = await fetch('/api/local/models/import', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ source_path: sourcePath, kind, copy_file: true }),
    });
    const data = (await res.json().catch(() => ({}))) as { detail?: string };
    if (!res.ok) {
      onToast(data.detail || 'Import failed.');
      return;
    }
    setManualImportPath('');
    onToast('Local model imported and activated.');
    await fetchModels();
    onStatusChanged();
  };

  const handleUnloadVram = async () => {
    await fetch('/api/local/runtime/unload', { method: 'POST' });
    onToast('Unloaded local AI models from GPU VRAM / RAM.');
    onStatusChanged();
    await fetchInfra();
  };

  const handleProbeOllama = async () => {
    setOllamaStatus('Probing Ollama...');
    const res = await fetch('/api/local/ollama/probe', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ base_url: ollamaUrl }),
    });
    const data = (await res.json()) as {
      reachable: boolean;
      models: Array<{ name: string; size: number }>;
      error?: string;
    };
    if (data.reachable) {
      setOllamaModels(data.models);
      setOllamaStatus(`Connected · ${data.models.length} model(s) found.`);
      if (data.models.length > 0 && !data.models.some((m) => m.name === ollamaModel)) {
        setOllamaModel(data.models[0].name);
      }
    } else {
      setOllamaModels([]);
      setOllamaStatus(data.error || 'Ollama not reachable.');
    }
  };

  const handleSaveProviderKey = async (providerId: string) => {
    const val = (keyDrafts[providerId] || '').trim();
    if (!val) return;
    const res = await fetch(`/api/infra/providers/${providerId}/key`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ api_key: val }),
    });
    if (res.ok) {
      setKeyDrafts((prev) => ({ ...prev, [providerId]: '' }));
      onToast(`${providerId.toUpperCase()} API key encrypted in Windows DPAPI vault.`);
      await fetchInfra();
    }
  };

  const handleDeleteProviderKey = async (providerId: string) => {
    const res = await fetch(`/api/infra/providers/${providerId}/key`, { method: 'DELETE' });
    if (res.ok) {
      onToast(`Removed ${providerId.toUpperCase()} API key from vault.`);
      await fetchInfra();
    }
  };

  const handleTestProvider = async (providerId: string) => {
    setTestResults((prev) => ({ ...prev, [providerId]: 'Testing...' }));
    const res = await fetch(`/api/infra/providers/${providerId}/test`, { method: 'POST' });
    const d = (await res.json()) as { ok: boolean; error?: string };
    setTestResults((prev) => ({
      ...prev,
      [providerId]: d.ok ? 'Connected OK' : d.error || 'Failed',
    }));
  };

  const handleGrantConsent = async (providerId: string, scope: 'transcript_only' | 'audio_and_transcript') => {
    const res = await fetch('/api/infra/consent', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        provider_id: providerId,
        data_scope: scope,
        acknowledged_training_policy: true,
      }),
    });
    if (res.ok) {
      onToast(`Standing consent granted for ${providerId.toUpperCase()} (${scope}).`);
      await fetchInfra();
    }
  };

  const handleRevokeConsent = async (grantId: string) => {
    const res = await fetch(`/api/infra/consent/${grantId}`, { method: 'DELETE' });
    if (res.ok) {
      onToast('Consent grant revoked.');
      await fetchInfra();
    }
  };

  const handleOpenModelsFolder = async () => {
    const api = getPywebviewApi();
    if (api?.open_models_folder) {
      await api.open_models_folder();
    } else if (status?.modelsDir) {
      void navigator.clipboard?.writeText(status.modelsDir);
      onToast(`Models folder: ${status.modelsDir}`);
    }
  };

  const llmModels = models.filter((m) => m.kind === 'llm');
  const whisperModels = models.filter((m) => m.kind === 'whisper');
  const asrSel = settings?.asr_provider || 'local_embedded';
  const llmSel = settings?.llm_provider || 'local_embedded';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="compute-modal-title"
    >
      <div className="glass-hero-card rounded-3xl w-full max-w-3xl p-6 sm:p-7 max-h-[90vh] overflow-y-auto">
        <div className="flex items-start justify-between gap-4 pb-4 border-b border-black/10">
          <div>
            <p className="font-mono text-[11px] text-neutral-500 tracking-wider uppercase">
              MiniMote v2.0 · Adaptive Local / Cloud / Hybrid AI
            </p>
            <h2 id="compute-modal-title" className="font-dot text-2xl text-[#2A1C14] mt-1">
              AI INFRASTRUCTURE &amp; MODELS
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-xl hover:bg-black/5 text-neutral-700 cursor-pointer"
            aria-label="Close AI infrastructure settings"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Navigation Tabs */}
        <div className="flex items-center gap-1.5 mt-4 pb-3 border-b border-black/8 overflow-x-auto">
          {(
            [
              { id: 'compute', label: 'Overview & Profiles', icon: Cpu },
              { id: 'hybrid', label: 'Hybrid & Costs', icon: Layers },
              { id: 'models', label: 'Local Models', icon: Download },
              { id: 'vault', label: 'Cloud Vault & Consent', icon: KeyRound },
              { id: 'desktop', label: 'Desktop & Audio', icon: Monitor },
            ] as const
          ).map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-[11px] font-mono whitespace-nowrap cursor-pointer transition-colors ${
                tab === id
                  ? 'bg-[#2A1C14] text-white'
                  : 'bg-white/60 text-[#2A1C14] border border-black/10 hover:bg-white'
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              {label}
            </button>
          ))}
        </div>

        {/* Live Resource Strip */}
        {resources && (
          <div className="mt-4 rounded-xl bg-black/[0.04] border border-black/10 px-3.5 py-2 flex flex-wrap items-center justify-between gap-2 font-mono text-[10px] text-neutral-700">
            <span className="inline-flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5 text-[#A63A2B]" />
              CPU: <strong>{resources.cpu_percent ?? '--'}%</strong> · RAM:{' '}
              <strong>
                {(resources.ram_used_mb / 1024).toFixed(1)}/{(resources.ram_total_mb / 1024).toFixed(1)} GB
              </strong>
              {resources.gpu && (
                <>
                  {' '}
                  · VRAM:{' '}
                  <strong>
                    {resources.gpu.vram_used_mb}/{resources.gpu.vram_total_mb} MiB
                  </strong>
                </>
              )}
              {typeof resources.disk_free_gb === 'number' && (
                <>
                  {' '}
                  · Disk: <strong>{resources.disk_free_gb.toFixed(1)} GB free</strong>
                </>
              )}
            </span>
            <span
              className={`px-2 py-0.5 rounded uppercase ${
                resources.pressure_level === 'critical'
                  ? 'bg-rose-100 text-rose-800'
                  : resources.pressure_level === 'elevated'
                  ? 'bg-amber-100 text-amber-800'
                  : 'bg-emerald-100 text-emerald-800'
              }`}
            >
              {resources.pressure_level}
            </span>
          </div>
        )}

        {/* TAB 1: OVERVIEW & PROFILES */}
        {tab === 'compute' && (
          <div className="mt-5 space-y-5 text-sm">
            {/* Master Privacy Lock */}
            <label className="rounded-2xl border border-[#2A1C14]/25 bg-[#2A1C14]/[0.05] p-3.5 flex items-center justify-between gap-3 cursor-pointer">
              <div className="flex items-start gap-2.5">
                <Lock className="w-4 h-4 mt-0.5 text-[#A63A2B] shrink-0" />
                <div>
                  <p className="font-medium text-xs text-[#2A1C14]">
                    Master Local-Only Privacy Lock
                  </p>
                  <p className="text-[11px] text-neutral-600">
                    Hard kill-switch preventing ANY audio or transcript from ever leaving this PC. Never falls back silently to cloud.
                  </p>
                </div>
              </div>
              <input
                type="checkbox"
                checked={privacyLocked}
                disabled={saving}
                onChange={(e) =>
                  void applyInfraProfile(
                    { privacy_lock_local_only: e.target.checked },
                    e.target.checked
                      ? 'Local-Only Privacy Lock enabled (0 cloud egress).'
                      : 'Local-Only Privacy Lock disabled.'
                  )
                }
                className="w-4 h-4 accent-[#A63A2B]"
              />
            </label>

            {/* Hardware Verdict */}
            <div className="rounded-2xl bg-white/70 border border-black/10 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                  {recommendation?.tier.label || 'Hardware Assessment'}
                </p>
                <p className="font-medium text-[#2A1C14] mt-0.5">
                  {hw?.gpu_summary || 'Scanning CPU / GPU...'}
                </p>
                <p className="font-mono text-[11px] text-neutral-600 mt-0.5">
                  {hw?.cpu_name} · {hw?.cpu_cores} cores
                  {hw?.avx2_supported ? ' · AVX2' : ''} ·{' '}
                  {hw?.ram_total_mb ? `${(hw.ram_total_mb / 1024).toFixed(1)} GB RAM` : ''}
                </p>
              </div>
              <button
                type="button"
                onClick={handleUnloadVram}
                className="px-3 py-1.5 rounded-lg border border-black/15 bg-white hover:bg-neutral-50 font-mono text-[10px] text-[#2A1C14] cursor-pointer shrink-0"
              >
                Unload VRAM
              </button>
            </div>

            {/* 4 One-Click Profiles */}
            <div className="space-y-2">
              <p className="font-mono text-[11px] text-neutral-500 uppercase tracking-wider">
                Adaptive Profiles
              </p>
              <div className="grid sm:grid-cols-2 lg:grid-cols-4 gap-2">
                {(
                  [
                    { id: 'economy', title: 'Economy', desc: 'Lowest cost ($0 local GPU or Groq free).' },
                    { id: 'balanced', title: 'Balanced', desc: 'Best quality/speed fit for your PC.' },
                    { id: 'performance', title: 'Performance', desc: 'Fastest cloud ASR + LLM summary.' },
                    { id: 'privacy_first', title: 'Privacy-First', desc: '100% on-device + hard privacy lock.' },
                  ] as const
                ).map((p) => {
                  const selected = settings?.compute_profile === p.id;
                  return (
                    <button
                      key={p.id}
                      type="button"
                      disabled={saving}
                      onClick={() =>
                        void applyInfraProfile(
                          { compute_profile: p.id, apply_recommended: true },
                          `Applied ${p.title} profile.`
                        )
                      }
                      className={`text-left p-3 rounded-2xl border transition-all cursor-pointer ${
                        selected
                          ? 'bg-[#2A1C14] text-white border-[#2A1C14]'
                          : 'bg-white/70 text-[#2A1C14] border-black/12 hover:bg-white'
                      }`}
                    >
                      <div className="font-medium text-xs">{p.title}</div>
                      <p className={`text-[10px] mt-1 ${selected ? 'text-white/75' : 'text-neutral-600'}`}>
                        {p.desc}
                      </p>
                    </button>
                  );
                })}
              </div>
            </div>

            {/* Explainable Rationale */}
            {recommendation && (
              <div className="rounded-2xl border border-black/10 bg-white/60 p-3.5 space-y-1.5 text-xs">
                <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                  Recommendation Rationale
                </p>
                {recommendation.rationale.map((line, i) => (
                  <p key={i} className="text-[#2A1C14]">
                    • {line}
                  </p>
                ))}
                {recommendation.warnings.map((w, i) => (
                  <p key={`w-${i}`} className="text-amber-900 text-[11px]">
                    ⚠ {w}
                  </p>
                ))}
              </div>
            )}

            {/* Runtime Engines Status */}
            {runtime && (
              <div className="rounded-2xl border border-black/10 bg-white/50 p-3 font-mono text-[10px] text-neutral-700 flex flex-wrap gap-x-4 gap-y-1">
                <span>
                  llama-server:{' '}
                  <strong className={runtime.binaries.llama_server ? 'text-emerald-700' : 'text-[#A63A2B]'}>
                    {runtime.binaries.llama_server
                      ? runtime.llama_loaded
                        ? `LOADED (${runtime.llama_device})`
                        : 'READY'
                      : 'MISSING'}
                  </strong>
                </span>
                <span>
                  whisper-server:{' '}
                  <strong className={runtime.binaries.whisper_server ? 'text-emerald-700' : 'text-amber-700'}>
                    {runtime.binaries.whisper_server
                      ? runtime.whisper_server_loaded
                        ? `LIVE (${runtime.whisper_server_device})`
                        : 'READY'
                      : 'CLI ONLY'}
                  </strong>
                </span>
                <span>
                  whisper-cli:{' '}
                  <strong className={runtime.binaries.whisper_cli ? 'text-emerald-700' : 'text-[#A63A2B]'}>
                    {runtime.binaries.whisper_cli ? 'READY' : 'MISSING'}
                  </strong>
                </span>
                <span>
                  ffmpeg:{' '}
                  <strong className={runtime.binaries.ffmpeg ? 'text-emerald-700' : 'text-[#A63A2B]'}>
                    {runtime.binaries.ffmpeg ? 'READY' : 'MISSING'}
                  </strong>
                </span>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: HYBRID & COSTS */}
        {tab === 'hybrid' && (
          <div className="mt-5 space-y-4 text-xs">
            <div className="grid sm:grid-cols-3 gap-2">
              {(
                [
                  { id: 'local_embedded', title: 'All Local (Vulkan)', icon: Zap },
                  { id: 'hybrid', title: 'Hybrid (Task-Split)', icon: Layers },
                  { id: 'ollama', title: 'Ollama Server', icon: HardDrive },
                ] as const
              ).map(({ id, title, icon: Icon }) => (
                <button
                  key={id}
                  type="button"
                  onClick={() => updateSettings({ compute_mode: id }, `Mode: ${title}`)}
                  className={`flex items-center justify-center gap-1.5 py-2.5 px-3 rounded-xl border font-mono text-[11px] cursor-pointer ${
                    activeMode === id
                      ? 'bg-[#2A1C14] text-white border-[#2A1C14]'
                      : 'bg-white/75 text-[#2A1C14] border-black/15'
                  }`}
                >
                  <Icon className="w-3.5 h-3.5" /> {title}
                </button>
              ))}
            </div>

            <div className="grid sm:grid-cols-2 gap-3">
              <div className="rounded-2xl border border-black/10 bg-white/70 p-4 space-y-2">
                <label className="font-mono text-[10px] uppercase text-neutral-500 block">
                  Speech-to-Text (ASR) Provider
                </label>
                <select
                  value={asrSel}
                  onChange={(e) => {
                    const next = e.target.value as LocalSettingsData['asr_provider'];
                    void applyInfraProfile(
                      { compute_mode: next === 'local_embedded' && llmSel === 'local_embedded' ? 'local_embedded' : 'hybrid', asr_provider: next },
                      `ASR provider set to ${next}.`
                    );
                    void fetchCosts(next || 'local_embedded', llmSel);
                  }}
                  className="w-full px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
                >
                  <option value="local_embedded">Local Whisper (Vulkan · $0)</option>
                  <option value="groq">Groq Whisper Turbo ($0.04/hr)</option>
                  <option value="openai">OpenAI Whisper-1 ($0.36/hr)</option>
                  <option value="gemini">Google Gemini Audio {geminiConfigured ? '(Configured)' : ''}</option>
                </select>
              </div>

              <div className="rounded-2xl border border-black/10 bg-white/70 p-4 space-y-2">
                <label className="font-mono text-[10px] uppercase text-neutral-500 block">
                  Summarization &amp; Intelligence LLM Provider
                </label>
                <select
                  value={llmSel}
                  onChange={(e) => {
                    const next = e.target.value as LocalSettingsData['llm_provider'];
                    void applyInfraProfile(
                      { compute_mode: next === 'local_embedded' && asrSel === 'local_embedded' ? 'local_embedded' : 'hybrid', llm_provider: next },
                      `LLM provider set to ${next}.`
                    );
                    void fetchCosts(asrSel, next || 'local_embedded');
                  }}
                  className="w-full px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
                >
                  <option value="local_embedded">Local GGUF (Vulkan · $0)</option>
                  <option value="ollama">Ollama Local ($0)</option>
                  <option value="gemini">Google Gemini 3.5 Flash</option>
                  <option value="openai">OpenAI GPT-4o mini ($0.15/1M in)</option>
                  <option value="groq">Groq GPT-OSS-20B ($0.17/1M in)</option>
                  <option value="cerebras">Cerebras Llama 3.3 70B</option>
                </select>
              </div>
            </div>

            {/* Cost Estimator Table */}
            {costData && (
              <div className="rounded-2xl border border-black/10 bg-white/70 p-4 space-y-2">
                <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                  Estimated USD Cost (ASR: {asrSel} + LLM: {llmSel})
                </p>
                <div className="grid grid-cols-3 gap-2 font-mono text-center">
                  {(['30m', '60m', '120m'] as const).map((dur) => (
                    <div key={dur} className="rounded-xl bg-black/[0.04] p-2.5">
                      <div className="text-[10px] text-neutral-500">{dur} meeting</div>
                      <div className="text-sm font-bold text-[#2A1C14]">
                        ${costData[dur].total_usd.toFixed(4)}
                      </div>
                      <div className="text-[9px] text-neutral-500">
                        ASR ${costData[dur].asr_usd.toFixed(3)} · LLM ${costData[dur].llm_usd.toFixed(3)}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* Ollama Config */}
            {activeMode === 'ollama' && (
              <div className="rounded-2xl border border-black/12 bg-white/70 p-4 space-y-2.5">
                <p className="font-mono text-[10px] uppercase text-neutral-500">Ollama Server</p>
                <div className="flex gap-2">
                  <input
                    value={ollamaUrl}
                    onChange={(e) => setOllamaUrl(e.target.value)}
                    className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
                  />
                  <button
                    type="button"
                    onClick={handleProbeOllama}
                    className="inline-flex items-center gap-1 px-3 py-2 rounded-xl bg-[#2A1C14] text-white font-mono cursor-pointer"
                  >
                    <RefreshCw className="w-3 h-3" /> Probe
                  </button>
                </div>
                {ollamaStatus && <p className="font-mono text-[10px] text-neutral-600">{ollamaStatus}</p>}
                <div className="flex gap-2">
                  {ollamaModels.length > 0 ? (
                    <select
                      value={ollamaModel}
                      onChange={(e) => setOllamaModel(e.target.value)}
                      className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
                    >
                      {ollamaModels.map((m) => (
                        <option key={m.name} value={m.name}>
                          {m.name} ({formatBytes(m.size)})
                        </option>
                      ))}
                    </select>
                  ) : (
                    <input
                      value={ollamaModel}
                      onChange={(e) => setOllamaModel(e.target.value)}
                      className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
                    />
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      updateSettings({ ollama_base_url: ollamaUrl, ollama_model: ollamaModel }, 'Ollama saved.')
                    }
                    className="px-3 py-2 rounded-xl border border-black/15 bg-white font-mono cursor-pointer"
                  >
                    Save
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 3: LOCAL MODELS */}
        {tab === 'models' && (
          <div className="mt-5 space-y-4">
            {recommendedPack && (
              <div className="rounded-2xl bg-[#2A1C14] text-[#F4EFE6] p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-wider text-white/65">
                    Recommended Pack ({hw?.recommended_tier?.toUpperCase() || 'LITE'})
                  </p>
                  <p className="text-sm font-medium mt-0.5">
                    {recommendedPack.llm} + {recommendedPack.whisper}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleDownloadRecommended}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#A63A2B] hover:bg-[#8E3023] text-white text-xs font-mono cursor-pointer shrink-0"
                >
                  <Download className="w-3.5 h-3.5" /> Download Pack
                </button>
              </div>
            )}

            {loadingModels ? (
              <div className="flex items-center gap-2 text-xs font-mono text-neutral-600 py-6 justify-center">
                <Loader2 className="w-4 h-4 animate-spin" /> Loading model catalog...
              </div>
            ) : (
              (
                [
                  { label: 'Local LLM Models (GGUF)', items: llmModels },
                  { label: 'Local Whisper Models (GGML)', items: whisperModels },
                ] as const
              ).map((group) => (
                <div key={group.label} className="space-y-2">
                  <p className="font-mono text-[11px] text-neutral-500 uppercase tracking-wider">
                    {group.label}
                  </p>
                  {group.items.map((m) => {
                    const isDl = m.download?.status === 'downloading';
                    const fit = recommendation?.model_fits?.[m.id];
                    return (
                      <div
                        key={m.id}
                        className={`rounded-2xl border p-3.5 ${
                          m.active ? 'bg-[#2A1C14]/[0.06] border-[#2A1C14]/35' : 'bg-white/70 border-black/10'
                        }`}
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 flex-wrap">
                              <span className="font-medium text-xs text-[#2A1C14]">{m.name}</span>
                              <span className="font-mono text-[10px] text-neutral-500">
                                {formatBytes(m.size_bytes)}
                              </span>
                              {fit && (
                                <span
                                  className={`px-1.5 py-0.5 rounded border font-mono text-[9px] uppercase ${fitBadgeStyle(fit.fit_status)}`}
                                  title={fit.reason}
                                >
                                  {fit.fit_status.replace('_', ' ')}
                                </span>
                              )}
                              {m.active && (
                                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded bg-emerald-700 text-white font-mono text-[9px]">
                                  <CheckCircle2 className="w-2.5 h-2.5" /> ACTIVE
                                </span>
                              )}
                            </div>
                            <p className="text-[11px] text-neutral-600 mt-0.5">{m.description}</p>
                          </div>
                          <div className="flex items-center gap-1.5 shrink-0">
                            {isDl ? (
                              <button
                                type="button"
                                onClick={() => handleCancelDownload(m.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg border border-[#A63A2B]/40 text-[#A63A2B] text-[10px] font-mono cursor-pointer"
                              >
                                <Square className="w-3 h-3" /> Cancel
                              </button>
                            ) : m.installed ? (
                              <>
                                {!m.active && (
                                  <button
                                    type="button"
                                    onClick={() => handleActivate(m.id)}
                                    className="px-2.5 py-1 rounded-lg bg-[#2A1C14] text-white text-[10px] font-mono cursor-pointer"
                                  >
                                    Activate
                                  </button>
                                )}
                                <button
                                  type="button"
                                  onClick={() => handleDeleteModel(m.id)}
                                  className="p-1.5 rounded-lg border border-black/15 text-[#A63A2B] cursor-pointer"
                                >
                                  <Trash2 className="w-3.5 h-3.5" />
                                </button>
                              </>
                            ) : (
                              <button
                                type="button"
                                onClick={() => handleDownload(m.id)}
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#2A1C14] text-white text-[10px] font-mono cursor-pointer"
                              >
                                <Download className="w-3 h-3" /> {m.has_partial ? 'Resume' : 'Download'}
                              </button>
                            )}
                          </div>
                        </div>
                        {isDl && m.download && (
                          <div className="mt-2">
                            <div className="h-1.5 rounded-full bg-black/10 overflow-hidden">
                              <div
                                className="h-full bg-[#A63A2B]"
                                style={{ width: `${Math.max(2, m.download.percent)}%` }}
                              />
                            </div>
                            <p className="font-mono text-[10px] text-neutral-600 mt-1">
                              {m.download.percent}% · {m.download.speed_mbps} MB/s
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))
            )}

            <div className="rounded-2xl border border-black/10 bg-white/60 p-3.5 flex flex-wrap gap-2">
              <select
                value={manualImportKind}
                onChange={(e) => setManualImportKind(e.target.value as 'llm' | 'whisper')}
                className="px-2.5 py-1.5 rounded-xl border border-black/15 bg-white text-xs font-mono"
              >
                <option value="llm">LLM (.gguf)</option>
                <option value="whisper">Whisper (.bin)</option>
              </select>
              <input
                value={manualImportPath}
                onChange={(e) => setManualImportPath(e.target.value)}
                placeholder="Full path or leave blank for native picker"
                className="flex-1 min-w-[160px] px-3 py-1.5 rounded-xl border border-black/15 bg-white text-xs font-mono"
              />
              <button
                type="button"
                onClick={() => handleImportModel(manualImportKind, manualImportPath)}
                className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#2A1C14] text-white text-xs font-mono cursor-pointer"
              >
                <Upload className="w-3.5 h-3.5" /> Import
              </button>
            </div>
          </div>
        )}

        {/* TAB 4: CLOUD VAULT & CONSENT */}
        {tab === 'vault' && (
          <div className="mt-5 space-y-4 text-xs">
            <div className="rounded-2xl bg-black/[0.04] border border-black/10 p-3 text-[11px] flex items-center gap-2">
              <ShieldCheck className="w-4 h-4 text-emerald-700 shrink-0" />
              All API keys are encrypted at rest using <strong>Windows DPAPI</strong> (<code>vault.bin</code>). Keys are never saved in plaintext or git.
            </div>

            <div className="space-y-2.5">
              {providers.map((p) => (
                <div key={p.id} className="rounded-2xl border border-black/10 bg-white/75 p-3.5 space-y-2">
                  <div className="flex items-center justify-between gap-2 flex-wrap">
                    <div className="flex items-center gap-2">
                      <Cloud className="w-4 h-4 text-[#2A1C14]" />
                      <span className="font-medium text-[#2A1C14]">{p.name}</span>
                      {p.configured ? (
                        <span className="px-2 py-0.5 rounded bg-emerald-100 text-emerald-800 font-mono text-[10px]">
                          {p.masked_key || 'Configured'}
                        </span>
                      ) : (
                        <span className="px-2 py-0.5 rounded bg-black/[0.06] text-neutral-600 font-mono text-[10px]">
                          No key
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-1.5">
                      {p.configured && (
                        <button
                          type="button"
                          onClick={() => void handleTestProvider(p.id)}
                          className="px-2 py-1 rounded border border-black/15 bg-white font-mono text-[10px] cursor-pointer"
                        >
                          Test
                        </button>
                      )}
                      {p.stored_in_vault && (
                        <button
                          type="button"
                          onClick={() => void handleDeleteProviderKey(p.id)}
                          className="p-1 text-[#A63A2B] hover:bg-[#A63A2B]/10 rounded cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  </div>
                  <div className="flex gap-2">
                    <input
                      type="password"
                      value={keyDrafts[p.id] || ''}
                      onChange={(e) => setKeyDrafts((prev) => ({ ...prev, [p.id]: e.target.value }))}
                      placeholder={`Enter ${p.name} API key...`}
                      className="flex-1 px-3 py-1.5 rounded-xl border border-black/15 bg-white font-mono text-[11px]"
                    />
                    <button
                      type="button"
                      onClick={() => void handleSaveProviderKey(p.id)}
                      className="px-3 py-1.5 rounded-xl bg-[#2A1C14] text-white font-mono text-[10px] cursor-pointer"
                    >
                      Save Key
                    </button>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[10px] text-neutral-600">
                    <span>{p.training_warning}</span>
                    {testResults[p.id] && <strong className="font-mono">{testResults[p.id]}</strong>}
                  </div>
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {!p.standing_consent_scopes.includes('transcript_only') &&
                      !p.standing_consent_scopes.includes('audio_and_transcript') && (
                        <button
                          type="button"
                          onClick={() => void handleGrantConsent(p.id, 'transcript_only')}
                          className="px-2.5 py-1 rounded-lg border border-black/20 bg-white font-mono text-[10px] cursor-pointer"
                        >
                          Allow Transcripts
                        </button>
                      )}
                    {p.supports_asr && !p.standing_consent_scopes.includes('audio_and_transcript') && (
                      <button
                        type="button"
                        onClick={() => void handleGrantConsent(p.id, 'audio_and_transcript')}
                        className="px-2.5 py-1 rounded-lg border border-black/20 bg-white font-mono text-[10px] cursor-pointer"
                      >
                        Allow Audio + Transcripts
                      </button>
                    )}
                  </div>
                </div>
              ))}
            </div>

            {grants.length > 0 && (
              <div className="rounded-2xl border border-black/10 bg-white/60 p-3.5 space-y-2">
                <p className="font-mono text-[10px] uppercase text-neutral-500">
                  Active Standing Cloud Consent Grants
                </p>
                {grants.map((g) => (
                  <div key={g.id} className="flex items-center justify-between gap-2 text-[11px] font-mono">
                    <span>
                      {g.provider_id.toUpperCase()} · {g.data_scope}
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleRevokeConsent(g.id)}
                      className="text-[#A63A2B] hover:underline cursor-pointer"
                    >
                      Revoke
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* TAB 5: DESKTOP & AUDIO */}
        {tab === 'desktop' && (
          <div className="mt-5 space-y-4 text-sm">
            {settings && (
              <>
                <div className="rounded-2xl border border-black/10 bg-white/70 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div>
                    <p className="font-medium text-[#2A1C14]">Live Call Audio Source (WASAPI)</p>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      Capture both Microphone (<strong>You</strong>) and System Audio (<strong>Remote</strong>).
                    </p>
                  </div>
                  <select
                    value={settings.capture_source}
                    onChange={(e) =>
                      updateSettings(
                        { capture_source: e.target.value as LocalSettingsData['capture_source'] },
                        'Capture source updated.'
                      )
                    }
                    className="px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono shrink-0"
                  >
                    <option value="mic_and_system">Mic + System Audio (WASAPI)</option>
                    <option value="mic_only">Microphone Only</option>
                  </select>
                </div>

                <label className="rounded-2xl border border-black/10 bg-white/70 p-4 flex items-center justify-between gap-3 cursor-pointer">
                  <div>
                    <p className="font-medium text-[#2A1C14]">Start MiniMote with Windows</p>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      Launch minimized to tray on login (hotkey <span className="font-mono">Ctrl+Shift+M</span> stays ready).
                    </p>
                  </div>
                  <input
                    type="checkbox"
                    checked={settings.start_with_windows}
                    onChange={(e) =>
                      updateSettings(
                        { start_with_windows: e.target.checked },
                        e.target.checked ? 'Enabled Start with Windows.' : 'Disabled Start with Windows.'
                      )
                    }
                    className="w-4 h-4 accent-[#2A1C14]"
                  />
                </label>

                <div className="rounded-2xl border border-black/10 bg-black/[0.03] p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div className="min-w-0">
                    <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                      Local Models Storage
                    </p>
                    <p className="font-mono text-xs text-[#2A1C14] truncate mt-0.5">
                      {status?.modelsDir || '%LOCALAPPDATA%\\MiniMote\\models'}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={handleOpenModelsFolder}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono cursor-pointer shrink-0"
                  >
                    <FolderOpen className="w-3.5 h-3.5" /> Open Folder
                  </button>
                </div>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
