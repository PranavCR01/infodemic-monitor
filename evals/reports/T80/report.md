# T80: free replay attributing label_policy v2's drop on T78's states

**Status: awaiting review. DO NOT MERGE.** This was a free offline replay: **0 model calls, $0**. No product code, prompt, rule or default was changed.

## Headline

The judge and review layers explain almost none of v2's drop. All three v2 losses (v69, v71, v87) and the one gain (v95) stay exactly as T78 had them under **every** judge-level configuration: aggregation off, selection off, v1 rules, and post-checks undone. They come from upstream of the judge: what was extracted, what was selected, what retrieval found, and what the verifier answered.

| T66's 18 videos | correct |
|---|---|
| v1 on T66's states (T75 replay; reference) | 11 |
| **R0** v2 as T78 ran it (reproduces T78 exactly) | **9** |
| **R1** v2, CENTRAL_AGGREGATION off | **10** (+v23) |
| **R2** v2, CLAIM_SELECTION + CENTRAL_AGGREGATION off (lower bound) | **10** (= R1 by construction) |
| **R3** v1 rules on T78's verdicts, post-check undone | **10** (+v23) |
| **R4** R1 + T74 post-check undone | **10** (+v23) |
| gold verdicts on matched claims, v1 rules / v2 rules | 14 / 13 |
| gold verdicts also on matched *unselected* claims, v1 / v2 | 14 / 13 |

On all 20 videos: R0 11, R1–R4 12, gold-verdict v1 15 / v2 14 (16 / 15 with unselected claims filled).

How the 11 → 9 splits:
- **Rules layer (v2 rules vs v1 rules on the same T78 verdicts, R0 vs R3): −1.** This is v23 alone, and it is entirely CENTRAL_AGGREGATION. v23 was wrong under v1 too, so this is a gain v2 threw away, not a v1 video it broke.
- **Upstream layer (T66 run vs T78 run, both judged with v1 rules): −1 net.** That is −3 (v69, v71, v87) and +2 (v95, and v23 once aggregation is off).

The gold-verdict counterfactual says the same thing from the other side. With perfect verdicts, v2's rules score 13 against v1's 14, and the only difference is v23 again.

## How "no model calls" was guaranteed

- Only deterministic code runs: `judge.judge` with no model caller (template explanation), `review_policy.evaluate`, `routing.verdicts_for_judge`, and the T74 post-check undone from its own stored codes. Nothing upstream of the judge is re-run.
- The script blocks outbound connections for the whole replay. `socket.connect`, `connect_ex` and `getaddrinfo` raise `NetworkBlocked`. Provider API key variables are also removed from the environment. The only thing that runs before the block is a local `git show` of T78's states. A test checks the block.
- No model client is constructed anywhere in the replay path. The stored `model_calls` are read only as data.

## Inputs and rules

- **States:** `evals/reports/T78/videos/*.json` on `origin/eval/T78` @ a09ea86, PR #168. They are read with `git show`; eval/T78 was not merged and none of its files were copied here.
- **TUNE only:** `t67.tune_rows()` keeps only `split == tune` rows of `videos.csv`, and only those videos' claims. Each of the 20 videos is asserted `split == "tune"` before its state is used.
  - No test-split file was opened.
  - eval/T76, data/golden-label-set and data/t76-* were not fetched.
- **Code:** `langgraph-build` @ b3b927b (base of branch `eval/T80`). The switches are set through `routing.apply_label_policy` plus overrides inside a context manager, and restored afterwards. The script asserts `matching_label_policy() == "v1"` before and after.
- **R0 check:** R0 reproduces T78's stored label, rule, deciding claims, review flag and full review-reason list on **all 20** videos. The script asserts this and stops otherwise.

## Per-video table

✓/✗ is agreement with gold. **(Δ)** marks a label that differs from R0. "v1 on T66" is T75's replay on T66's stored states. It uses a different extraction, so its claim ids do not match T78's.

