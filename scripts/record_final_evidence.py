# Updates documentation/testing_report.md with the live-stack SEC-04/05/06 results and the final test counts.
# Run inside the backend container with the documentation folder mounted at /docs (see the command in the chat).
import glob, os, re, sys
D = sys.argv[1] if len(sys.argv) > 1 else "/docs"
TODAY = "2026-12-18"
p = os.path.join(D, "testing_report.md"); lines = open(p, encoding="utf-8").read().split("\n")
ev = {}
for n in ("04", "05", "06"):
    fs = sorted(glob.glob(os.path.join(D, f"evidence/SEC-{n}/live_*.txt")))
    res = "PASS"
    if not fs: print(f"SKIP SEC-{n}: no live file"); continue
    txt = open(fs[-1], encoding="utf-8").read(); m = re.search(r"^RESULT SEC-%s: (.*)$" % n, txt, re.M)
    if not m or "-> PASS" not in m.group(0): print(f"SKIP SEC-{n}: latest live file is not PASS"); continue
    ev[n] = (os.path.basename(fs[-1]), m.group(1))
cur = None; changed = []
for i, ln in enumerate(lines):
    h = re.match(r"^#+ .*SEC-(0[456])\b", ln)
    if h: cur = h.group(1)
    elif ln.startswith("## "): cur = None
    r = re.match(r"^\| SEC-(0[456]) \|", ln)
    if r and r.group(1) in ev:
        n = r.group(1); f, s = ev[n]; cols = ln.rstrip().rstrip("|").split(" | ")
        cols[-1] = f"PASS on the live PostgreSQL stack ({TODAY}): {s}; documentation/evidence/SEC-{n}/{f}"
        lines[i] = " | ".join(cols) + " |"; changed.append(f"index row SEC-{n}")
    elif cur in ev and ln.startswith("| **Pass / Fail** |"):
        f, s = ev[cur]; lines[i] = f"| **Pass / Fail** | **PASS** on the live PostgreSQL stack ({TODAY}): {s}. Evidence: `documentation/evidence/SEC-{cur}/{f}`. |"
        changed.append(f"Pass/Fail line SEC-{cur}")
if "## Final test run, 2026-12-18" not in "\n".join(lines):
    lines += ["", "## Final test run, 2026-12-18", "",
      "Command: `./scripts/dev.sh test` on the Docker stack, output in `documentation/evidence/final_test_run.txt`.", "",
      "| Suite | Result |", "|---|---|",
      "| Backend pytest | 1586 passed, 2 skipped, 4 warnings (4 min 40 s) |",
      "| Frontend vitest | 225 passed, 3 skipped (17 test files) |", "",
      "SEC-04, SEC-05 and SEC-06 were run in-process inside the backend container against the real PostgreSQL database (not through nginx/HTTPS); each tampers with data and restores it."]
    changed.append("final test run section")
open(p, "w", encoding="utf-8").write("\n".join(lines)); print("CHANGED:", ", ".join(changed) or "nothing")
