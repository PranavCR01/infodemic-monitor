import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { adaptResult } from "@/lib/api/result-adapter";
import { MOCK_DEBUNKED_VERIFIED, MOCK_MISINFO_PENDING } from "@/lib/api/mocks/results";
import { MOCK_T65 } from "@/lib/api/mocks/t65";
import {
  REASON_GROUPS,
  REASON_GROUP_OF,
  REVIEW_REASONS,
  groupReasons,
  isQuietClaim,
  orderClaims,
  reasonGroup,
  reasonText,
} from "@/lib/vocabulary";
import { ClaimCard } from "./ClaimCard";
import { ResultView } from "./ResultView";
import { reasonLine } from "./ReviewFlags";
import { MANY_CHIPS, MANY_REASONS } from "./t77-fixture";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  window.matchMedia = vi.fn().mockReturnValue({ matches: false }) as never;
});
beforeEach(() => window.history.replaceState(null, "", "/jobs/mock-job-t77"));

const flags = () => screen.getByRole("region", { name: /Treat this label as provisional/ });
const groupButtons = () => within(flags()).getAllByRole("button");

describe("T77 reason groups (vocabulary)", () => {
  it("maps every known reason code to a named group", () => {
    for (const code of Object.keys(REVIEW_REASONS)) {
      const g = reasonGroup(code);
      expect(REASON_GROUPS.map((x) => x.key)).toContain(g);
    }
    expect(reasonGroup("weak_evidence:c1")).toBe("evidence");
    expect(reasonGroup("judge:softened_by_context:c3")).toBe("setting");
    expect(reasonGroup("critic_escalated:c2")).toBe("second_check");
    expect(reasonGroup("judge:possible_debunk:c1")).toBe("speaker");
    expect(reasonGroup("analysis_incomplete")).toBe("incomplete");
    expect(reasonGroup("validation_failed:quotes:c3")).toBe("second_check");
  });

  it("puts unknown codes in 'other', never drops them", () => {
    expect(reasonGroup("judge:evidence_conflict:c2")).toBe("other");
    expect(reasonGroup("verdict_adjustment")).toBe("other");
    expect(reasonGroup("")).toBe("other");
    const groups = groupReasons([{ code: "something_new:c9" }, { code: "weak_evidence:c1" }]);
    expect(groups.map((g) => g.key)).toEqual(["evidence", "other"]);
  });

  it("groups the many-reason fixture with counts, losing nothing", () => {
    const groups = groupReasons(MANY_REASONS);
    expect(groups.map((g) => [g.key, g.items.length])).toEqual([
      ["evidence", 12],
      ["setting", 2],
      ["second_check", 3],
      ["speaker", 1],
      ["incomplete", 2],
      ["other", 2],
    ]);
    expect(groups.flatMap((g) => g.items)).toHaveLength(MANY_REASONS.length);
    expect(new Set(groups.flatMap((g) => g.items))).toEqual(new Set(MANY_REASONS));
  });

  it("only maps codes the vocabulary has wording for", () => {
    for (const rule of Object.keys(REASON_GROUP_OF)) expect(REVIEW_REASONS[rule]).toBeTruthy();
  });

  it("orders deciding claims first, then settled, then quiet, in time order within each", () => {
    const ordered = orderClaims(adaptResult(MANY_CHIPS).claims).map((c) => c.number);
    expect(ordered).toEqual([3, 2, 5, 7, 10, 1, 4, 6, 8, 9, 11, 12]);
  });

  it("never quiets a deciding claim, and treats a missing or unknown verdict as quiet", () => {
    expect(isQuietClaim({ verdict: "INSUFFICIENT_EVIDENCE", deciding: true })).toBe(false);
    expect(isQuietClaim({ verdict: "INSUFFICIENT_EVIDENCE", deciding: false })).toBe(true);
    expect(isQuietClaim({ verdict: "NOT_VERIFIABLE", deciding: false })).toBe(true);
    expect(isQuietClaim({ verdict: null, deciding: false })).toBe(true);
    for (const v of ["SUPPORTED", "CONTRADICTED", "MIXED", "UNSUPPORTED"] as const) {
      expect(isQuietClaim({ verdict: v, deciding: false })).toBe(false);
    }
  });
});

