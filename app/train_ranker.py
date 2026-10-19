"""Train and evaluate the local experimental LightGBM candidate ranker."""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from ml_training import (
    finalize_graded_v3_validation,
    finalize_graded_v3_test,
    run_ablation_suite,
    run_experiment,
    run_graded_v3,
)
from storage import PeakclipStore


def print_beta(beta):
    """Что стало со строками беты в эксперименте."""
    print(f"Бета: строк {beta['rows']}, в обучении {beta['used']}; отрезано по "
          f"отложенным записям {beta['evaluation_excluded']}, уступило лабораторной "
          f"оценке {beta['lab_preferred']}, invalid {beta['invalid_excluded']}, "
          f"другая площадка {beta['other_platform_excluded']}")
    if beta["other_sources_skipped"]:
        others = ", ".join(f"{source or '—'} {count}"
                           for source, count in beta["other_sources_skipped"].items())
        print(f"  строки не беты из файла не дописаны ({others}): ручная разметка "
              "берётся из базы обучения")
    print("Модель не зарегистрирована: реестр и активная модель не менялись.")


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
        "--beta-labels", metavar="PATH",
        help="Дописать в снимок оценки беты (выгрузка python -m jobs.beta_export): "
             "слабый источник — в обучающие фолды, но не в оценку. Модель не "
             "регистрируется, активная остаётся прежней",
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
    parser.add_argument(
        "--graded-v3", action="store_true",
        help="Train graded media/early v3 and apply the protected validation gate",
    )
    parser.add_argument(
        "--finalize-validation", action="store_true",
        help="Recompute the staged v3 gate from its three blind validation votes",
    )
    parser.add_argument(
        "--finalize-test", metavar="RUN_ID",
        help="Evaluate one submitted test run with the frozen staged_v3 bundle",
    )
    args = parser.parse_args()
    if args.beta_labels:
        if args.graded_v3 or args.finalize_validation or args.finalize_test:
            parser.error("--beta-labels — для эксперимента и набора ablation; "
                         "graded-v3 бету не берёт")
        if not os.path.isfile(args.beta_labels):
            parser.error(f"--beta-labels: нет файла {args.beta_labels}")
    if args.finalize_validation:
        result = finalize_graded_v3_validation(PeakclipStore())
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.finalize_test:
        result = finalize_graded_v3_test(PeakclipStore(), args.finalize_test)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return
    if args.graded_v3:
        result = run_graded_v3(
            output_root=args.output_root, seed=args.seed,
            experimental=args.experimental,
        )
        print(f"Experiment: {result['experiment_dir']}")
        print(json.dumps(result["report"]["gate"], ensure_ascii=False, indent=2))
        print(result["report"]["status"])
        return
    modes = ("early", "mature") if args.signal_mode == "both" else (args.signal_mode,)
    if args.feature_set == "all":
        result = run_ablation_suite(
            output_root=args.output_root, seed=args.seed,
            experimental=args.experimental,
            include_comparison=args.include_comparison,
            include_weak=args.include_weak, modes=modes,
            beta_labels=args.beta_labels,
        )
        print(f"Suite: {result['suite_path']}")
        print(json.dumps(result["suite"]["gates"], ensure_ascii=False, indent=2))
        # Все эксперименты набора — по Twitch: бета в них режется одинаково.
        report = result["results"]["chat:early"]["report"]
    else:
        if len(modes) != 1:
            parser.error("a single --feature-set requires early or mature --signal-mode")
        result = run_experiment(
            output_root=args.output_root, seed=args.seed,
            experimental=args.experimental,
            include_comparison=args.include_comparison,
            include_weak=args.include_weak,
            feature_set=args.feature_set, signal_mode=modes[0],
            beta_labels=args.beta_labels,
        )
        report = result["report"]
        print(f"Experiment: {result['experiment_dir']}")
        print(json.dumps(report["metrics"]["macro"], indent=2))
        print(report["decision"])
    if args.beta_labels:
        print_beta(report["dataset"]["beta"])


if __name__ == "__main__":
    main()
