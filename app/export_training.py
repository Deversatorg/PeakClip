"""Export manually labeled candidates for future grouped LightGBM training."""
import argparse
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from storage import PeakclipStore


def main():
    parser = argparse.ArgumentParser(description="Export Peakclip feedback as CSV")
    parser.add_argument("--output", default=os.path.join("cache", "training_feedback.csv"))
    args = parser.parse_args()
    store = PeakclipStore()
    count = store.export_training_csv(args.output)
    stats = store.training_stats()
    print(f"Exported {count} labeled candidates to {args.output}")
    if stats["labels"] < 500 or stats["vods"] < 20:
        print("Training gate is still closed: "
              f"{stats['labels']}/500 approve-or-reject labels, {stats['vods']}/20 VODs, "
              f"{stats['negatives']} reject examples.")
    else:
        print("Volume gate is open. Keep the split grouped by VOD and validate NDCG@5 plus blind A/B.")


if __name__ == "__main__":
    main()
