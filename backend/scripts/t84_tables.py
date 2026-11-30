"""T84: the report's tables from ``evals/reports/T84/recall.json`` (no network, no model call).

    python scripts/t84_tables.py [../evals/reports/T84/recall.json]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
T81_STORED = {"never": 47, "dropped": 3, "kept_not_cited": 0, "cited": 10}  # T81 report, T78 stored states


def cell(s: dict) -> str:
    return f"{s['any_gold_retrieved']} / **{s['any_gold_kept']}** ({s['gold_records_kept']})"


def main(argv=None) -> int:
    path = Path((argv or sys.argv[1:] or [str(REPO / "evals" / "reports" / "T84" / "recall.json")])[0])
    d = json.loads(path.read_text())
    cfgs = d["configs"]
    print("## recall: claims retrieved / kept (gold records kept)\n")
    print("| config | real T66 | real other | real all | gold T66 | gold other | gold all |")
    print("|---|---|---|---|---|---|---|")
    for name, c in cfgs.items():
        rs, gs = c["real"]["summary"], c["gold"]["summary"]
        print(f"| {name} | {cell(rs['t72'])} of {rs['t72']['claims']} | {cell(rs['other_tune'])} of "
              f"{rs['other_tune']['claims']} | {cell(rs['all'])} of {rs['all']['claims']} | {cell(gs['t72'])} | "
              f"{cell(gs['other_tune'])} | {cell(gs['all'])} |")
    print("\n## funnel, real claims, screen-only excluded (gold records)\n")
    print("| config | never | dropped | kept | total |\n|---|---|---|---|---|")
    print(f"| T78 stored (T81 funnel) | {T81_STORED['never']} | {T81_STORED['dropped']} | "
          f"{T81_STORED['kept_not_cited'] + T81_STORED['cited']} (cited {T81_STORED['cited']}) | 60 |")
    for name, c in cfgs.items():
        f = c["real"]["summary"]["funnel"]["all"]
        print(f"| {name} | {f['never']} | {f['dropped']} | {f['kept']} | {sum(f.values())} |")
    print("\n## screen-only (real), reported apart\n")
    for name, c in cfgs.items():
        s = c["real"]["summary"]
        so = s.get("screen_only_summary") or {}
        print(f"- {name}: {', '.join(s['screen_only'])}: kept {so.get('any_gold_kept')} claims "
              f"({so.get('gold_records_kept')} records of {so.get('gold_records')})")
    print("\n## requests and latency\n")
    print("| config | NCBI esearch sent | NCBI efetch sent | Europe PMC sent | esearch/claim | EPMC/claim | "
          "s/claim real | s/claim gold |\n|---|---|---|---|---|---|---|---|")
    for name, c in cfgs.items():
        rs, gs = c["real"]["summary"], c["gold"]["summary"]
        print(f"| {name} | {c['live_esearch_sent']} | {c['live_efetch_sent']} | {c['live_epmc_sent']} | "
              f"{rs['esearch_per_claim']} / {gs['esearch_per_claim']} | {rs['epmc_search_per_claim']} / "
              f"{gs['epmc_search_per_claim']} | {rs['seconds_per_claim']} | {gs['seconds_per_claim']} |")
    print("\n## per claim, real input\n")
    names = list(cfgs)
    print("| claim | group | gold | " + " | ".join(names) + " | v4 kept from | text |")
    print("|---|---|---|" + "---|" * len(names) + "---|---|")
    rows = {n: {(r["video"], r["claim"]): r for r in cfgs[n]["real"]["claims"]} for n in names}
    for key, r0 in rows[names[0]].items():
        cells = []
        for n in names:
            r = rows[n][key]
            cells.append(f"{len(r['retrieved'])}/{len(r['kept'])}")
        r4 = rows.get("v4_ctx", {}).get(key) or {}
        src = ", ".join(f"{p}:{v['source']}/{v['kind']}{'' if v['kept'] else '(dropped)'}"
                        for p, v in (r4.get("kept_from") or {}).items()) or "-"
        so = " (screen-only)" if r0["screen_only"] else ""
        print(f"| {key[0]} {key[1]}{so} | {r0['group']} | {len(r0['gold'])} | " + " | ".join(cells)
              + f" | {src} | {r0['text'][:60]} |")
    print("\n## v4 status counts\n")
    for name, c in cfgs.items():
        print(f"- {name}: real {c['real']['summary'].get('v4_status')}, gold {c['gold']['summary'].get('v4_status')}")
    print("\n## T78 kept a gold record: verdicts\n")
    for x in d.get("kept_but_insufficient_t78", []):
        print(f"- {x['video']} {x['claim']}: gold kept {x['gold_kept']}, T78 verdict {x['verdict']}, gold "
              f"{x['gold_verdict']}, insufficient={x['insufficient']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
