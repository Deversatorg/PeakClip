"""Train and evaluate the local experimental LightGBM candidate ranker."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from ml_training import run_experiment


def main():
    parser = argparse.ArgumentParser(
        description="Grouped leave-one-VOD-out experiment for Peakclip labels",
    )
    parser.add_argument(
        "--experimental",
        action="store_true",
        help="Allow the research gate (50 labels / 5 VODs) instead of 500 / 20",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--include-comparison",
        action="store_true",
        help="Also train on legacy blind A/B candidate labels",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help="Experiment parent folder; defaults to cache/ml/experiments",
    )
    args = parser.parse_args()
    result = run_experiment(
        output_root=args.output_root,
        seed=args.seed,
        experimental=args.experimental,
        include_comparison=args.include_comparison,
    )
    report = result["report"]
    print(f"Experiment: {result['experiment_dir']}")
    print(json.dumps(report["metrics"]["macro"], indent=2))
    print(report["decision"])


if __name__ == "__main__":
    main()