Columns R3_stored and S_keep_off are sensitivities and not among the requested configurations:
- **R3_stored:** v1 rules on the stored, post-checked verdicts.
- **S_keep_off:** R3 with T67 change 1 off. Change 1 keeps a verdict the critic still objected to when the budget ran out. It is on in both v1 and v2.

| video | gold | v1 on T66 | R0 | R1 | R2 | R3 | R4 | R3_stored | S_keep_off | gold-verdict v1 | gold-verdict v2 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| v135 | NO_MISINFO | n/a | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | CANNOT_REC ✗ (Δ) | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v95 | NO_MISINFO | CANNOT_REC ✗ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ | NO_MISINFO ✓ |
| v65 | CANNOT_REC | MISINFO ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | CANNOT_REC ✓ (Δ) | CANNOT_REC ✓ (Δ) | CANNOT_REC ✓ (Δ) |
| v176 | CANNOT_REC | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| **v69** | NO_MISINFO | NO_MISINFO ✓ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | NO_MISINFO ✓ (Δ) | NO_MISINFO ✓ (Δ) |
| v109 | MISINFO | NO_MISINFO ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | NO_MISINFO ✗ (Δ) | NO_MISINFO ✗ (Δ) |
| v150 | CANNOT_REC | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v11 | CANNOT_REC | MISINFO ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | DEBUNKING ✗ | CANNOT_REC ✓ (Δ) | DEBUNKING ✗ | DEBUNKING ✗ |
| v39 | DEBUNKING | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ | DEBUNKING ✓ |
| **v23** | DEBUNKING | MISINFO ✗ | CANNOT_REC ✗ | **DEBUNKING ✓ (Δ)** | **DEBUNKING ✓ (Δ)** | **DEBUNKING ✓ (Δ)** | **DEBUNKING ✓ (Δ)** | DEBUNKING ✓ (Δ) | CANNOT_REC ✗ | DEBUNKING ✓ (Δ) | CANNOT_REC ✗ |
| v120 | MISINFO | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ |
| v92 | CANNOT_REC | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | CANNOT_REC ✓ (Δ) | CANNOT_REC ✓ (Δ) |
| v114 | MISINFO | DEBUNKING ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ | CANNOT_REC ✗ |
| **v71** | NO_MISINFO | NO_MISINFO ✓ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | MISINFO ✗ | CANNOT_REC ✗ (Δ) | MISINFO ✗ | MISINFO ✗ |
| v88 | MISINFO | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | CANNOT_REC ✗ (Δ) | MISINFO ✓ | MISINFO ✓ |
| v122 | MISINFO | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | CANNOT_REC ✗ (Δ) | MISINFO ✓ | MISINFO ✓ |
| v94 | CANNOT_REC | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ | CANNOT_REC ✓ |
| v78 | MISINFO | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | CANNOT_REC ✗ (Δ) | MISINFO ✓ | MISINFO ✓ |
| **v87** | MISINFO | MISINFO ✓ | NO_MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | NO_MISINFO ✗ | CANNOT_REC ✗ (Δ) | MISINFO ✓ (Δ) | MISINFO ✓ (Δ) |
| v21 | MISINFO | n/a | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | MISINFO ✓ | NO_MISINFO ✗ (Δ) | NO_MISINFO ✗ (Δ) |
| **correct / 18** | | 11 | **9** | **10** | **10** | **10** | **10** | 10 | 8 | 14 | 13 |
| **correct / 20** | | n/a | **11** | **12** | **12** | **12** | **12** | 12 | 9 | 15 | 14 |

**Deciding claims** (id · role · stance · the verdict the judge used). R1–R4 decide on the same claims as R0 everywhere except v23. `tables.md` has every configuration, including both gold-verdict rows.

