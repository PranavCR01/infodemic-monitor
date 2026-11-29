"use client";

import { useId, useState } from "react";
import { Icon } from "@/components/ui";
import type { Reason } from "@/lib/api/result-adapter";
import { groupReasons } from "@/lib/vocabulary";

/** "Claim 3: ..." for a claim's reason, the plain text for a video-level one (as before T77). */
export function reasonLine(r: Reason): string {
  return r.claimNumber ? `Claim ${r.claimNumber}: ${r.text}` : r.text;
}

function claimsPhrase(items: Reason[]): string | null {
  const n = new Set(items.map((r) => r.claimNumber).filter((x): x is number => x !== null)).size;
  return n === 0 ? null : n === 1 ? "1 claim" : `${n} claims`;
}

function Group({ title, items }: { title: string; items: Reason[] }) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const claims = claimsPhrase(items);
  return (
    <li className="rounded-sm border border-warn-bd bg-surface">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-2 px-3 py-2 text-left text-small text-ink hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary"
      >
        <Icon name={open ? "chevd" : "chevr"} className="!h-3.5 !w-3.5 shrink-0 text-ink-2" />
        <span className="flex-1 font-semibold">{title}</span>{" "}
        <span className="shrink-0 text-cap text-ink-2">
          {items.length} {items.length === 1 ? "reason" : "reasons"}
          {claims ? `, ${claims}` : ""}
        </span>
      </button>
      {open && (
        <ul id={panelId} className="flex flex-col gap-1.5 border-t border-warn-bd px-3 py-2">
          {items.map((r, i) => (
            <li key={i} className="flex items-start gap-1.5 text-small text-ink">
              <Icon name="flag" className="mt-0.5 !h-3.5 !w-3.5 shrink-0 text-warn-fg" />
              <span>{reasonLine(r)}</span>
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * T77: why a pending result is waiting for a reviewer. Reasons are grouped in plain
 * language with counts, collapsed by default; opening a group lists each reason.
 * Shown below the label and explanation, so the assessment is read first. A labelled
 * region, not a live region: opening a group must not be announced as a status change.
 */
export function ReviewFlags({ reasons }: { reasons: Reason[] }) {
  const groups = groupReasons(reasons);
  return (
    <section aria-labelledby="review-flags-h" className="flex gap-3 rounded-md border border-warn-bd bg-warn-bg p-4 text-warn-fg">
      <Icon name="flag" className="mt-0.5" />
      <div className="flex flex-1 flex-col gap-2">
        <h2 id="review-flags-h" className="text-h3">
          Waiting for a reviewer. Treat this label as provisional.
        </h2>
        {groups.length > 0 && (
          <>
            <p className="text-small text-ink">
              Why it was sent for review ({reasons.length} {reasons.length === 1 ? "reason" : "reasons"}). Open a group to see each one.
            </p>
            <ul className="flex flex-col gap-1.5">
              {groups.map((g) => (
                <Group key={g.key} title={g.title} items={g.items} />
              ))}
            </ul>
          </>
        )}
      </div>
    </section>
  );
}