describe("T77 review flags on the result page", () => {
  it("shows one button per group, collapsed by default, instead of 22 chips", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    const buttons = groupButtons();
    expect(buttons).toHaveLength(6);
    for (const b of buttons) expect(b).toHaveAttribute("aria-expanded", "false");
    expect(within(flags()).queryByText(/^Claim \d+:/)).not.toBeInTheDocument();
    expect(buttons[0]).toHaveTextContent("The evidence was thin, missing or mixed");
    expect(buttons[0]).toHaveTextContent("12 reasons, 7 claims");
    expect(buttons[5]).toHaveTextContent("Other reasons");
    expect(buttons[5]).toHaveTextContent("2 reasons, 1 claim");
    expect(flags()).toHaveTextContent("22 reasons");
  });

  it("sits below the label and explanation", () => {
    const { container } = render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    const explanation = screen.getByText(/Invented explanation: the speaker promotes claim 3/);
    expect(explanation.compareDocumentPosition(flags()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(container.querySelector("#assessment-h")!.compareDocumentPosition(flags()) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("lists each claim's reason when a group is opened, and every reason is reachable", () => {
    const res = adaptResult(MANY_CHIPS);
    render(<ResultView result={res} />);
    for (const b of groupButtons()) {
      fireEvent.click(b);
      expect(b).toHaveAttribute("aria-expanded", "true");
      expect(document.getElementById(b.getAttribute("aria-controls")!)).toBeInTheDocument();
    }
    const shown = within(flags()).getAllByRole("listitem").filter((li) => !li.querySelector("button")).map((li) => li.textContent);
    expect(shown).toHaveLength(22);
    expect(shown.sort()).toEqual(res.reasons.map(reasonLine).sort());
    expect(shown).toContain(`Claim 1: ${reasonText("weak_evidence")}`);
    // Unknown codes get the generic sentence, not the code.
    expect(shown).toContain(`Claim 2: ${reasonText("judge:evidence_conflict:c2")}`);
    expect(flags().textContent).not.toMatch(/evidence_conflict|verdict_adjustment|weak_evidence|judge:/);
  });

  it("closes a group again from the keyboard-operable button", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    const b = groupButtons()[1];
    expect(b.tagName).toBe("BUTTON");
    fireEvent.click(b);
    fireEvent.click(b);
    expect(b).toHaveAttribute("aria-expanded", "false");
  });

  it("shows no flags when no review is pending", () => {
    render(<ResultView result={adaptResult(MOCK_DEBUNKED_VERIFIED)} />);
    expect(screen.queryByRole("region", { name: /provisional/ })).not.toBeInTheDocument();
  });

  it("keeps the provisional notice for a pending result with no stored reasons", () => {
    const raw = { ...MOCK_MISINFO_PENDING, review: { ...MOCK_MISINFO_PENDING.review!, reasons: [], reason_details: [] } };
    render(<ResultView result={adaptResult(raw)} />);
    expect(flags()).toBeInTheDocument();
    expect(within(flags()).queryAllByRole("button")).toHaveLength(0);
  });
});

describe("T77 quieter unsettled claims", () => {
  const cards = () => screen.getAllByRole("article");

  it("lists deciding claims first and quiet ones last, under their own heading", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    expect(cards().map((a) => a.getAttribute("aria-labelledby"))).toEqual(
      [3, 2, 5, 7, 10, 1, 4, 6, 8, 9, 11, 12].map((n) => `claim-c${n}-h`),
    );
    expect(screen.getByText("Not settled by the evidence (7)")).toBeInTheDocument();
    expect(cards().filter((a) => a.dataset.quiet === "true")).toHaveLength(7);
  });

  it("collapses quiet cards with an expand button, and opening shows the full card", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    const card = screen.getByRole("article", { name: "Claim 1" });
    const toggle = within(card).getByRole("button", { name: "Claim 1" });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    // Not colour alone: the verdict is named in text.
    expect(card).toHaveTextContent("Insufficient evidence");
    expect(within(card).queryByText("What the evidence shows")).not.toBeInTheDocument();
    expect(within(card).queryByRole("button", { name: /details/i })).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(document.getElementById(toggle.getAttribute("aria-controls")!)).toBeInTheDocument();
    expect(within(card).getByText("What the evidence shows")).toBeInTheDocument();
    expect(within(card).getByRole("button", { name: /details/i })).toBeInTheDocument();
  });

  it("keeps real-verdict and deciding cards open as before", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    for (const n of [3, 2, 5, 7, 10]) {
      const card = screen.getByRole("article", { name: `Claim ${n}` });
      expect(card.dataset.quiet).toBeUndefined();
      expect(within(card).queryByRole("button", { expanded: false })).not.toBeInTheDocument();
      expect(within(card).getByText("What the evidence shows")).toBeInTheDocument();
    }
  });

  it("keeps a deciding INSUFFICIENT_EVIDENCE claim open and first", () => {
    const raw = {
      ...MANY_CHIPS,
      deciding_claim_ids: ["c9"],
      claims: MANY_CHIPS.claims!.map((c) => ({ ...c, deciding: c.claim_id === "c9" })),
    };
    render(<ResultView result={adaptResult(raw)} />);
    expect(cards()[0].getAttribute("aria-labelledby")).toBe("claim-c9-h");
    expect(cards()[0].dataset.quiet).toBeUndefined();
  });

  it("keeps T70's on-screen quoting on a quiet card once opened", () => {
    render(<ResultView result={adaptResult(MANY_CHIPS)} />);
    const card = screen.getByRole("article", { name: "Claim 8" });
    fireEvent.click(within(card).getByRole("button", { name: "Claim 8" }));
    expect(card).toHaveTextContent("On screen");
    expect(card).toHaveTextContent(/\(on screen, 0:40\)/);
  });

  it("renders a card with absent optional fields without errors", () => {
    const c = adaptResult(MOCK_T65).claims[0];
    const bare = { ...c, verdict: null, stance: null, speakerQuote: null, contextText: null, sources: [] };
    render(<ClaimCard claim={bare} active={false} onSelect={() => {}} onSeek={() => {}} onOpen={() => {}} quiet />);
    expect(screen.getByRole("article")).toHaveTextContent("Not checked");
  });
});
