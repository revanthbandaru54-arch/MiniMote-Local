import { ShieldAlert, ShieldCheck, X } from 'lucide-react';

interface CloudConsentModalProps {
  open: boolean;
  providerId: string;
  providerName: string;
  dataScope: 'transcript_only' | 'audio_and_transcript';
  trainingWarning: string;
  estimatedCost60mUsd?: number;
  meetingId?: string | null;
  onDecision: (grant: boolean, standing: boolean) => void;
  onClose: () => void;
}

export function CloudConsentModal({
  open,
  providerId,
  providerName,
  dataScope,
  trainingWarning,
  estimatedCost60mUsd,
  meetingId,
  onDecision,
  onClose,
}: CloudConsentModalProps) {
  if (!open) return null;

  const isGemini = providerId === 'gemini';

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center bg-black/45 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="consent-modal-title"
    >
      <div className="glass-hero-card rounded-3xl w-full max-w-lg p-6 space-y-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-xl bg-[#A63A2B]/15 text-[#A63A2B]">
              <ShieldAlert className="w-5 h-5" />
            </div>
            <div>
              <p className="font-mono text-[10px] uppercase tracking-wider text-neutral-500">
                Cloud Data Consent Gate
              </p>
              <h3 id="consent-modal-title" className="font-dot text-xl text-[#2A1C14]">
                ALLOW {providerName.toUpperCase()}?
              </h3>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-xl hover:bg-black/5 cursor-pointer"
            aria-label="Close consent dialog"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="rounded-2xl bg-black/[0.04] border border-black/10 p-3.5 text-xs space-y-1.5">
          <p>
            <span className="font-mono text-neutral-500">Data Scope:</span>{' '}
            <strong className="text-[#2A1C14]">
              {dataScope === 'audio_and_transcript'
                ? 'Meeting Audio + Transcript Text'
                : 'Transcript Text Only (audio stays on-device)'}
            </strong>
          </p>
          {typeof estimatedCost60mUsd === 'number' && (
            <p>
              <span className="font-mono text-neutral-500">Est. 60-min cost:</span>{' '}
              <strong className="text-[#2A1C14]">${estimatedCost60mUsd.toFixed(4)} USD</strong>
            </p>
          )}
        </div>

        <div
          className={`rounded-2xl p-3.5 text-xs border leading-relaxed ${
            isGemini
              ? 'bg-amber-50 border-amber-300 text-amber-950'
              : 'bg-white/70 border-black/10 text-neutral-700'
          }`}
        >
          {trainingWarning}
        </div>

        <div className="flex flex-col sm:flex-row gap-2 pt-1">
          <button
            type="button"
            onClick={() => onDecision(true, true)}
            className="flex-1 inline-flex items-center justify-center gap-1.5 px-4 py-2.5 rounded-xl bg-[#2A1C14] hover:bg-neutral-800 text-white text-xs font-mono cursor-pointer"
          >
            <ShieldCheck className="w-3.5 h-3.5" />
            Grant Standing Consent
          </button>
          {meetingId && (
            <button
              type="button"
              onClick={() => onDecision(true, false)}
              className="px-4 py-2.5 rounded-xl border border-black/20 bg-white hover:bg-neutral-50 text-[#2A1C14] text-xs font-mono cursor-pointer"
            >
              Allow Once
            </button>
          )}
          <button
            type="button"
            onClick={() => onDecision(false, false)}
            className="px-4 py-2.5 rounded-xl border border-[#A63A2B]/40 text-[#A63A2B] hover:bg-[#A63A2B]/10 text-xs font-mono cursor-pointer"
          >
            Keep Local-Only
          </button>
        </div>
      </div>
    </div>
  );
}
