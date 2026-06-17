"""Pydantic schemas for the LLM unit-estimation feature.

Replaces fragile `json.loads` + manual dict access with validated, typed
structures, so a malformed or hallucinated LLM response is rejected at the
boundary instead of silently producing garbage grams downstream.
"""

import json
import re
from typing import List

from pydantic import BaseModel, Field, ValidationError


class LLMResponseError(ValueError):
    """Raised when an LLM response cannot be parsed into the expected schema."""


class UnitEstimate(BaseModel):
    """One (ingredient, unit) → grams-per-unit estimate from the LLM."""

    name: str
    unit: str
    # Grams for a single unit. Must be finite and non-negative; the model is
    # instructed to return 0 when it cannot estimate.
    g_per_unit: float = Field(ge=0)


class UnitEstimateBatch(BaseModel):
    """The full batch response: {"items": [UnitEstimate, ...]}."""

    items: List[UnitEstimate]


_JSON_FENCE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


def parse_llm_response(text: str) -> UnitEstimateBatch:
    """Parse a raw LLM text response into a validated UnitEstimateBatch.

    Tolerates three common shapes: clean JSON, a ```json fenced block, or JSON
    with stray fence markers. Raises LLMResponseError if none validate, so the
    caller can retry or skip rather than corrupt the cache.
    """
    candidates = [text]
    fenced = _JSON_FENCE.search(text or "")
    if fenced:
        candidates.append(fenced.group(1))
    candidates.append((text or "").replace("```json", "").replace("```", "").strip())

    last_err: Exception | None = None
    for raw in candidates:
        try:
            return UnitEstimateBatch.model_validate(json.loads(raw))
        except (json.JSONDecodeError, ValidationError, TypeError) as e:
            last_err = e
            continue

    raise LLMResponseError(f"could not parse LLM response: {last_err}")
