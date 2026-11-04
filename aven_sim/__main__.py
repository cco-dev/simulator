"""Command line:

    python -m aven_sim run suites/demo.yaml        run a suite unattended, then write the report
    python -m aven_sim run suites/mock.yaml        same, fully offline (mock Aven + mock caller)
    python -m aven_sim report runs/<run_id>        rebuild report.md for a finished run
    python -m aven_sim prompt P01 [turn]           print the caller prompt a persona gets
    python -m aven_sim flow agent_xxx [version]    export Aven's node graph (needs RETELL_API_KEY)
"""
import sys
from pathlib import Path

import yaml

from . import personas as P
from .harness import run_suite
from .report import build_report

ROOT = Path(__file__).resolve().parent.parent


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return
    cmd = argv[0]
    if cmd == "run":
        suite_path = Path(argv[1]) if len(argv) > 1 else ROOT / "suites" / "demo.yaml"
        cfg = yaml.safe_load(suite_path.read_text(encoding="utf-8"))
        if "--mock" in argv:
            cfg["aven"]["mock"] = True
            cfg["caller"]["provider"] = "mock"
        out_dir = run_suite(cfg, ROOT / "runs")
        rep = build_report(out_dir)
        print(f"\nDone. Results in {out_dir}\n  conversations.jsonl  (D4 records)\n  transcripts/  raw/\n  report.md -> {rep}")
    elif cmd == "report":
        print(build_report(Path(argv[1])))
    elif cmd == "prompt":
        std, _ = P.load_standard()
        p = P.load_persona(argv[1])
        turn = int(argv[2]) if len(argv) > 2 else 1
        print(P.build_system_prompt(p, std, turn, "persona" if turn > 0 else "intake"))
    elif cmd == "flow":
        from .flow import export
        stem = export(argv[1], ROOT / "flow", argv[2] if len(argv) > 2 else None)
        print(f"Saved {stem}.json (full flow), {stem}.md (readable), {stem}.mmd (diagram)")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
