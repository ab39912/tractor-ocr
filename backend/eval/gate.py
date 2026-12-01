"""CI quality gate: run the retrieval eval on each question set and fail if a score
drops below the minimum in eval/thresholds.json.

    python eval/gate.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    limits = json.loads((HERE / "thresholds.json").read_text())
    failed, lines = [], ["| Question set | n | hit@1 | hit@3 | hit@6 | MRR | Result |", "|---|---|---|---|---|---|---|"]
    for name, mins in limits.items():
        if name.startswith("_"):
            continue
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            out = tmp.name
        subprocess.run([sys.executable, str(HERE / "run_eval.py"), "--file", str(HERE / name), "--json", out],
                       check=True, cwd=HERE.parent)
        s = json.loads(Path(out).read_text())["overall"]
        Path(out).unlink(missing_ok=True)
        bad = [f"{k} {s[k]:.0%} < {v:.0%}" for k, v in mins.items() if s[k] + 1e-9 < v]
        failed += [f"{name}: {b}" for b in bad]
        lines.append(f"| {name} | {s['n']} | {s['hit@1']:.0%} | {s['hit@3']:.0%} | {s['hit@6']:.0%} | "
                     f"{s['mrr']:.2f} | {'FAIL: ' + '; '.join(bad) if bad else 'pass'} |")
    report = "\n".join(lines)
    print("\n" + report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("## Retrieval quality\n\n" + report + "\n")
    if failed:
        print("\nQuality gate FAILED:\n  " + "\n  ".join(failed))
        return 1
    print("\nQuality gate passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
