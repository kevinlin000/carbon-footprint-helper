"""Offline evaluation harness for the unit-normalization feature.

Measures how well the rule + cache layers convert (ingredient, unit) into
grams, against a hand-labeled golden set — WITHOUT calling the live LLM, so it
is reproducible and CI-friendly. This turns a vague "it's fairly accurate"
claim into measurable coverage / accuracy / MAE numbers.

Usage:
    python3 eval_normalizer.py                 # use bundled golden set + cache
    python3 eval_normalizer.py --golden x.csv --cache y.csv
"""

import argparse
import csv
from collections import Counter
from pathlib import Path
from typing import Dict, Optional, Tuple

from normalizer_rules import resolve, METHOD_CACHE, METHOD_MISS

CURRENT_DIR = Path(__file__).parent
DEFAULT_GOLDEN = CURRENT_DIR / "eval" / "golden_units.csv"
DEFAULT_CACHE = CURRENT_DIR / "unit_mapping_db.csv"

# A covered estimate counts as "accurate" if within this relative tolerance.
# These are physical estimates, not exact figures, so an exact-match metric
# would be misleading; ±25% is a pragmatic threshold.
ACCURACY_TOLERANCE = 0.25


def load_cache(cache_path: Path) -> Dict[Tuple[str, str], float]:
    """Load the AI-learned (name, unit) -> grams cache, if present."""
    mapping: Dict[Tuple[str, str], float] = {}
    if not cache_path.exists():
        return mapping
    with cache_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            try:
                mapping[(row["Ingredient_Name"], row["Unit"])] = float(row["Grams_Per_Unit"])
            except (KeyError, ValueError, TypeError):
                continue
    return mapping


def evaluate(golden_path: Path = DEFAULT_GOLDEN,
             cache_path: Path = DEFAULT_CACHE) -> dict:
    """Run the eval and return a metrics dict (also used by tests)."""
    ai_mapping = load_cache(cache_path)

    total = 0
    covered = 0
    abs_errors = []
    rel_within_tol = 0
    methods: Counter = Counter()

    with golden_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            name, unit = row["name"], row["unit"]
            expected = float(row["expected_g_per_unit"])
            total += 1

            pred, method = resolve(name, unit, 1.0, ai_mapping)
            methods[method] += 1

            if pred is None:
                continue
            covered += 1
            err = abs(pred - expected)
            abs_errors.append(err)
            if expected > 0 and err / expected <= ACCURACY_TOLERANCE:
                rel_within_tol += 1

    coverage = covered / total if total else 0.0
    mae = sum(abs_errors) / len(abs_errors) if abs_errors else 0.0
    accuracy = rel_within_tol / covered if covered else 0.0

    return {
        "total": total,
        "covered": covered,
        "coverage": coverage,
        "mae_grams": mae,
        "accuracy_within_tol": accuracy,
        "tolerance": ACCURACY_TOLERANCE,
        "methods": dict(methods),
        "calls_saved_by_cache": methods[METHOD_CACHE],
        "would_need_llm_call": methods[METHOD_MISS],
    }


def _print_report(m: dict) -> None:
    pct = lambda x: f"{x * 100:.1f}%"
    print("=" * 48)
    print("Unit-normalization evaluation (offline, no LLM)")
    print("=" * 48)
    print(f"  golden samples      : {m['total']}")
    print(f"  coverage            : {pct(m['coverage'])}  ({m['covered']}/{m['total']})")
    print(f"  accuracy (±{int(m['tolerance']*100)}%)     : {pct(m['accuracy_within_tol'])}  of covered")
    print(f"  MAE                 : {m['mae_grams']:.2f} g  (covered only)")
    print("-" * 48)
    print("  resolution method breakdown:")
    for method, n in sorted(m["methods"].items(), key=lambda kv: -kv[1]):
        print(f"    {method:<16}: {n}")
    print("-" * 48)
    print(f"  API calls served from cache : {m['calls_saved_by_cache']}")
    print(f"  combos that would hit LLM   : {m['would_need_llm_call']}")
    print("=" * 48)


def main():
    parser = argparse.ArgumentParser(description="Offline eval for unit normalization")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN)
    parser.add_argument("--cache", type=Path, default=DEFAULT_CACHE)
    args = parser.parse_args()
    _print_report(evaluate(args.golden, args.cache))


if __name__ == "__main__":
    main()
