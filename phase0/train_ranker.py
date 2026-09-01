"""Train and evaluate the local experimental LightGBM candidate ranker."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from ml_training import run_ablation_suite, run_experiment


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
        "--include-weak", action="store_true",
        help="Use stored Twitch weak labels at weight 0.2",
    )
    parser.add_argument(
        "--feature-set", choices=["chat", "clips", "media", "combined", "all"],
        default="all", help="Feature ablation to train (default: full suite)",
    )
    parser.add_argument(
        "--signal-mode", choices=["early", "mature", "both"], default="both",
        help="Runtime signal horizon represented by the model",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help="Experiment parent folder; defaults to cache/ml/experiments",
    )
    args = parser.parse_args()
    modes = ("early", "mature") if args.signal_mode == "both" else (args.signal_mode,)
    if args.feature_set == "all":
        result = run_ablation_suite(
            output_root=args.output_root, seed=args.seed,
            experimental=args.experimental,
            include_comparison=args.include_comparison,
            include_weak=args.include_weak, modes=modes,
        )
        print(f"Suite: {result['suite_path']}")
        print(json.dumps(result["suite"]["gates"], ensure_ascii=False, indent=2))
    else:
        if len(modes) != 1:
            parser.error("a single --feature-set requires early or mature --signal-mode")
        result = run_experiment(
            output_root=args.output_root, seed=args.seed,
            experimental=args.experimental,
            include_comparison=args.include_comparison,
            include_weak=args.include_weak,
            feature_set=args.feature_set, signal_mode=modes[0],
        )
        report = result["report"]
        print(f"Experiment: {result['experiment_dir']}")
        print(json.dumps(report["metrics"]["macro"], indent=2))
        print(report["decision"])


if __name__ == "__main__":
    main()
