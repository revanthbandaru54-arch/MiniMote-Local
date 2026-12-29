import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Bot,
  Calendar,
  CheckCircle2,
  ExternalLink,
  FileText,
  Globe,
  Loader2,
  LogIn,
  Plus,
  Radio,
  RefreshCw,
  Shield,
  Square,
  Trash2,
} from 'lucide-react';
import type {
  AgentSessionItem,
  BriefingDocItem,
  CalendarConnectionItem,
  ScheduledMeetingItem,
} from '../types/agent';

interface AgentViewProps {
  onMeetingsChanged: () => void;
  onActiveChange?: (active: boolean) => void;
  onToast: (message: string) => void;
}

interface BrowserStatusPayload {
  browsers: { msedge: string | null; chrome: string | null };
  available: boolean;
  profile_dir: string;
  profile_initialized: boolean;
  agent_settings: {
    agent_display_name: string;
    agent_disclosure_enabled: boolean;
    agent_disclosure_message: string;
    agent_lobby_timeout_sec: number;
    agent_empty_leave_sec: number;
    agent_max_duration_min: number;
    agent_browser_channel: 'auto' | 'msedge' | 'chrome';
  };
}

interface LiveTranscriptLine {
  segment_id: string;
  speaker_label: string;
  text: string;
}

const ACTIVE_STATES = new Set(['launching', 'joining', 'in_lobby', 'recording', 'leaving', 'processing']);

