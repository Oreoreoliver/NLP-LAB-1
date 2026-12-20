"""Recalculate archived group counts from the per-paper reviews. No LLM or network."""

import argparse
import json
from collections import Counter
from pathlib import Path


def summarize(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if set(data["papers"]) != set("ABCD") or set(data["summary"]) != set("ABCD"):
        raise ValueError(f"{path}: missing group")
    print(f"\n{path.name}\ngroup  papers  positive  filtered  unknown  matched  tokens")
    for name in "ABCD":
        rows = list(data["papers"][name].values())
        totals = Counter(row["outcome"] for row in rows)
        outcomes = ("positive", "filtered", "unknown")
        if set(totals).difference(outcomes):
            raise ValueError(f"{path.name} {name}: unexpected outcome")
        actual = {"pairs": len(rows), **{k: totals[k] for k in outcomes}}
        actual["matched"] = sum(check.get("matched") is True for row in rows for check in row["checks"])
        summary = data["summary"][name]
        for key, value in actual.items():
            if key in summary and summary[key] != value:
                raise ValueError(f"{path.name} {name}: inconsistent {key}")
        print(name, *actual.values(), summary["tokens"], sep="\t")
    return sum(group["tokens"] for group in data["summary"].values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path, nargs="+", help="One or both *_results.json files")
    args = parser.parse_args()
    print("Total tokens from archived summaries:", sum(summarize(p) for p in args.files))
