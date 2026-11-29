import { describe, expect, it } from "vitest";
import { adaptResult } from "@/lib/api/result-adapter";
import { MOCK_MISINFO_PENDING } from "@/lib/api/mocks/results";
import { NOT_CHECKED, NOT_SELECTED, reasonGroup, reasonText, uncheckedText } from "@/lib/vocabulary";

// T75 (label_policy v2) adds four review reasons and claims that were not selected for checking.
describe("T75 review reasons", () => {
  it.each([
    ["judge:partly_inaccurate:c3", "evidence", /side point/],
    ["judge:contested_contradiction:c2", "evidence", /Credible sources disagree/],
    ["judge:evidence_not_applicable:c4", "setting", /different population or setting/],
    ["judge:frame_disagrees", "speaker", /presents its claims/],
  ])("%s has its own text and group, not the generic fallback", (code, group, text) => {
    expect(reasonText(code)).toMatch(text);
    expect(reasonText(code)).not.toBe("Flagged for a person to check.");
    expect(reasonGroup(code)).toBe(group);
  });
});

describe("claims not selected for checking", () => {
  it("say why they were not checked", () => {
    expect(uncheckedText({ notSelected: true })).toBe(NOT_SELECTED);
    expect(uncheckedText({ notSelected: false })).toBe(NOT_CHECKED);
    expect(uncheckedText({})).toBe(NOT_CHECKED);
  });

  it("the adapter reads verification_status, and its absence means checked", () => {
    const raw = structuredClone(MOCK_MISINFO_PENDING);
    const claims = raw.claims!;
    expect(claims.length).toBeGreaterThan(1);
    claims[0].verification_status = "not_selected";
    const adapted = adaptResult(raw).claims;
    expect(adapted.find((c) => c.id === claims[0].claim_id)?.notSelected).toBe(true);
    expect(adapted.filter((c) => c.id !== claims[0].claim_id).every((c) => !c.notSelected)).toBe(true);
  });
});