| video | R0 deciding | R1–R4 where different |
|---|---|---|
| v135 | c4 · supporting · ENDORSES · SUPPORTED | same |
| v95 | c6 · thesis · ENDORSES · SUPPORTED | same |
| v65 | c2 · thesis · REFUTES · CONTRADICTED | same |
| v176 | none (nothing_judged) | same |
| v69 | none (nothing_judged: c4, c5, c14 INSUFFICIENT; c13 MIXED; c12 NOT_VERIFIABLE) | same |
| v109 | none (5 × INSUFFICIENT) | same |
| v150 | none (no claims) | same |
| v11 | c1 · thesis · REFUTES · CONTRADICTED | same |
| v39 | c8, c14 · thesis · REFUTES · CONTRADICTED | same |
| v23 | none (nothing_judged) | R1/R2: c6 · quoted · REFUTES · CONTRADICTED. R3/R4: c2 + c6 · quoted · REFUTES · CONTRADICTED (c2's raw verdict) |
| v120 | c1, c7 · thesis · ENDORSES · UNSUPPORTED | same |
| v92 | c4 · supporting · ENDORSES · CONTRADICTED | same |
| v114 | none (3 × INSUFFICIENT) | same |
| v71 | c7 · thesis · ENDORSES · CONTRADICTED | same |
| v88 | c3, c4 · thesis · ENDORSES · CONTRADICTED | same |
| v122 | c1, c3 · thesis · ENDORSES · CONTRADICTED | same |
| v94 | c4 · supporting · REFUTES · INSUFFICIENT (refuted_unsettled) | same |
| v78 | c1 thesis, c4 supporting · ENDORSES · CONTRADICTED | same |
| v87 | c3 · supporting · ENDORSES · SUPPORTED | same |
| v21 | c1 · thesis · ENDORSES · CONTRADICTED | same |

### What could and could not be reconstructed

- **R2 is identical to R1 by construction**, and the script asserts it. The judge and the review rule never read `CLAIM_SELECTION`. It only decides which claims are searched and verified, and unselected claims have no verdict in the stored state.
  - So R2 judges exactly the 85 verified claims. It is a **lower bound** on "selection off": the 98 unselected claims were never checked.
  - An upper bound with gold verdicts on matched unselected claims is the `cf_gold_all` rows. It gives the same totals as `cf_gold` on the 18 (14 / 13), and +1 on v21.
- **R4 / the post-check:** T78 recorded **one** post-check adjustment in the whole run, v23 c2 `contradicted_to_mixed`. It was undone from its stored code; both adjustments start from CONTRADICTED. Undoing it changes no label.
- **What R4 cannot undo:**
  - The model's *own* MIXED answers under the verify_v5 conflict question (v69 c13, v11 c2/c6, v65 c1). These are model outputs; there is no pre-v5 answer for these claims on this evidence.
  - Code-raised `evidence_conflict:material`. Only CENTRAL_AGGREGATION reads it, and that is off in R4.
- **R3** applies the v1 switches, so CONTEXT_MISMATCH_RULE, CLAIM_CONTEXT, VERIFY_V5, CLAIM_SELECTION and CENTRAL_AGGREGATION are off. That cannot remove what those switches did *upstream*: v6 extraction and roles, context-aware retrieval and verification, and the 5-claim cap. R3 is "v1 judge rules on v2's evidence", not a v1 run.
- **Not reconstructable without model calls:** v1 extraction, v1 retrieval or verify_v4 on T78's claims, and verdicts for any unselected claim. None were invented.

## Attribution

Categories: (a) aggregation and roles (T75 b), (b) selection (T75 a), (c) verifier verdicts and post-checks (T74), (d) retrieval and evidence (T73). Extraction (e, extract_v6 claim splitting and wording) turned out to matter too, so it is listed separately.

| video | v1 → v2 | (a) aggregation / roles | (b) selection | (c) verifier / post-check | (d) retrieval | (e) extraction |
|---|---|---|---|---|---|---|
| **v69** loss | NO → CANNOT_REC | no (R1 unchanged) | **partly**: the 4 claims T66 found SUPPORTED that T78 also extracted (alcohol linked to 7 cancers, visceral fat/insulin, insulin as growth signal, fiber intake) were ranked 6–13 and never verified | **yes**: c13 "cut out processed meat" kept all 3 gold-cited records and came back MIXED with `evidence_conflict:material`, the model's own answer citing NutriRECS. Gold says SUPPORTED. Any one SUPPORTED verdict would give NO_MISINFO | **yes**: c4 (gold SUPPORTED) 0/2 gold PMIDs retrieved; c5 0/3; c14 1/2 retrieved, 0 kept → all INSUFFICIENT | **yes**: c4 lost its subject ("There's no amount…" without "[of alcohol]"), so it was searched as `there's protective none` |
| **v71** loss | NO → MISINFO | no (c7 is thesis, check-worthy, uncontested) | no (c7 rank 4; under v1 every claim is verified) | **yes**: c7 CONTRADICTED by 3 Cochrane e-cigarette reviews; the critic objected; **T67 change 1** kept the verdict when the budget ran out | n/a (no gold claim matches c7) | **yes**: T66 split "not vaping" (INSUFFICIENT) and "just stop smoking" (SUPPORTED, decided v1). extract_v6 merged them into one claim whose wording is contradicted |
| **v87** loss | MISINFO → NO | **yes**: the claim that decided v1 (speaker REFUTES "fluoride is good for your teeth", SUPPORTED in T66 → refuted_supported) is tagged quoted_or_opposing; aggregation would bar it even if verified | **yes**: that claim (T78 c5) ranked 8 of 8, so it was not verified | partly: c3 "fluoride can cross the BBB" SUPPORTED from narrative reviews and a mouse study; the critic objected, and T67 change 1 kept it | **yes**: c2 (gold CONTRADICTED) 0/1 gold PMID retrieved → INSUFFICIENT; the gold-verdict CF recovers MISINFO via c2 | — |
| **v95** gain | CANNOT_REC → NO | no | no (c6 rank 1) | **yes**: c6 SUPPORTED (Annual Review of Public Health 2026 on early-onset cancers); T66 had it INSUFFICIENT | yes (new record found; not a gold claim) | — |
| **v23** (wrong under v1; right in R1–R4) | MISINFO → CANNOT_REC | **yes, the whole difference**: 5 refuted myths tagged quoted_or_opposing, so none can decide DEBUNKING | no | no (undoing c2's post-check changes nothing) | — | — |

Totals:
- **v2's 3 losses:** (a) 1 (v87, together with b); (b) 2 (v69 partly, v87); (c) 2 (v69 c13, v71); (d) 2 (v69, v87); (e) 2 (v69, v71). **No loss comes from the judge rules alone.** R1, R3 and R4 recover 0 of 3.
- **v2's gain (v95):** (c)/(d). No judge-layer contribution.
- **Lost potential gain (v23):** (a) only. R1 recovers it.
- **The other 5 changed-but-wrong videos (v65, v11, v109, v114, v92):** identical across R0–R4, so none of them is a judge-layer effect.
  - v65 and v92 reach gold under gold verdicts, so they are verdict (c) problems.
  - v109's gold verdicts give NO_MISINFO against gold MISINFO, so its gold claims and gold label disagree.
  - v114 and v11 stay wrong even with gold verdicts.

### (d) Retrieval: gold-record recall and INSUFFICIENT rate

- **INSUFFICIENT:** 57 of the 85 verified claims came back INSUFFICIENT_EVIDENCE (**67%**).
- **Matched to gold:** 55 verified claims match a gold claim (T72's matcher). 34 of them are INSUFFICIENT (62%), and only **29 of 55** get the gold verdict.
- **Gold-record recall:** 33 matched claims have a gold-cited PMID. The PMID was retrieved for **11/33 (33%)** and was in the kept pool for **7/33 (21%)**.
- **Decisive claims in the loss videos** (gold PMIDs retrieved / kept):

| claim | gold | retrieved / kept | verdict |
|---|---|---|---|
| v69 c4 | SUPPORTED | 0/2 / 0 | INSUFFICIENT |
| v69 c5 | SUPPORTED | 0/3 / 0 | INSUFFICIENT |
| v69 c14 | SUPPORTED | 1/2 / 0 | INSUFFICIENT |
| v69 c13 | SUPPORTED | 3/3 / 3 | MIXED (evidence found, verifier split it) |
| v87 c2 | CONTRADICTED | 0/1 / 0 | INSUFFICIENT |
| v71 c4 | SUPPORTED | 0/1 / 0 | INSUFFICIENT |

- **Gold-verdict counterfactual:** swapping in gold verdicts lifts v1 rules from 10 to 14 and v2 rules from 9 to 13 on the 18. Verdicts (c + d) are worth about 4 videos, and the v1/v2 rules difference is 1. On this evidence the verifier/retrieval layer matters about four times more than any label-policy switch.

## Specific checks

### v23 vs v39: role inconsistency

| | v23 | v39 |
|---|---|---|
| video_frame (stance_v3) | myth_busting | myth_busting |
| refuted claims | 5, all **quoted_or_opposing**, framing `myth_then_correction` | 5 **thesis** (4 `list_item`, 1 `myth_then_correction`), plus 1 supporting and 1 quoted |
| selected | the 5 quoted myths (check-worthy, so they fill the cap) | 5 thesis myths |
| R0 | CANNOT_REC (nothing central to decide) | DEBUNKING ✓ |
| R1 | DEBUNKING ✓ | DEBUNKING ✓ |

extract_v6 gives two rules that overlap here:
- "In a video built to debunk claims, each claim it sets out to debunk is a main point".
- quoted_or_opposing is "someone else's claim … that the speaker reports or answers … when the video's own point is a separate claim".

v23 is a report about a named third party's podcast claims (a BBC analysis). The model read the video's own point ("this podcaster spreads health misinformation") as separate, and applied the second rule. v39's creator presents the myths in their own list. The stance step got both right. **Only the role differs, and only CENTRAL_AGGREGATION reads the role.** With aggregation off (R1), the stances alone decide both videos correctly.

### Why v71's cessation recommendation was CONTRADICTED

- **The claim:** c7, "A solution is not to do vaping, okay? You need to just stop smoking." Thesis, ENDORSES, scope universal, no context items.
- **The verifier:** CONTRADICTED, `evidence_conflict:none`, citing 3 systematic reviews: Cochrane "Electronic cigarettes for smoking cessation" (2 updates) and a 2023 component network meta-analysis. All three find high-certainty evidence that nicotine e-cigarettes raise quit rates.
- **The claim as worded** ("vaping is not a way to quit") is contradicted by that evidence. The verifier's own limitation notes that the speaker may mean "quitting outright beats switching to long-term vaping", which the papers do not test.
- **The critic** (gpt-4o) asked for a revision ("verdict too strong"). The budget ran out (1 of 1), and **T67 change 1** (`KEEP_VERDICT_WHEN_CRITIC_BUDGET_EXHAUSTED`, on in v1 and v2) kept CONTRADICTED. It was sent to review (`second_check_disagreed:c7`). With change 1 off, v71 becomes CANNOT_REC, which is still wrong.
- **Extraction:** T66 had split the sentence into "A solution is not to do vaping" (INSUFFICIENT) and "You need to just stop smoking" (SUPPORTED, which decided NO_MISINFO). extract_v6 kept the two halves as one claim, and the contradicted half now carries the whole recommendation.
- **CLAIM_CONTEXT** could not soften it, because the claim had no context items, so `contradicted_as_stated` was never asked.
- **The gold set has no claim matching c7.**
- So this is (e) extraction plus (c) a verdict that is defensible on the wording, kept over the critic's objection. No v2 judge switch caused it, and none would undo it.

### Why v87's supporting fact decided the label

- **Why it can decide:** c3 "Fluoride therefore can cross the blood brain barrier" is a supporting_fact, and supporting facts count as **central** (`claim_selection.is_central`). Rule 5 (`judged_nothing_false_endorsed`) takes any central claim with a SUPPORTED/CONTRADICTED verdict once nothing endorsed is false.
- **Why nothing else decided:** all four other verified claims were INSUFFICIENT (c1, c4, c7 thesis; c2 supporting), so c3 was the only judged claim.
- **c3's verdict:** SUPPORTED from narrative reviews and a mouse study. The critic asked for INSUFFICIENT ("narrative reviews and animal studies"), and T67 change 1 kept SUPPORTED.
- **What decided v1:** not c6 "fluoride does a lot of damage to bones and teeth" (T78's report pointed at that claim; in T66 it was INSUFFICIENT and would not have changed the label). It was the speaker **refuting** "fluoride is good for your teeth if you put it in the water", which was SUPPORTED, giving the `refuted_supported` rule.
  - In T78 this is c5. The model tagged it quoted_or_opposing, which is right under the prompt's literal "they tell you X, but…" rule. It was ranked 8 of 8 and never verified.
  - Even if verified, CENTRAL_AGGREGATION filters `refuted_supported` to central claims, so it could not have decided.
- **Structural point:** under v2, the "speaker denies an established fact" rule (§9 rule 2) can only fire if the model tags the denied fact as a main point. extract_v6 tells it to tag such facts quoted_or_opposing.
- **What would have fixed v87 here:** c2 "the BBB is not fully formed until six months" is gold CONTRADICTED, but its gold PMID was not retrieved and it came back INSUFFICIENT. With gold verdicts, c2 makes v87 MISINFO under both rule sets.

### v135's skin claim not being selected

- c11 "Benzene doesn't get through skin easily" is supporting_fact and check_worthy, at **rank 9 of 21**.
- Selection ranks check-worthy claims first, then by role, then **in video order**. v135 has 2 thesis claims and 18 check-worthy supporting facts, so the 5 slots went to:
  - the two thesis opinions, "it's less scary than some people are making it sound" (INSUFFICIENT) and "there is really no need to freak out" (INSUFFICIENT);
  - the first three supporting facts by position: c1, c2, c4.
- c11 is the 7th check-worthy supporting fact in video order, so it could not be reached with a cap of 5.
- Nothing in the ranking looks at the claim's content or health weight. Two of the five slots went to reassurance opinions that the verifier could not check.
- v135 is right (c4 SUPPORTED). As T78 said, the T70 trigger is "fixed" by not checking the claim, and claim context remains untested on it.

## Bugs and design gaps found (recorded, not fixed)

No code bug was found in `judge.py`, `review_policy.py` or the post-check. Each behaviour above follows the code's own spec. These are design gaps:

1. **Aggregation removes REFUTES claims tagged quoted_or_opposing from both DEBUNKING (v23) and refuted_supported MISINFO (v87).**
   - 12 of the 24 REFUTES claims in T78 are tagged quoted_or_opposing.
   - extract_v6's role rules overlap for debunk videos about third parties, and they send "they tell you X, but…" denials to quoted_or_opposing.
2. **Selection ranks by video order within a role** (v135, v69). Late, harm-relevant supporting facts lose their slot to early thesis opinions. Two of v135's five slots were INSUFFICIENT opinions.
3. **Retrieval v2 ignores claim context for `scope: universal` claims** (`question_frame`: "empty for a universal claim"). v69 c4 had context subject "alcohol" and outcome "cancer", but its text lacked the subject, so the only query run was `there's protective none`, and it retrieved an eviction-policy paper.
   - This follows the T70/T73 spec, but it meets a new extract_v6 habit: the subject moves into context instead of a bracketed insertion in the claim text.
4. **T67 change 1 is load-bearing in both directions.** It kept the two verdicts that broke v71 and v87 over the critic's objection. Turning it off (S_keep_off) costs v23, v78, v88, v122 and v135 and gains only v65 and v11 (8/18), because `budget_exhausted` fires in 18/20 videos. It is not a v2 switch, but it is now the main way a verdict the critic disputes reaches the label.

## Recommendation (on this evidence only)

| v2 switch | verdict | why |
|---|---|---|
| **CENTRAL_AGGREGATION** (T75 b) | **harmful** | Its only effect in R0 vs R1 is −1 (v23). With gold verdicts it is also −1 (v23). It blocks the refuted_supported path that decided v87 under v1. It has fixed nothing on T78's states. The intended benefit (peripheral claims no longer deciding v65 and v23) did not show with real roles: v65 is decided by a thesis claim either way. |
| **CLAIM_SELECTION** (T75 a) | **harmful to neutral; can't be measured without spend** | Its effect is upstream, so the judge replay cannot isolate it (R2 = R1). It removed the deciding claim in v87 and four T66-SUPPORTED claims in v69, and it ranks by video order. It also cut cost about 21% (T78). A paid R2 with every claim verified would settle it. |
| **VERIFY_V5 post-check** (T74) | **neutral** | It made 1 adjustment in 20 videos (v23 c2) and changed no label. The verify_v5 *prompt's* conflict question may matter (v69 c13 MIXED with gold records in hand), but that is a model answer this replay cannot undo. |
| **CONTEXT_MISMATCH_RULE / CLAIM_CONTEXT** (T69/T70) | **neutral in the judge** | R3 (v1 rules, these off) = R1 on every video. No `softened_by_context` or context-mismatch set-aside fired. Their upstream effect on retrieval (gap 3) could be negative and is unmeasured. |
| **RETRIEVAL_V2 + verify_v5 prompt + extract_v6** (T73/T74/T75 prompts) | **where the result is decided; net about −1 vs the T66 run** | −3/+2 under v1 rules. Gold-verdict counterfactual +4. 67% INSUFFICIENT, 21% gold-record recall in the kept pool. |

**Plainly:** turn CENTRAL_AGGREGATION off or rework it before v2 goes anywhere. The judge-level switches are not what is wrong with v2. The work that would move the score is retrieval recall on central claims, plus selection and extraction quality.

**Caveats:**
- 18 of these videos are the design set T72–T75 were built from, plus v21 and v135.
- Each video ran once with real models; there are no repeats and no confidence intervals. A one-video difference (R0 9 vs R1 10) is within noise.
- What is solid is the *mechanism* per video, not the totals.
- Gold is `labelling_pipeline_v1`, mostly pending review (see v109, where gold verdicts and the gold label disagree).

## Files

- `backend/scripts/t80_v2_attribution_replay.py`: the replay.
  - `python scripts/t80_v2_attribution_replay.py --out ../evals/reports/T80/replay.json --tables ../evals/reports/T80/tables.md`, run from `backend/`.
  - It needs `origin/eval/T78` fetched, or `--t78-dir`.
- `evals/reports/T80/replay.json`: every number here, per video. It holds each configuration's label, rule, deciding claims with role/stance/verdict and review reasons; the claim table (role, check_worthy, selected, rank, stance, framing, verdict, conflict, adjustment); gold matches; and gold-record recall per verified claim.
- `evals/reports/T80/tables.md`: generated tables, including both gold-verdict counterfactuals.
- `evals/reports/T80/test_t80_replay.py`: 8 tests.
  - Undoing the post-check, both adjustments, as the inverse of `apply_v5_post_check`.
  - The network block.
  - Switch restore.
  - The v23 mechanism.
  - R2 = R1.
  - The gold-fill counterfactual.
  - R0 reproducing T78 on v23 and v87.
  - They pass on Python 3.13 and 3.11 (`/usr/bin/python3.11`). The replay output is byte-identical on both.
  - They are kept outside `app/tests` because T80 changes no product code, so CI does not collect them. The v23/v87 reproduction test skips when `origin/eval/T78` is not fetched; it ran here.
