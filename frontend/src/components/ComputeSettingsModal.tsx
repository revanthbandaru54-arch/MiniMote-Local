import { useCallback, useEffect, useState } from 'react';
import {
  Cpu,
  Download,
  FolderOpen,
  HardDrive,
  Loader2,
  RefreshCw,
  Trash2,
  Upload,
  X,
  CheckCircle2,
  Cloud,
  Monitor,
  Zap,
  Square,
} from 'lucide-react';

export interface LocalHardwareInfo {
  cpu_name: string;
  cpu_cores: number;
  ram_total_mb: number;
  ram_available_mb: number;
  max_vram_mb: number;
  has_gpu: boolean;
  vulkan_available: boolean;
  recommended_tier: 'lite' | 'balanced' | 'high';
  gpu_summary: string;
}

export interface LocalSettingsData {
  compute_mode: 'local_embedded' | 'ollama' | 'gemini' | 'auto';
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
    ffmpeg: boolean;
  };
  llama_loaded: boolean;
  llama_model: string | null;
  llama_device: string;
  llama_idle_seconds: number;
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

interface ComputeSettingsModalProps {
  open: boolean;
  initialTab?: 'compute' | 'models' | 'desktop';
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
  set_start_with_windows?: (enabled: boolean) => Promise<boolean>;
} | null {
  const w = window as unknown as {
    pywebview?: {
      api?: {
        pick_model_file?: (kind: 'llm' | 'whisper') => Promise<string | null>;
        open_models_folder?: () => Promise<boolean>;
        set_start_with_windows?: (enabled: boolean) => Promise<boolean>;
      };
    };
  };
  return w.pywebview?.api ?? null;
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
  const [tab, setTab] = useState<'compute' | 'models' | 'desktop'>(initialTab);
  const [models, setModels] = useState<LocalModelEntry[]>([]);
  const [recommendedPack, setRecommendedPack] = useState<{ llm: string; whisper: string } | null>(null);
  const [loadingModels, setLoadingModels] = useState(false);
  const [saving, setSaving] = useState(false);
  const [ollamaUrl, setOllamaUrl] = useState('http://127.0.0.1:11434');
  const [ollamaModel, setOllamaModel] = useState('qwen2.5:7b');
  const [ollamaModels, setOllamaModels] = useState<Array<{ name: string; size: number }>>([]);
  const [ollamaStatus, setOllamaStatus] = useState<string>('');
  const [manualImportPath, setManualImportPath] = useState('');
  const [manualImportKind, setManualImportKind] = useState<'llm' | 'whisper'>('llm');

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

  useEffect(() => {
    if (!open) return;
    setLoadingModels(true);
    void fetchModels().finally(() => setLoadingModels(false));
  }, [open, fetchModels]);

  // Poll while any download is active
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

  const updateSettings = async (patch: Partial<LocalSettingsData>, notice?: string) => {
    setSaving(true);
    try {
      const res = await fetch('/api/local/settings', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(patch),
      });
      if (!res.ok) {
        const err = (await res.json().catch(() => ({}))) as { detail?: string };
        onToast(err.detail || 'Could not save settings.');
        return;
      }
      if (notice) onToast(notice);
      onStatusChanged();
      await fetchModels();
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
    const res = await fetch(`/api/local/models/${encodeURIComponent(modelId)}`, {
      method: 'DELETE',
    });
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
  const activeMode = settings?.compute_mode || 'local_embedded';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="compute-modal-title"
    >
      <div className="glass-hero-card rounded-3xl w-full max-w-2xl p-6 sm:p-7 max-h-[90vh] overflow-y-auto">
        <div className="flex items-start justify-between gap-4 pb-4 border-b border-black/10">
          <div>
            <p className="font-mono text-[11px] text-neutral-500 tracking-wider uppercase">
              On-Device AI · GPU & Cloud Engine
            </p>
            <h2 id="compute-modal-title" className="font-dot text-2xl text-[#2A1C14] mt-1">
              COMPUTE &amp; MODELS
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-2 rounded-xl hover:bg-black/5 text-neutral-700 cursor-pointer"
            aria-label="Close compute settings"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Tabs */}
        <div className="flex items-center gap-2 mt-4 pb-3 border-b border-black/8 overflow-x-auto">
          {(
            [
              { id: 'compute', label: 'Compute & Mode', icon: Cpu },
              { id: 'models', label: 'Model Manager', icon: Download },
              { id: 'desktop', label: 'Desktop & Audio', icon: Monitor },
            ] as const
          ).map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              onClick={() => setTab(id)}
              className={`inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-xs font-mono whitespace-nowrap cursor-pointer transition-colors ${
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

        {/* TAB 1: COMPUTE & MODE */}
        {tab === 'compute' && (
          <div className="mt-5 space-y-5 text-sm">
            {/* Hardware Card */}
            <div className="rounded-2xl bg-black/[0.04] border border-black/10 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
              <div>
                <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                  Detected Hardware
                </p>
                <p className="font-medium text-[#2A1C14] mt-0.5">
                  {hw?.gpu_summary || 'Scanning CPU / GPU...'}
                </p>
                <p className="font-mono text-[11px] text-neutral-600 mt-0.5">
                  {hw?.cpu_name} · {hw?.cpu_cores} cores ·{' '}
                  {hw?.ram_total_mb ? `${(hw.ram_total_mb / 1024).toFixed(1)} GB RAM` : 'RAM N/A'}
                </p>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <span className="px-2.5 py-1 rounded-lg bg-[#2A1C14] text-white font-mono text-[10px] uppercase tracking-wider">
                  Tier: {hw?.recommended_tier || 'lite'}
                </span>
                <button
                  type="button"
                  onClick={handleUnloadVram}
                  className="px-2.5 py-1 rounded-lg border border-black/15 bg-white/80 hover:bg-white font-mono text-[10px] text-[#2A1C14] cursor-pointer"
                >
                  Unload VRAM
                </button>
              </div>
            </div>

            {/* Compute Mode Switcher */}
            <div className="space-y-2">
              <p className="font-mono text-[11px] text-neutral-500 uppercase tracking-wider">
                Inference Provider
              </p>
              <div className="grid sm:grid-cols-3 gap-2.5">
                {(
                  [
                    {
                      id: 'local_embedded',
                      title: 'On-Device (Local)',
                      desc: 'Embedded llama.cpp + Whisper. No Ollama needed.',
                      icon: Zap,
                    },
                    {
                      id: 'ollama',
                      title: 'Ollama (Optional)',
                      desc: 'Connect to local Ollama server on port 11434.',
                      icon: HardDrive,
                    },
                    {
                      id: 'gemini',
                      title: 'Cloud (Gemini)',
                      desc: geminiConfigured ? 'Gemini API key configured.' : 'Uses GEMINI_API_KEY.',
                      icon: Cloud,
                    },
                  ] as const
                ).map(({ id, title, desc, icon: Icon }) => (
                  <button
                    key={id}
                    type="button"
                    disabled={saving}
                    onClick={() => updateSettings({ compute_mode: id }, `Switched to ${title}.`)}
                    className={`text-left p-3.5 rounded-2xl border transition-all cursor-pointer ${
                      activeMode === id
                        ? 'bg-[#2A1C14] text-white border-[#2A1C14] shadow-lg'
                        : 'bg-white/70 text-[#2A1C14] border-black/12 hover:bg-white'
                    }`}
                  >
                    <div className="flex items-center gap-2 font-medium text-xs">
                      <Icon className="w-4 h-4 shrink-0" />
                      {title}
                    </div>
                    <p
                      className={`text-[11px] mt-1.5 leading-snug ${
                        activeMode === id ? 'text-white/75' : 'text-neutral-600'
                      }`}
                    >
                      {desc}
                    </p>
                  </button>
                ))}
              </div>
            </div>

            {/* GPU / Idle VRAM Controls */}
            {settings && (
              <div className="grid sm:grid-cols-2 gap-3">
                <div className="rounded-2xl border border-black/10 bg-white/60 p-3.5">
                  <label className="font-mono text-[10px] uppercase tracking-wider text-neutral-500 block">
                    GPU Acceleration Backend
                  </label>
                  <select
                    value={settings.gpu_backend}
                    onChange={(e) =>
                      updateSettings(
                        { gpu_backend: e.target.value as LocalSettingsData['gpu_backend'] },
                        'GPU backend updated.'
                      )
                    }
                    className="mt-1.5 w-full px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono text-[#2A1C14]"
                  >
                    <option value="auto">Auto (Vulkan GPU → CPU Fallback)</option>
                    <option value="vulkan">Force Vulkan GPU</option>
                    <option value="cpu">CPU Only</option>
                  </select>
                </div>

                <div className="rounded-2xl border border-black/10 bg-white/60 p-3.5">
                  <label className="font-mono text-[10px] uppercase tracking-wider text-neutral-500 block">
                    Auto-Unload Idle VRAM
                  </label>
                  <select
                    value={String(settings.idle_unload_seconds)}
                    onChange={(e) =>
                      updateSettings(
                        { idle_unload_seconds: Number(e.target.value) },
                        'Idle VRAM unload timer updated.'
                      )
                    }
                    className="mt-1.5 w-full px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono text-[#2A1C14]"
                  >
                    <option value="60">After 1 minute</option>
                    <option value="300">After 5 minutes (Recommended)</option>
                    <option value="900">After 15 minutes</option>
                    <option value="0">Keep loaded in VRAM</option>
                  </select>
                </div>
              </div>
            )}

            {/* Runtime Engine Status */}
            {runtime && (
              <div className="rounded-2xl border border-black/10 bg-white/50 p-3.5 font-mono text-[11px] text-neutral-700 flex flex-wrap items-center gap-x-4 gap-y-1.5">
                <span>
                  llama.cpp:{' '}
                  <strong className={runtime.binaries.llama_server ? 'text-emerald-700' : 'text-[#A63A2B]'}>
                    {runtime.binaries.llama_server ? (runtime.llama_loaded ? `LOADED (${runtime.llama_device})` : 'READY') : 'MISSING'}
                  </strong>
                </span>
                <span>
                  whisper.cpp:{' '}
                  <strong className={runtime.binaries.whisper_cli ? 'text-emerald-700' : 'text-[#A63A2B]'}>
                    {runtime.binaries.whisper_cli ? (runtime.whisper_running ? 'RUNNING' : 'READY') : 'MISSING'}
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

            {/* Optional Ollama Configuration */}
            {activeMode === 'ollama' && (
              <div className="rounded-2xl border border-black/12 bg-white/70 p-4 space-y-3">
                <p className="font-mono text-[11px] text-neutral-600 uppercase tracking-wider">
                  Ollama Connection
                </p>
                <div className="flex gap-2">
                  <input
                    value={ollamaUrl}
                    onChange={(e) => setOllamaUrl(e.target.value)}
                    placeholder="http://127.0.0.1:11434"
                    className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono"
                  />
                  <button
                    type="button"
                    onClick={handleProbeOllama}
                    className="inline-flex items-center gap-1.5 px-3 py-2 rounded-xl bg-[#2A1C14] text-white text-xs font-mono cursor-pointer"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    Probe
                  </button>
                </div>
                {ollamaStatus && (
                  <p className="font-mono text-[11px] text-neutral-600">{ollamaStatus}</p>
                )}
                <div className="flex gap-2 items-center">
                  {ollamaModels.length > 0 ? (
                    <select
                      value={ollamaModel}
                      onChange={(e) => setOllamaModel(e.target.value)}
                      className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono"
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
                      placeholder="e.g. qwen2.5:7b"
                      className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono"
                    />
                  )}
                  <button
                    type="button"
                    onClick={() =>
                      updateSettings(
                        { ollama_base_url: ollamaUrl, ollama_model: ollamaModel },
                        'Ollama settings saved.'
                      )
                    }
                    className="px-3 py-2 rounded-xl border border-black/15 bg-white hover:bg-neutral-100 text-xs font-mono cursor-pointer"
                  >
                    Save
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* TAB 2: MODEL MANAGER */}
        {tab === 'models' && (
          <div className="mt-5 space-y-5">
            {recommendedPack && (
              <div className="rounded-2xl bg-[#2A1C14] text-[#F4EFE6] p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <p className="font-mono text-[10px] uppercase tracking-wider text-white/65">
                    Recommended for your hardware ({hw?.recommended_tier?.toUpperCase() || 'LITE'})
                  </p>
                  <p className="text-sm font-medium mt-0.5">
                    {recommendedPack.llm} + {recommendedPack.whisper}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleDownloadRecommended}
                  className="inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-xl bg-[#A63A2B] hover:bg-[#8E3023] text-white text-xs font-mono cursor-pointer shrink-0"
                >
                  <Download className="w-3.5 h-3.5" />
                  Download Pack
                </button>
              </div>
            )}

            {loadingModels ? (
              <div className="flex items-center gap-2 text-xs font-mono text-neutral-600 py-6 justify-center">
                <Loader2 className="w-4 h-4 animate-spin" /> Loading model catalog...
              </div>
            ) : (
              <>
                {(
                  [
                    { label: 'Local LLM Models (Summarization & Task Extraction)', items: llmModels },
                    { label: 'Local Whisper Models (Speech-to-Text)', items: whisperModels },
                  ] as const
                ).map((group) => (
                  <div key={group.label} className="space-y-2.5">
                    <p className="font-mono text-[11px] text-neutral-500 uppercase tracking-wider">
                      {group.label}
                    </p>
                    <div className="space-y-2">
                      {group.items.map((m) => {
                        const isDl = m.download?.status === 'downloading';
                        return (
                          <div
                            key={m.id}
                            className={`rounded-2xl border p-3.5 transition-colors ${
                              m.active
                                ? 'bg-[#2A1C14]/[0.06] border-[#2A1C14]/35'
                                : 'bg-white/70 border-black/10'
                            }`}
                          >
                            <div className="flex items-start justify-between gap-3">
                              <div className="min-w-0">
                                <div className="flex items-center gap-2 flex-wrap">
                                  <span className="font-medium text-sm text-[#2A1C14]">{m.name}</span>
                                  <span className="px-2 py-0.5 rounded-md bg-black/[0.06] font-mono text-[10px] uppercase text-neutral-700">
                                    {m.tier}
                                  </span>
                                  <span className="font-mono text-[10px] text-neutral-500">
                                    {formatBytes(m.size_bytes)}
                                  </span>
                                  {m.active && (
                                    <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-emerald-700 text-white font-mono text-[10px]">
                                      <CheckCircle2 className="w-3 h-3" /> ACTIVE
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-neutral-600 mt-1">{m.description}</p>
                                <p className="font-mono text-[10px] text-neutral-500 mt-0.5">
                                  {m.languages}
                                </p>
                              </div>
                              <div className="flex items-center gap-1.5 shrink-0">
                                {isDl ? (
                                  <button
                                    type="button"
                                    onClick={() => handleCancelDownload(m.id)}
                                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg border border-[#A63A2B]/40 text-[#A63A2B] text-[11px] font-mono cursor-pointer hover:bg-[#A63A2B]/10"
                                  >
                                    <Square className="w-3 h-3" /> Cancel
                                  </button>
                                ) : m.installed ? (
                                  <>
                                    {!m.active && (
                                      <button
                                        type="button"
                                        onClick={() => handleActivate(m.id)}
                                        className="px-3 py-1.5 rounded-lg bg-[#2A1C14] text-white text-[11px] font-mono cursor-pointer"
                                      >
                                        Activate
                                      </button>
                                    )}
                                    <button
                                      type="button"
                                      onClick={() => handleDeleteModel(m.id)}
                                      className="p-1.5 rounded-lg border border-black/15 text-[#A63A2B] hover:bg-[#A63A2B]/10 cursor-pointer"
                                      aria-label={`Delete ${m.name}`}
                                    >
                                      <Trash2 className="w-3.5 h-3.5" />
                                    </button>
                                  </>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => handleDownload(m.id)}
                                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#2A1C14] text-white text-[11px] font-mono cursor-pointer hover:bg-neutral-800"
                                  >
                                    <Download className="w-3 h-3" /> {m.has_partial ? 'Resume' : 'Download'}
                                  </button>
                                )}
                              </div>
                            </div>
                            {isDl && m.download && (
                              <div className="mt-2.5">
                                <div className="h-2 rounded-full bg-black/10 overflow-hidden">
                                  <div
                                    className="h-full bg-[#A63A2B] transition-all duration-300"
                                    style={{ width: `${Math.max(2, m.download.percent)}%` }}
                                  />
                                </div>
                                <p className="font-mono text-[10px] text-neutral-600 mt-1">
                                  {m.download.percent}% · {formatBytes(m.download.bytes_downloaded)} /{' '}
                                  {formatBytes(m.download.total_bytes)} · {m.download.speed_mbps} MB/s
                                </p>
                              </div>
                            )}
                            {m.download?.status === 'error' && m.download.error && (
                              <p className="font-mono text-[10px] text-[#A63A2B] mt-1.5">
                                {m.download.error}
                              </p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}

                {/* Offline Import */}
                <div className="rounded-2xl border border-black/10 bg-white/60 p-4 space-y-2.5">
                  <p className="font-mono text-[11px] text-neutral-500 uppercase tracking-wider">
                    Offline Manual Import (.gguf / .bin)
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <select
                      value={manualImportKind}
                      onChange={(e) => setManualImportKind(e.target.value as 'llm' | 'whisper')}
                      className="px-2.5 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono"
                    >
                      <option value="llm">LLM (.gguf)</option>
                      <option value="whisper">Whisper (.bin)</option>
                    </select>
                    <input
                      value={manualImportPath}
                      onChange={(e) => setManualImportPath(e.target.value)}
                      placeholder="Optional full path (leave blank for native picker)"
                      className="flex-1 min-w-[180px] px-3 py-2 rounded-xl border border-black/15 bg-white text-xs font-mono"
                    />
                    <button
                      type="button"
                      onClick={() => handleImportModel(manualImportKind, manualImportPath)}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#2A1C14] text-white text-xs font-mono cursor-pointer"
                    >
                      <Upload className="w-3.5 h-3.5" /> Import
                    </button>
                  </div>
                </div>
              </>
            )}
          </div>
        )}

        {/* TAB 3: DESKTOP & AUDIO */}
        {tab === 'desktop' && (
          <div className="mt-5 space-y-4 text-sm">
            {settings && (
              <>
                <div className="rounded-2xl border border-black/10 bg-white/70 p-4 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div>
                    <p className="font-medium text-[#2A1C14]">Live Call Audio Source (WASAPI)</p>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      Capture both Microphone (<strong>You</strong>) and System Audio (<strong>Remote</strong>) during Zoom/Teams/Meet calls.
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
                    <p className="font-medium text-[#2A1C14]">Offline Speaker-Turn Labeling</p>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      Use the local LLM to label Speaker 1 / Speaker 2 turns on uploaded single-channel recordings.
                    </p>
                  </div>
                  <input
                    type="checkbox"
                    checked={settings.local_diarization_enabled}
                    onChange={(e) =>
                      updateSettings(
                        { local_diarization_enabled: e.target.checked },
                        'Offline speaker labeling updated.'
                      )
                    }
                    className="w-4 h-4 accent-[#2A1C14]"
                  />
                </label>

                <label className="rounded-2xl border border-black/10 bg-white/70 p-4 flex items-center justify-between gap-3 cursor-pointer">
                  <div>
                    <p className="font-medium text-[#2A1C14]">Start MiniMote with Windows</p>
                    <p className="text-xs text-neutral-600 mt-0.5">
                      Launch minimized to the system tray on login (hotkey <span className="font-mono">Ctrl+Shift+M</span> stays ready).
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
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl border border-black/15 bg-white hover:bg-neutral-50 text-xs font-mono cursor-pointer shrink-0"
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