export function AgentView({ onMeetingsChanged, onActiveChange, onToast }: AgentViewProps) {
  const [schedules, setSchedules] = useState<ScheduledMeetingItem[]>([]);
  const [connections, setConnections] = useState<CalendarConnectionItem[]>([]);
  const [sessions, setSessions] = useState<AgentSessionItem[]>([]);
  const [briefings, setBriefings] = useState<BriefingDocItem[]>([]);
  const [browserStatus, setBrowserStatus] = useState<BrowserStatusPayload | null>(null);
  const [loading, setLoading] = useState(true);

  // Quick Join state
  const [joinUrl, setJoinUrl] = useState('');
  const [joinTitle, setJoinTitle] = useState('');
  const [joining, setJoining] = useState(false);

  // Live WS transcript lines
  const [liveLines, setLiveLines] = useState<LiveTranscriptLine[]>([]);
  const wsRef = useRef<WebSocket | null>(null);

  // Add schedule form
  const [showAddSchedule, setShowAddSchedule] = useState(false);
  const [schTitle, setSchTitle] = useState('');
  const [schUrl, setSchUrl] = useState('');
  const [schStart, setSchStart] = useState(() => {
    const d = new Date(Date.now() + 30 * 60_000);
    return d.toISOString().slice(0, 16);
  });
  const [schPasscode, setSchPasscode] = useState('');

  // Calendar sync forms
  const [icsLabel, setIcsLabel] = useState('Work Calendar (.ics)');
  const [icsUrl, setIcsUrl] = useState('');
  const [googleClientId, setGoogleClientId] = useState('');
  const [syncingCal, setSyncingCal] = useState(false);

  // Briefing form
  const [brfTitle, setBrfTitle] = useState('');
  const [brfContent, setBrfContent] = useState('');

  // Agent settings draft
  const [displayName, setDisplayName] = useState('MiniMote AI Assistant');
  const [disclosureEnabled, setDisclosureEnabled] = useState(true);
  const [disclosureMsg, setDisclosureMsg] = useState(
    'MiniMote AI Assistant has joined to take meeting notes (mic/cam off).'
  );
  const [lobbyTimeout, setLobbyTimeout] = useState(600);
  const [emptyLeave, setEmptyLeave] = useState(180);
  const [maxDuration, setMaxDuration] = useState(120);

  const loadAll = useCallback(async () => {
    try {
      const [schRes, calRes, sesRes, brfRes, brwRes] = await Promise.all([
        fetch('/api/agent/schedules'),
        fetch('/api/agent/calendar/connections'),
        fetch('/api/agent/sessions'),
        fetch('/api/agent/briefings'),
        fetch('/api/agent/browser/status'),
      ]);
      if (schRes.ok) {
        const d = (await schRes.json()) as { schedules: ScheduledMeetingItem[] };
        setSchedules(d.schedules || []);
      }
      if (calRes.ok) {
        const d = (await calRes.json()) as { connections: CalendarConnectionItem[] };
        setConnections(d.connections || []);
      }
      if (sesRes.ok) {
        const d = (await sesRes.json()) as { sessions: AgentSessionItem[] };
        setSessions(d.sessions || []);
      }
      if (brfRes.ok) {
        const d = (await brfRes.json()) as { briefings: BriefingDocItem[] };
        setBriefings(d.briefings || []);
      }
      if (brwRes.ok) {
        const d = (await brwRes.json()) as BrowserStatusPayload;
        setBrowserStatus(d);
        if (d.agent_settings) {
          setDisplayName(d.agent_settings.agent_display_name || 'MiniMote AI Assistant');
          setDisclosureEnabled(Boolean(d.agent_settings.agent_disclosure_enabled));
          setDisclosureMsg(d.agent_settings.agent_disclosure_message || '');
          setLobbyTimeout(d.agent_settings.agent_lobby_timeout_sec || 600);
          setEmptyLeave(d.agent_settings.agent_empty_leave_sec || 180);
          setMaxDuration(d.agent_settings.agent_max_duration_min || 120);
        }
      }
    } catch {
      // ignore transient poll errors
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const activeSession = sessions.find((s) => ACTIVE_STATES.has(s.state)) || null;

  useEffect(() => {
    onActiveChange?.(Boolean(activeSession));
  }, [activeSession, onActiveChange]);

  // Subscribe to WebSocket events for active session
  useEffect(() => {
    if (!activeSession) {
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
      return;
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(`${proto}//${window.location.host}/api/agent/sessions/${activeSession.id}/events`);
    wsRef.current = ws;

    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(String(ev.data)) as {
          type?: string;
          state?: string;
          new_segments?: LiveTranscriptLine[];
          chunks_captured?: number;
          segments_transcribed?: number;
          participant_count?: number;
          audio_source?: string;
          error_detail?: string;
        };
        if (msg.type === 'transcript' && Array.isArray(msg.new_segments)) {
          setLiveLines((prev) => [...prev, ...msg.new_segments!].slice(-80));
        }
        if (msg.type === 'state') {
          void loadAll();
          if (msg.state === 'completed') {
            onMeetingsChanged();
            onToast('Autonomous meeting finished and summarized!');
          } else if (msg.state === 'failed' && msg.error_detail) {
            onToast(`Agent session failed: ${msg.error_detail}`);
          }
        }
      } catch {
        // ignore parse errors
      }
    };

    const pollId = window.setInterval(() => {
      void loadAll();
    }, 4000);

    return () => {
      window.clearInterval(pollId);
      ws.close();
      wsRef.current = null;
    };
  }, [activeSession?.id, loadAll, onMeetingsChanged, onToast]);

  const handleJoinNow = async (scheduledId?: string) => {
    setJoining(true);
    setLiveLines([]);
    try {
      const res = await fetch('/api/agent/sessions/join-now', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(
          scheduledId
            ? { scheduled_meeting_id: scheduledId }
            : { meeting_url: joinUrl.trim(), title: joinTitle.trim() || 'Google Meet Session' }
        ),
      });
      const data = (await res.json().catch(() => ({}))) as { detail?: string; id?: string };
      if (!res.ok) {
        onToast(data.detail || 'Could not start agent session.');
        return;
      }
      setJoinUrl('');
      setJoinTitle('');
      onToast('MiniMote AI Assistant is launching to join the call...');
      await loadAll();
    } finally {
      setJoining(false);
    }
  };

  const handleLeaveSession = async (sessionId: string) => {
    const res = await fetch(`/api/agent/sessions/${sessionId}/leave`, { method: 'POST' });
    if (res.ok) {
      onToast('Leaving call and preparing summary...');
      await loadAll();
    }
  };

  const handleOpenSigninBrowser = async () => {
    const res = await fetch('/api/agent/browser/signin', { method: 'POST' });
    const data = (await res.json().catch(() => ({}))) as {
      detail?: string;
      channel?: string;
      already_open?: boolean;
    };
    if (!res.ok) {
      onToast(data.detail || 'Could not open meeting browser.');
      return;
    }
    onToast(
      data.already_open
        ? 'Sign-in browser is already open.'
        : `Opened isolated ${data.channel || 'browser'} window. Sign in to Google once, then close it.`
    );
  };

  const handleSaveAgentSettings = async () => {
    const res = await fetch('/api/agent/browser/settings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        agent_display_name: displayName,
        agent_disclosure_enabled: disclosureEnabled,
        agent_disclosure_message: disclosureMsg,
        agent_lobby_timeout_sec: Number(lobbyTimeout),
        agent_empty_leave_sec: Number(emptyLeave),
        agent_max_duration_min: Number(maxDuration),
      }),
    });
    if (res.ok) {
      onToast('Agent etiquette & auto-leave settings saved.');
      await loadAll();
    }
  };

  const handleAddSchedule = async () => {
    if (!schTitle.trim() || !schUrl.trim()) {
      onToast('Enter meeting title and URL.');
      return;
    }
    const res = await fetch('/api/agent/schedules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: schTitle.trim(),
        meeting_url: schUrl.trim(),
        scheduled_start: new Date(schStart).toISOString(),
        passcode: schPasscode.trim() || undefined,
        auto_join_enabled: true,
      }),
    });
    if (res.ok) {
      setSchTitle('');
      setSchUrl('');
      setSchPasscode('');
      setShowAddSchedule(false);
      onToast('Meeting scheduled (passcode encrypted in DPAPI vault).');
      await loadAll();
    } else {
      const err = (await res.json().catch(() => ({}))) as { detail?: string };
      onToast(err.detail || 'Failed to schedule meeting.');
    }
  };

  const handleToggleAutoJoin = async (item: ScheduledMeetingItem) => {
    await fetch(`/api/agent/schedules/${item.id}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ auto_join_enabled: !item.auto_join_enabled }),
    });
    await loadAll();
  };

  const handleDeleteSchedule = async (id: string) => {
    await fetch(`/api/agent/schedules/${id}`, { method: 'DELETE' });
    await loadAll();
  };

  const handleAddIcs = async () => {
    if (!icsUrl.trim()) {
      onToast('Paste an .ics calendar feed URL.');
      return;
    }
    setSyncingCal(true);
    try {
      const res = await fetch('/api/agent/calendar/ics', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label: icsLabel.trim() || 'ICS Feed', ics_url: icsUrl.trim() }),
      });
      const data = (await res.json().catch(() => ({}))) as {
        sync?: { created?: number; error?: string };
        detail?: string;
      };
      if (!res.ok) {
        onToast(data.detail || 'Could not add .ics feed.');
        return;
      }
      setIcsUrl('');
      onToast(
        data.sync?.error
          ? `Feed saved (sync warning: ${data.sync.error})`
          : `Calendar connected · ${data.sync?.created ?? 0} meeting(s) imported.`
      );
      await loadAll();
    } finally {
      setSyncingCal(false);
    }
  };

  const handleConnectGoogleOAuth = async () => {
    const res = await fetch('/api/agent/calendar/connect', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ client_id: googleClientId.trim() || undefined }),
    });
    const data = (await res.json().catch(() => ({}))) as { auth_url?: string; detail?: string };
    if (!res.ok || !data.auth_url) {
      onToast(data.detail || 'Provide a Google OAuth Client ID or use Zero-Setup .ics.');
      return;
    }
    window.open(data.auth_url, '_blank', 'noopener,noreferrer');
    onToast('Opened Google OAuth consent screen in browser.');
  };

  const handleSyncAll = async () => {
    setSyncingCal(true);
    try {
      const res = await fetch('/api/agent/calendar/sync', { method: 'POST' });
      if (res.ok) {
        onToast('Calendars synced.');
        await loadAll();
      }
    } finally {
      setSyncingCal(false);
    }
  };

  const handleAddBriefing = async () => {
    if (!brfTitle.trim() || !brfContent.trim()) return;
    const res = await fetch('/api/agent/briefings', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: brfTitle.trim(), content_text: brfContent.trim() }),
    });
    if (res.ok) {
      setBrfTitle('');
      setBrfContent('');
      onToast('Pre-meeting briefing saved.');
      await loadAll();
    }
  };

  return (
    <main className="mx-auto max-w-[920px] w-full px-4 py-6 sm:py-8 space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-wider text-neutral-500">
            Mode A · Autonomous Silent Notetaker
          </p>
          <h1 className="font-dot text-3xl text-[#2A1C14] mt-1">MEETING AGENT</h1>
        </div>
        <div className="flex items-center gap-2 text-[11px] font-mono">
          <span className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-white/80 border border-black/10 text-[#2A1C14]">
            <Shield className="w-3.5 h-3.5 text-emerald-700" />
            Mic/Cam Always Off · Disclosed Join
          </span>
        </div>
      </div>

      {/* Quick Join Bar */}
      <section className="glass-hero-card rounded-3xl p-5 sm:p-6 space-y-3">
        <div className="flex items-center gap-2 text-sm font-medium text-[#2A1C14]">
          <Bot className="w-4 h-4 text-[#A63A2B]" />
          Quick Join Google Meet
        </div>
        <div className="grid sm:grid-cols-12 gap-2.5">
          <input
            value={joinUrl}
            onChange={(e) => setJoinUrl(e.target.value)}
            placeholder="https://meet.google.com/abc-defg-hij"
            className="sm:col-span-6 px-3.5 py-2.5 rounded-xl border border-black/15 bg-white text-xs font-mono"
          />
          <input
            value={joinTitle}
            onChange={(e) => setJoinTitle(e.target.value)}
            placeholder="Meeting title (optional)"
            className="sm:col-span-3 px-3.5 py-2.5 rounded-xl border border-black/15 bg-white text-xs"
          />
          <button
            type="button"
            disabled={joining || !joinUrl.trim() || Boolean(activeSession)}
            onClick={() => void handleJoinNow()}
            className="sm:col-span-3 inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#2A1C14] hover:bg-neutral-800 disabled:opacity-50 text-white text-xs font-mono cursor-pointer"
          >
            {joining ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Radio className="w-3.5 h-3.5" />}
            Join Silently
          </button>
        </div>
        {!browserStatus?.available && !loading && (
          <p className="text-[11px] font-mono text-[#A63A2B]">
            Microsoft Edge or Google Chrome not detected. Install Edge or Chrome to enable autonomous joining.
          </p>
        )}
      </section>

      {/* Active Live Session Panel */}
      {activeSession && (
        <section className="rounded-3xl bg-[#2A1C14] text-[#F4EFE6] p-5 sm:p-6 space-y-4 shadow-xl">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div className="space-y-1">
              <div className="flex items-center gap-2 flex-wrap">
                <span className="inline-block w-2.5 h-2.5 rounded-full bg-[#A63A2B] animate-pulse" />
                <span className="font-mono text-xs uppercase tracking-wider">
                  {activeSession.state.replace('_', ' ')}
                </span>
                <span className="px-2 py-0.5 rounded-md bg-white/15 font-mono text-[10px]">
                  {activeSession.audio_source === 'browser_webrtc'
                    ? 'WebRTC Isolated'
                    : activeSession.audio_source}
                </span>
              </div>
              <p className="text-xs font-mono text-white/70 truncate max-w-md">
                {activeSession.meeting_url}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void handleLeaveSession(activeSession.id)}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#A63A2B] hover:bg-[#8E3023] text-white text-xs font-mono cursor-pointer shrink-0"
            >
              <Square className="w-3.5 h-3.5" />
              Leave &amp; Summarize
            </button>
          </div>
          <div className="grid grid-cols-3 gap-2 text-center font-mono text-[11px]">
            <div className="rounded-xl bg-white/10 p-2.5">
              <div className="text-white/60 text-[10px]">Participants</div>
              <div className="text-base font-bold">{activeSession.participant_count}</div>
            </div>
            <div className="rounded-xl bg-white/10 p-2.5">
              <div className="text-white/60 text-[10px]">Chunks</div>
              <div className="text-base font-bold">{activeSession.chunks_captured}</div>
            </div>
            <div className="rounded-xl bg-white/10 p-2.5">
              <div className="text-white/60 text-[10px]">Segments</div>
              <div className="text-base font-bold">{activeSession.segments_transcribed}</div>
            </div>
          </div>
          <div className="rounded-2xl bg-black/30 p-3 max-h-40 overflow-y-auto space-y-1.5 text-xs">
            {liveLines.length === 0 ? (
              <p className="font-mono text-[11px] text-white/50">
                Waiting for remote WebRTC audio chunks (live Vulkan whisper-server active)...
              </p>
            ) : (
              liveLines.map((ln, idx) => (
                <p key={`${ln.segment_id}-${idx}`}>
                  <span className="font-mono text-[#E7B6A9]">{ln.speaker_label}:</span> {ln.text}
                </p>
              ))
            )}
          </div>
        </section>
      )}

      {/* Browser Identity & Etiquette */}
      <section className="glass-hero-card rounded-3xl p-5 sm:p-6 space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="font-medium text-[#2A1C14] flex items-center gap-2">
              <Globe className="w-4 h-4" /> Isolated Meeting Browser &amp; Etiquette
            </h2>
            <p className="text-xs text-neutral-600 mt-0.5">
              Uses your installed Edge/Chrome in an isolated profile. Sign in once for authenticated Google Meet calls.
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleOpenSigninBrowser()}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-[#2A1C14] text-white text-xs font-mono cursor-pointer shrink-0"
          >
            <LogIn className="w-3.5 h-3.5" />
            Sign In to Meeting Browser
          </button>
        </div>

        <div className="grid sm:grid-cols-2 gap-3 text-xs">
          <div>
            <label className="font-mono text-[10px] uppercase text-neutral-500">Display Name</label>
            <input
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="mt-1 w-full px-3 py-2 rounded-xl border border-black/15 bg-white"
            />
          </div>
          <div className="grid grid-cols-3 gap-2">
            <div>
              <label className="font-mono text-[10px] uppercase text-neutral-500">Lobby (s)</label>
              <input
                type="number"
                value={lobbyTimeout}
                onChange={(e) => setLobbyTimeout(Number(e.target.value))}
                className="mt-1 w-full px-2 py-2 rounded-xl border border-black/15 bg-white font-mono"
              />
            </div>
            <div>
              <label className="font-mono text-[10px] uppercase text-neutral-500">Empty (s)</label>
              <input
                type="number"
                value={emptyLeave}
                onChange={(e) => setEmptyLeave(Number(e.target.value))}
                className="mt-1 w-full px-2 py-2 rounded-xl border border-black/15 bg-white font-mono"
              />
            </div>
            <div>
              <label className="font-mono text-[10px] uppercase text-neutral-500">Max (m)</label>
              <input
                type="number"
                value={maxDuration}
                onChange={(e) => setMaxDuration(Number(e.target.value))}
                className="mt-1 w-full px-2 py-2 rounded-xl border border-black/15 bg-white font-mono"
              />
            </div>
          </div>
        </div>

        <div className="flex flex-col sm:flex-row sm:items-center gap-3 text-xs">
          <label className="inline-flex items-center gap-2 shrink-0 cursor-pointer">
            <input
              type="checkbox"
              checked={disclosureEnabled}
              onChange={(e) => setDisclosureEnabled(e.target.checked)}
              className="accent-[#2A1C14]"
            />
            Post 1-line chat disclosure on join
          </label>
          <input
            value={disclosureMsg}
            onChange={(e) => setDisclosureMsg(e.target.value)}
            disabled={!disclosureEnabled}
            className="flex-1 px-3 py-1.5 rounded-xl border border-black/15 bg-white disabled:opacity-50"
          />
          <button
            type="button"
            onClick={() => void handleSaveAgentSettings()}
            className="px-3.5 py-1.5 rounded-xl border border-black/20 bg-white hover:bg-neutral-50 font-mono text-[11px] cursor-pointer shrink-0"
          >
            Save
          </button>
        </div>
      </section>

      {/* Upcoming Schedule & Calendar Sync */}
      <section className="glass-hero-card rounded-3xl p-5 sm:p-6 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium text-[#2A1C14] flex items-center gap-2">
            <Calendar className="w-4 h-4" /> Scheduled Meetings &amp; Calendar Sync
          </h2>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={syncingCal}
              onClick={() => void handleSyncAll()}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl border border-black/15 bg-white text-[11px] font-mono cursor-pointer"
            >
              <RefreshCw className={`w-3 h-3 ${syncingCal ? 'animate-spin' : ''}`} /> Sync
            </button>
            <button
              type="button"
              onClick={() => setShowAddSchedule((v) => !v)}
              className="inline-flex items-center gap-1 px-3 py-1.5 rounded-xl bg-[#2A1C14] text-white text-[11px] font-mono cursor-pointer"
            >
              <Plus className="w-3 h-3" /> Add Meeting
            </button>
          </div>
        </div>

        {showAddSchedule && (
          <div className="rounded-2xl border border-black/12 bg-white/80 p-4 grid sm:grid-cols-2 gap-2.5 text-xs">
            <input
              value={schTitle}
              onChange={(e) => setSchTitle(e.target.value)}
              placeholder="Meeting title"
              className="px-3 py-2 rounded-xl border border-black/15 bg-white"
            />
            <input
              value={schUrl}
              onChange={(e) => setSchUrl(e.target.value)}
              placeholder="https://meet.google.com/..."
              className="px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
            />
            <input
              type="datetime-local"
              value={schStart}
              onChange={(e) => setSchStart(e.target.value)}
              className="px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
            />
            <div className="flex gap-2">
              <input
                value={schPasscode}
                onChange={(e) => setSchPasscode(e.target.value)}
                placeholder="Passcode (optional, DPAPI)"
                className="flex-1 px-3 py-2 rounded-xl border border-black/15 bg-white font-mono"
              />
              <button
                type="button"
                onClick={() => void handleAddSchedule()}
                className="px-3.5 py-2 rounded-xl bg-[#A63A2B] text-white font-mono cursor-pointer"
              >
                Save
              </button>
            </div>
          </div>
        )}

        {/* Calendar Connect Strip */}
        <div className="grid sm:grid-cols-2 gap-3 text-xs">
          <div className="rounded-2xl border border-black/10 bg-white/60 p-3 space-y-2">
            <p className="font-mono text-[10px] uppercase text-neutral-500">
              Zero-Setup .ICS Feed URL
            </p>
            <input
              value={icsLabel}
              onChange={(e) => setIcsLabel(e.target.value)}
              placeholder="Label"
              className="w-full px-2.5 py-1.5 rounded-lg border border-black/15 bg-white"
            />
            <div className="flex gap-1.5">
              <input
                value={icsUrl}
                onChange={(e) => setIcsUrl(e.target.value)}
                placeholder="https://calendar.google.com/.../basic.ics"
                className="flex-1 px-2.5 py-1.5 rounded-lg border border-black/15 bg-white font-mono text-[11px]"
              />
              <button
                type="button"
                onClick={() => void handleAddIcs()}
                className="px-3 py-1.5 rounded-lg bg-[#2A1C14] text-white font-mono text-[11px] cursor-pointer"
              >
                Add
              </button>
            </div>
          </div>

          <div className="rounded-2xl border border-black/10 bg-white/60 p-3 space-y-2">
            <p className="font-mono text-[10px] uppercase text-neutral-500">
              Google Calendar OAuth2 (PKCE)
            </p>
            <input
              value={googleClientId}
              onChange={(e) => setGoogleClientId(e.target.value)}
              placeholder="Desktop OAuth Client ID (optional if env set)"
              className="w-full px-2.5 py-1.5 rounded-lg border border-black/15 bg-white font-mono text-[11px]"
            />
            <button
              type="button"
              onClick={() => void handleConnectGoogleOAuth()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-black/20 bg-white hover:bg-neutral-50 font-mono text-[11px] cursor-pointer"
            >
              <ExternalLink className="w-3 h-3" /> Connect Google Calendar
            </button>
          </div>
        </div>

        {connections.length > 0 && (
          <div className="flex flex-wrap gap-2">
            {connections.map((c) => (
              <span
                key={c.id}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-emerald-50 border border-emerald-200 text-emerald-900 font-mono text-[10px]"
              >
                <CheckCircle2 className="w-3 h-3" /> {c.label}
              </span>
            ))}
          </div>
        )}

        {/* Schedules List */}
        <div className="space-y-2">
          {schedules.length === 0 ? (
            <p className="text-xs font-mono text-neutral-500 py-3">
              No scheduled meetings yet. Add one manually or connect an .ics / Google Calendar feed.
            </p>
          ) : (
            schedules.map((item) => (
              <div
                key={item.id}
                className="rounded-2xl border border-black/10 bg-white/75 p-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
              >
                <div className="min-w-0">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-medium text-[#2A1C14]">{item.title}</span>
                    <span className="px-2 py-0.5 rounded bg-black/[0.06] font-mono text-[10px] uppercase">
                      {item.platform.replace('_', ' ')}
                    </span>
                    <span className="px-2 py-0.5 rounded bg-[#2A1C14]/10 font-mono text-[10px] uppercase">
                      {item.status}
                    </span>
                  </div>
                  <p className="font-mono text-[10px] text-neutral-500 mt-0.5 truncate">
                    {new Date(item.scheduled_start).toLocaleString()} · {item.meeting_url}
                  </p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <label className="inline-flex items-center gap-1 font-mono text-[10px] cursor-pointer">
                    <input
                      type="checkbox"
                      checked={item.auto_join_enabled}
                      onChange={() => void handleToggleAutoJoin(item)}
                      className="accent-[#2A1C14]"
                    />
                    Auto
                  </label>
                  {item.platform === 'google_meet' && !activeSession && (
                    <button
                      type="button"
                      onClick={() => void handleJoinNow(item.id)}
                      className="px-2.5 py-1 rounded-lg bg-[#2A1C14] text-white font-mono text-[10px] cursor-pointer"
                    >
                      Join
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleDeleteSchedule(item.id)}
                    className="p-1.5 rounded-lg text-[#A63A2B] hover:bg-[#A63A2B]/10 cursor-pointer"
                    aria-label="Delete schedule"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
            ))
          )}
        </div>
      </section>

      {/* Pre-Meeting Briefings */}
      <section className="glass-hero-card rounded-3xl p-5 sm:p-6 space-y-3">
        <h2 className="font-medium text-[#2A1C14] flex items-center gap-2">
          <FileText className="w-4 h-4" /> Pre-Meeting Briefing Docs
        </h2>
        <div className="grid sm:grid-cols-12 gap-2 text-xs">
          <input
            value={brfTitle}
            onChange={(e) => setBrfTitle(e.target.value)}
            placeholder="Briefing title"
            className="sm:col-span-4 px-3 py-2 rounded-xl border border-black/15 bg-white"
          />
          <input
            value={brfContent}
            onChange={(e) => setBrfContent(e.target.value)}
            placeholder="Key agenda, acronyms, or participant notes..."
            className="sm:col-span-6 px-3 py-2 rounded-xl border border-black/15 bg-white"
          />
          <button
            type="button"
            onClick={() => void handleAddBriefing()}
            className="sm:col-span-2 px-3 py-2 rounded-xl bg-[#2A1C14] text-white font-mono cursor-pointer"
          >
            Add
          </button>
        </div>
        {briefings.length > 0 && (
          <div className="space-y-1.5">
            {briefings.map((b) => (
              <div
                key={b.id}
                className="rounded-xl border border-black/10 bg-white/70 px-3 py-2 flex items-center justify-between gap-2 text-xs"
              >
                <div className="min-w-0">
                  <strong className="text-[#2A1C14]">{b.title}</strong>
                  <p className="text-neutral-600 truncate">{b.content_text}</p>
                </div>
                <button
                  type="button"
                  onClick={async () => {
                    await fetch(`/api/agent/briefings/${b.id}`, { method: 'DELETE' });
                    await loadAll();
                  }}
                  className="p-1 text-[#A63A2B] hover:bg-[#A63A2B]/10 rounded cursor-pointer"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
