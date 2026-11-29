"use client";

import { forwardRef, useState } from "react";
import { Icon, StanceChip, VerdictChip } from "@/components/ui";
import { clock, evidenceText, type Claim } from "@/lib/api/result-adapter";
import { claimMeaning, EVIDENCE_LEVEL_DISPLAY, uncheckedText, VERDICTS } from "@/lib/vocabulary";
import { openButtonId, toggleButtonId } from "./ClaimDrawer";

const MODALITY: Record<"speech" | "screen", { icon: string; text: string }> = {
  speech: { icon: "mic", text: "Speech" },
  screen: { icon: "screen", text: "On screen" },
};

function Tag({ icon, children }: { icon: string; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-sm border border-line px-1.5 text-cap font-semibold text-ink-2">
      <Icon name={icon} className="!h-3 !w-3" />
      {children}
    </span>
  );
}

type Props = {
  claim: Claim;
  active: boolean;
  onSelect: () => void;
  onSeek: (s: number) => void;
  onOpen: () => void;
  /**
   * T77: a claim the evidence could not settle (INSUFFICIENT_EVIDENCE, NOT_VERIFIABLE
   * or no verdict) that did not decide the label. Shown collapsed with less weight;
   * opening it shows the same card as any other claim.
   */
  quiet?: boolean;
};

export const ClaimCard = forwardRef<HTMLElement, Props>(function ClaimCard({ claim: c, active, onSelect, onSeek, onOpen, quiet = false }, ref) {
  const [expanded, setExpanded] = useState(false);
  const collapsed = quiet && !expanded;
  const bodyId = `claim-${c.id}-body`;
  const modalities = c.modality === "both" ? (["speech", "screen"] as const) : c.modality ? [c.modality] : [];
  // T65: the backend's best-overlap words when sent, else the first stance quote.
  const quote = c.speakerQuote;
  const frame = quiet
    ? `gap-2 border-dashed bg-surface-2 p-3 ${active ? "border-primary outline outline-1 outline-primary" : "border-line"}`
    : `gap-3 bg-surface p-4 ${active ? "border-primary shadow-2 outline outline-1 outline-primary" : "border-line shadow-1"}`;
  return (
    <article
      ref={ref}
      aria-labelledby={`claim-${c.id}-h`}
      data-quiet={quiet ? "true" : undefined}
      onClick={onSelect}
      className={`flex scroll-mt-20 flex-col rounded-lg border ${frame}`}
    >
      <header className="flex flex-wrap items-center gap-2">
        <h3 id={`claim-${c.id}-h`} className={quiet ? "text-small font-semibold text-ink-2" : "text-h3 text-ink"}>
          {quiet ? (
            <button
              id={toggleButtonId(c.id)}
              type="button"
              aria-expanded={expanded}
              aria-controls={bodyId}
              onClick={(e) => {
                e.stopPropagation();
                setExpanded((x) => !x);
                onSelect();
              }}
              className="inline-flex items-center gap-1 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
            >
              <Icon name={expanded ? "chevd" : "chevr"} className="!h-3.5 !w-3.5" />
              Claim {c.number}
            </button>
          ) : (
            <>Claim {c.number}</>
          )}
        </h3>
        <button type="button" onClick={(e) => { e.stopPropagation(); onSeek(c.start); onSelect(); }} className="font-mono text-small text-primary hover:underline" aria-label={`Play claim ${c.number} from ${clock(c.start)}`}>
          {clock(c.start)}–{clock(c.end)}
        </button>
        {modalities.map((m) => (
          <Tag key={m} icon={MODALITY[m].icon}>
            {MODALITY[m].text}
          </Tag>
        ))}
        {c.deciding && (
          <span className="inline-flex items-center gap-1 rounded-sm bg-ink px-1.5 text-cap font-semibold text-bg">
            <Icon name="star" className="!h-3 !w-3" /> Decided the label
          </span>
        )}
        {quiet && (
          // Text, not colour, says why the card is quiet: the verdict's own name.
          <span className="text-cap text-ink-2">· {c.verdict ? VERDICTS[c.verdict].display : uncheckedText(c)}</span>
        )}
      </header>

      <p className={quiet ? "font-serif text-[15px] leading-[22px] text-ink-2" : "font-serif text-[17px] leading-[26px] text-ink"}>{c.text}</p>
      {!collapsed && (
      <div id={bodyId} className="flex flex-col gap-3">
      {c.contextText && <p className="text-small text-ink-2">{c.contextText}</p>}

      <div className="flex flex-col gap-1.5">
        <p className="text-cap font-semibold uppercase tracking-wider text-ink-3">What the speaker does</p>
        <div className="flex flex-wrap items-start gap-2">
          {c.stance ? <StanceChip stance={c.stance} /> : <span className="text-small text-ink-2">Not assessed</span>}
          {quote && (
            <span className="text-small text-ink-2">
              <q>{quote.text}</q>{" "}
              <span className="font-mono text-cap text-ink-3">({quote.source === "screen" ? "on screen, " : ""}{clock(quote.at ?? c.start)})</span>
            </span>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-1.5">
        <p className="text-cap font-semibold uppercase tracking-wider text-ink-3">What the evidence shows</p>
        <div className="flex flex-wrap items-center gap-2">
          {c.verdict ? <VerdictChip verdict={c.verdict} /> : <span className="text-small text-ink-2">{uncheckedText(c)}</span>}
          <span className="text-small text-ink-2">{evidenceText(c.evidence, EVIDENCE_LEVEL_DISPLAY)}</span>
        </div>
        {c.verdictExplanation && <p className="text-small text-ink">{c.verdictExplanation}</p>}
      </div>

      {c.stance && c.verdict && (
        <p className="border-l-2 border-line-input pl-3 text-small font-medium text-ink">{claimMeaning(c.stance, c.verdict)}</p>
      )}

      <button
        id={openButtonId(c.id)}
        type="button"
        onClick={(e) => {
          e.stopPropagation();
          onOpen();
        }}
        className="inline-flex w-fit items-center gap-1 text-small font-semibold text-primary hover:underline"
      >
        {c.sources.length > 0 ? `Sources (${c.sources.length}) and details` : "Details"}
        <Icon name="chevr" className="!h-3.5 !w-3.5" />
      </button>
      </div>
      )}
    </article>
  );
});
