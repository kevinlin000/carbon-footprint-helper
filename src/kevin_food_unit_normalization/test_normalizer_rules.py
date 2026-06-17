"""Unit tests for the pure normalization logic.

Run from the package directory:
    cd src/kevin_food_unit_normalization && python -m pytest -q
or without pytest installed:
    python test_normalizer_rules.py
"""

from normalizer_rules import (
    match_specific_rule,
    parse_weight,
    compute_grams,
)


# ---------- match_specific_rule ----------

def test_specific_rule_exact_match():
    assert match_specific_rule("雞蛋", "個") == 50.0


def test_specific_rule_longest_suffix_wins():
    # '連殼雞蛋' must win over the shorter '蛋' rule.
    assert match_specific_rule("連殼雞蛋", "個") == 65.0


def test_specific_rule_no_false_substring_hit():
    # Regression: old `in` logic matched '蛋糕'/'玉米'; suffix logic must not.
    assert match_specific_rule("蛋糕", "個") is None
    assert match_specific_rule("玉米", "個") is None


def test_specific_rule_unit_must_match():
    assert match_specific_rule("雞蛋", "公克") is None


# ---------- parse_weight ----------

def test_parse_weight_plain_number():
    assert parse_weight("3", "個") == 3.0


def test_parse_weight_fraction_is_safe():
    # '1/2' parsed via Fraction, never eval.
    assert parse_weight("1/2", "杯") == 0.5


def test_parse_weight_missing_with_quantity_unit_defaults_to_one():
    # Blank weight but unit implies a quantity → 1 unit.
    assert parse_weight("", "克") == 1.0
    assert parse_weight(None, "杯") == 1.0


def test_parse_weight_missing_without_quantity_unit_is_zero():
    assert parse_weight("nan", "朵") == 0.0


def test_parse_weight_garbage_falls_back_to_zero():
    assert parse_weight("abc", "個") == 0.0


# ---------- compute_grams (priority order) ----------

def test_compute_grams_specific_rule_first():
    # 2 顆雞蛋 → 2 * 50
    assert compute_grams("雞蛋", "個", 2.0) == 100.0


def test_compute_grams_standard_unit():
    assert compute_grams("醬油", "公克", 250.0) == 250.0


def test_compute_grams_ai_mapping_fallback():
    ai = {("香菇", "朵"): 12.0}
    assert compute_grams("香菇", "朵", 3.0, ai) == 36.0


def test_compute_grams_volume_unit():
    assert compute_grams("水", "杯", 1.0) == 240.0


def test_compute_grams_unknown_returns_none():
    assert compute_grams("某神秘食材", "搓", 1.0) is None


if __name__ == "__main__":
    # Minimal runner so it works without pytest.
    import sys
    funcs = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in funcs:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {e}")
    print(f"\n{len(funcs) - failed}/{len(funcs)} passed")
    sys.exit(1 if failed else 0)
