"""Tests for the LLM schema validation, resolve() tagging, and eval harness."""

import pytest

from schemas import parse_llm_response, LLMResponseError, UnitEstimateBatch
from normalizer_rules import (
    resolve,
    METHOD_SPECIFIC, METHOD_STANDARD, METHOD_CACHE, METHOD_VOLUME, METHOD_MISS,
)
import eval_normalizer


# ---------- schema validation ----------

def test_parse_clean_json():
    b = parse_llm_response('{"items":[{"name":"香菇","unit":"朵","g_per_unit":12.0}]}')
    assert isinstance(b, UnitEstimateBatch)
    assert b.items[0].name == "香菇" and b.items[0].g_per_unit == 12.0


def test_parse_fenced_json():
    b = parse_llm_response('```json\n{"items":[{"name":"蛋","unit":"個","g_per_unit":50}]}\n```')
    assert b.items[0].unit == "個"


def test_parse_rejects_garbage():
    with pytest.raises(LLMResponseError):
        parse_llm_response("sorry, I cannot help with that")


def test_parse_rejects_negative_grams():
    # g_per_unit has ge=0; a negative estimate must be rejected.
    with pytest.raises(LLMResponseError):
        parse_llm_response('{"items":[{"name":"x","unit":"個","g_per_unit":-5}]}')


# ---------- resolve() method tagging ----------

def test_resolve_specific_tag():
    grams, method = resolve("雞蛋", "個", 1.0)
    assert grams == 50.0 and method == METHOD_SPECIFIC


def test_resolve_standard_tag():
    _, method = resolve("醬油", "公克", 1.0)
    assert method == METHOD_STANDARD


def test_resolve_cache_tag():
    _, method = resolve("香菇", "朵", 1.0, {("香菇", "朵"): 12.0})
    assert method == METHOD_CACHE


def test_resolve_volume_tag():
    _, method = resolve("水", "杯", 1.0)
    assert method == METHOD_VOLUME


def test_resolve_miss_tag():
    grams, method = resolve("某神秘食材", "搓", 1.0)
    assert grams is None and method == METHOD_MISS


# ---------- eval harness ----------

def test_eval_runs_on_bundled_golden_set():
    m = eval_normalizer.evaluate()
    # structural sanity: real metrics in valid ranges
    assert m["total"] > 0
    assert 0.0 <= m["coverage"] <= 1.0
    assert 0.0 <= m["accuracy_within_tol"] <= 1.0
    assert m["mae_grams"] >= 0.0
    assert sum(m["methods"].values()) == m["total"]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
