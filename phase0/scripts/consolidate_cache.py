"""Dry-run by default; pass --apply to merge the old worktree cache."""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PHASE0 = os.path.dirname(HERE)
CHECKOUT = os.path.dirname(PHASE0)
sys.path.insert(0, os.path.join(PHASE0, "src"))

from cache_consolidation import apply_consolidation, consolidation_plan


def primary_root():
    dotgit = os.path.join(CHECKOUT, ".git")
    if os.path.isdir(dotgit):
        return CHECKOUT
    if os.path.isfile(dotgit):
        with open(dotgit, encoding="utf-8") as handle:
            gitdir = handle.read().split(":", 1)[-1].strip()
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(gitdir))))
    return CHECKOUT


def main():
    root = primary_root()
    default_secondary = (
        os.path.join(CHECKOUT, "phase0", "cache")
        if os.path.normcase(CHECKOUT) != os.path.normcase(root)
        else os.path.join(root, ".worktrees", "ml", "phase0", "cache")
    )
    parser = argparse.ArgumentParser(description="Consolidate Peakclip caches safely")
    parser.add_argument("--canonical", default=os.path.join(root, "phase0", "cache"))
    parser.add_argument("--secondary", default=default_secondary)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.apply:
        result = apply_consolidation(
            args.canonical, args.secondary,
            canonical_output=os.path.join(root, "phase0", "output"),
            secondary_output=os.path.join(os.path.dirname(args.secondary), "output"),
        )
    else:
        result = consolidation_plan(args.canonical, args.secondary)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
