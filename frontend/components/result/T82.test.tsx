import { render, screen } from "@testing-library/react";
import { beforeAll, describe, expect, it, vi } from "vitest";
import { adaptResult } from "@/lib/api/result-adapter";
import { MOCK_NO_CLAIMS } from "@/lib/api/mocks/results";
import type { RawResult } from "@/lib/api/result-types";
import {
  DECISION_RULE_TEXT,
  REASON_GROUPS,
  REVIEW_REASONS,
  groupReasons,
  reasonGroup,
  reasonRule,
  reasonText,
} from "@/lib/vocabulary";
import { ResultView } from "./ResultView";

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

beforeAll(() => {
  Element.prototype.scrollIntoView = vi.fn();
  window.matchMedia = vi.fn().mockReturnValue({ matches: false }) as never;
});

const WORDING = "This video has no speech, so it is outside what the monitor analyses.";
const CODE = "out_of_scope:no_audio";

/** T82: a video with no usable speech (backend rule out_of_scope:no_audio). */
const MOCK_NO_AUDIO: RawResult = {
  ...MOCK_NO_CLAIMS,
  job_id: "mock-job-t82",
  filename: "silent-clip.mp4",
  explanation: WORDING,
  decision_rule: CODE,
  transcript_segments: [],
};

describe("T82 out of scope: no audio", () => {
  it("has plain wording as a decision rule and as a reason", () => {
    expect(DECISION_RULE_TEXT[CODE]).toBe(WORDING);
    expect(reasonRule(CODE)).toBe(CODE);
    expect(reasonText(CODE)).toBe(WORDING);
    expect(REVIEW_REASONS[CODE]).toBe(WORDING);
  });

  it("has its own reason group, listed first", () => {
    expect(reasonGroup(CODE)).toBe("scope");
    expect(REASON_GROUPS[0]).toEqual({ key: "scope", title: "Outside what the monitor analyses" });
    expect(groupReasons([{ code: "weak_evidence:c1" }, { code: CODE }]).map((g) => g.key)).toEqual(["scope", "evidence"]);
    expect(reasonGroup("out_of_scope:something_else")).toBe("other"); // unknown scopes are never dropped
  });

  it("leaves other reasons' rules unchanged", () => {
    expect(reasonRule("weak_evidence:c1")).toBe("weak_evidence");
    expect(reasonRule("judge:possible_debunk:c2")).toBe("possible_debunk");
    expect(reasonRule("out_of_scope")).toBe("out_of_scope");
    expect(reasonRule("judge")).toBe("judge");
    expect(reasonRule(`judge:${CODE}`)).toBe(CODE);
    expect(reasonGroup(`judge:${CODE}`)).toBe("scope");
  });

  it("shows the reason under CANNOT RECOGNIZE on the result page, with no internal names", () => {
    const { container } = render(<ResultView result={adaptResult(MOCK_NO_AUDIO)} />);
    expect(screen.getAllByText(WORDING).length).toBeGreaterThan(0);
    expect(container.textContent).not.toMatch(/out_of_scope|no_audio|CANNOT_RECOGNIZE/);
  });
});
