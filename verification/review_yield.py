"""Calculate recall, precision and missed exceptions for the amount-only baseline from a recorded reconciliation benchmark. Compare the resulting workload with the recorded case worklist."""
import argparse
import json
from pathlib import Path


def summarize(data):
    matrix = data["amount_only_baseline"]
    tp, fp, tn, fn = (matrix[key] for key in ("true_positive", "false_positive", "true_negative", "false_negative"))
    groups = data["classification"]["groups_checked"]
    opened = data["review_worklist"]["opened_cases"]
    if any(type(n) is not int or n < 0 for n in (tp, fp, tn, fn, groups, opened)):
        raise ValueError("counts must be non-negative integers")
    total = tp + fp + tn + fn
    if total != groups:
        raise ValueError("confusion counts do not cover the evaluated groups")
    return {"groups": total, "amount_only_flagged": tp + fp, "amount_only_missed": fn,
            "amount_only_precision": tp / (tp + fp) if tp + fp else None,
            "amount_only_recall": tp / (tp + fn) if tp + fn else None,
            "recorded_case_worklist": opened}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="path to the saved input file")
    args = parser.parse_args()
    try:
        with args.input.open(encoding="utf-8-sig") as source:
            data = json.load(source)
        result = summarize(data)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, f"Invalid input: {exc}\n")
    print(json.dumps(result, ensure_ascii=True, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
