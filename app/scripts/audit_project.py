"""Write JSON and Markdown project audits from canonical local data."""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PHASE0 = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(PHASE0, "src"))

from project_audit import audit_markdown, build_audit


def main():
    parser = argparse.ArgumentParser(description="Audit Peakclip's real SQLite/model state")
    parser.add_argument("--json", dest="json_path", default=os.path.join(PHASE0, "docs", "project-audit.json"))
    parser.add_argument("--markdown", default=os.path.join(PHASE0, "docs", "PROJECT_STATUS.md"))
    args = parser.parse_args()
    audit = build_audit()
    os.makedirs(os.path.dirname(os.path.abspath(args.json_path)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(args.markdown)), exist_ok=True)
    with open(args.json_path, "w", encoding="utf-8") as handle:
        json.dump(audit, handle, ensure_ascii=False, indent=2)
    with open(args.markdown, "w", encoding="utf-8") as handle:
        handle.write(audit_markdown(audit))
    print(args.json_path)
    print(args.markdown)


if __name__ == "__main__":
    main()
