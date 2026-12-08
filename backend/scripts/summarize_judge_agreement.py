"""Measure response-level agreement from frozen judge and optional human reviews."""
import argparse
import json
from collections import Counter
from pathlib import Path


def read_judgments(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    rows = report["per_record"]
    judgments = {row["id"]: row["claims"] for row in rows if row["ok"]}
    if not len(judgments) == len(rows) == report["count"]:
        raise ValueError(f"Incomplete or duplicate judgments in {path.name}")
    return judgments


def supported(claims):
    return bool(claims) and all(claim["label"] == "supported" for claim in claims)


def binary_agreement(left, right):
    if not left or left.keys() != right.keys():
        raise ValueError("Reviews must contain matching, nonempty QA identifiers")
    counts = Counter((left[key], right[key]) for key in left)
    both, left_only, right_only, neither = (
        counts[True, True], counts[True, False], counts[False, True], counts[False, False]
    )
    count = len(left)
    observed = (both + neither) / count
    expected = ((both + left_only) * (both + right_only)
                + (neither + left_only) * (neither + right_only)) / count**2
    return {
        "both_supported": both,
        "left_only": left_only,
        "right_only": right_only,
        "neither_supported": neither,
        "agreement": round(observed, 4),
        "expected_agreement": round(expected, 4),
        "cohen_kappa": round((observed - expected) / (1 - expected), 4) if expected < 1 else None,
    }


def agreement(left, right, variant):
    result = binary_agreement(
        {key: supported(claims[variant]) for key, claims in left.items()},
        {key: supported(claims[variant]) for key, claims in right.items()},
    )
    result["opus_only"] = result.pop("left_only")
    result["sonnet_only"] = result.pop("right_only")
    return result


def binary_labels(rows, key):
    labels = {row["id"]: key(row) for row in rows}
    if len(labels) != len(rows) or any(type(value) is not bool for value in labels.values()):
        raise ValueError("Review labels must be boolean and IDs must be unique")
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--human", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    reports = Path(__file__).resolve().parents[1] / "evaluation" / "reports"
    left, right = [
        read_judgments(reports / f"faithfulness_qa40_judge_{name}.json")
        for name in ("opus55", "sonnet5")
    ]
    if not left or left.keys() != right.keys():
        raise ValueError("Judge reports must contain matching, nonempty QA identifiers")
    result = {
        "schema_version": "evaluation.paired_judge_agreement.v1",
        "paired_qa": len(left),
        "criterion": "Nonempty claims, all labeled supported by the respective judge",
        "variants": {name: agreement(left, right, name) for name in ("baseline", "current", "probe")},
    }
    if args.human:
        human = binary_labels(
            [json.loads(line) for line in args.human.read_text(encoding="utf-8-sig").splitlines() if line],
            lambda row: row["human_review"]["all_claims_supported"],
        )
        newer = json.loads((reports / "gpt61sol-judge-alignment.json").read_text(encoding="utf-8"))
        result["human_alignment"] = {
            "left": "single human reviewer",
            "right": {
                "gpt61sol": binary_agreement(human, binary_labels(
                    newer["per_id"], lambda row: row["all_claims_supported"],
                )),
                "opus55": binary_agreement(human, {key: supported(row["current"]) for key, row in left.items()}),
                "sonnet5": binary_agreement(human, {key: supported(row["current"]) for key, row in right.items()}),
            },
            "limitations": "40 QA from 20 meetings. GPT-6.1 Sol and human share the refined rubric; historical graders used a different rubric.",
        }
    report = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    print(report, end="")


if __name__ == "__main__":
    main()
