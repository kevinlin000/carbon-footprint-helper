"""Pure, dependency-free unit-normalization logic.

Extracted from main.py so the conversion rules can be unit-tested without
pulling in pandas / google-genai / kafka. main.py imports everything here and
keeps only the I/O + AI-calling orchestration.
"""

from fractions import Fraction
from typing import Dict, Optional, Tuple

# ================= 轉換規則庫 (Conversion rule tables) =================
# Standard mass units → grams per 1 unit.
# NOTE: the vague-unit values (少許/適量/一小撮/把) are deliberate *estimates*,
# not measured constants. They are a known, documented source of error rather
# than "precise" figures — see README "Limitations".
STANDARD_RULES: Dict[str, float] = {
    "kg": 1000, "公斤": 1000,
    "g": 1, "克": 1, "公克": 1,
    "斤": 600, "台斤": 600,
    "兩": 37.5,
    "磅": 453.6, "lb": 453.6,
    "oz": 28.35, "盎司": 28.35,
    "少許": 0.5, "適量": 1.0, "一小撮": 0.5, "把": 30.0,
}

# Ingredient-specific overrides: (ingredient_key, unit) → grams per 1 unit.
SPECIFIC_RULES: Dict[Tuple[str, str], float] = {
    ("蛋", "個"): 50.0, ("雞蛋", "個"): 50.0, ("全蛋", "個"): 50.0,
    ("蛋黃", "個"): 20.0, ("蛋白", "個"): 30.0, ("連殼雞蛋", "個"): 65.0,
    ("B.雞蛋", "顆"): 50.0,
    ("白米", "杯"): 145.0, ("米", "杯"): 145.0, ("糯米粉", "杯"): 120.0,
    ("糖", "杯"): 200.0, ("砂糖", "杯"): 200.0, ("細砂糖", "杯"): 200.0,
    ("麵粉", "杯"): 120.0, ("低筋麵粉", "杯"): 120.0,
    ("中筋麵粉", "杯"): 120.0, ("高筋麵粉", "杯"): 120.0,
    ("油", "杯"): 227.0, ("奶油", "大匙"): 13.0,
}

# Volume units → millilitres (treated ~1 ml ≈ 1 g as a generic approximation).
VOLUME_TO_ML: Dict[str, float] = {
    "大匙": 15, "tbsp": 15, "T": 15, "匙": 15,
    "小匙": 5, "tsp": 5, "t": 5, "茶匙": 5,
    "杯": 240, "cup": 240, "C": 240, "米杯": 180,
    "ml": 1, "cc": 1, "㏄": 1, "公升": 1000, "L": 1000,
    "又1/2杯": 360, "又1/2大匙": 22.5,
}


def match_specific_rule(name: str, unit: str) -> Optional[float]:
    """Find the most specific SPECIFIC_RULES match for (name, unit).

    Matches when the unit is identical AND the rule's ingredient key is a
    *suffix* of the name (Chinese head noun trails, e.g. 雞蛋/連殼雞蛋 end with
    蛋), then prefers the longest key so ('連殼雞蛋','個')=65 wins over
    ('蛋','個')=50.

    Suffix matching (not arbitrary substring `in`) avoids false hits the old
    code had: '玉米' no longer matches '米' for most units, '蛋糕'/'鬆餅' no
    longer match '蛋'. Residual edge cases (e.g. '玉米' + '杯') are rare and
    documented rather than silently mis-priced.
    """
    best_val: Optional[float] = None
    best_len = -1
    for (r_n, r_u), val in SPECIFIC_RULES.items():
        if r_u == unit and name.endswith(r_n) and len(r_n) > best_len:
            best_val = val
            best_len = len(r_n)
    return best_val


def parse_weight(raw_weight, unit: str) -> float:
    """Parse a raw recipe weight into a numeric multiplier.

    - Missing / blank / NaN weights default to 1.0 when the unit itself implies
      a quantity (a standard or volume unit), otherwise 0.0.
    - Fractions like '1/2' are parsed safely with Fraction — never eval().
    - Anything unparseable falls back to 0.0.
    """
    is_missing = raw_weight is None
    if not is_missing:
        try:
            is_missing = raw_weight != raw_weight  # NaN is the only x != x
        except Exception:
            is_missing = False

    w_str = str(raw_weight).strip()
    if is_missing or w_str.lower() in ("nan", "null", ""):
        return 1.0 if (unit in STANDARD_RULES or unit in VOLUME_TO_ML) else 0.0

    try:
        if "/" in w_str:
            return float(Fraction(w_str))
        return float(w_str)
    except (ValueError, ZeroDivisionError):
        return 0.0


# Tier tags returned by resolve(), in priority order. "ai_cache" means a value
# the LLM previously learned and we served for free; "miss" means we would have
# to call the LLM.
METHOD_SPECIFIC = "specific_rule"
METHOD_STANDARD = "standard_unit"
METHOD_CACHE = "ai_cache"
METHOD_VOLUME = "volume_approx"
METHOD_MISS = "miss"


def resolve(name: str, unit: str, weight: float,
            ai_mapping: Optional[Dict[Tuple[str, str], float]] = None
            ) -> Tuple[Optional[float], str]:
    """Resolve grams using a fixed priority order, returning (grams, method).

      1. ingredient-specific rule (most specific suffix match)
      2. standard mass unit
      3. AI-learned (name, unit) mapping  ← served from cache, no API call
      4. generic volume → ml approximation

    `method` is one of the METHOD_* tags, used for cache observability and for
    the offline eval harness. Returns (None, "miss") when nothing applies.
    """
    ai_mapping = ai_mapping or {}

    specific_val = match_specific_rule(name, unit)
    if specific_val is not None:
        return weight * specific_val, METHOD_SPECIFIC
    if unit in STANDARD_RULES:
        return weight * STANDARD_RULES[unit], METHOD_STANDARD
    if (name, unit) in ai_mapping:
        return weight * ai_mapping[(name, unit)], METHOD_CACHE
    if unit in VOLUME_TO_ML:
        return weight * VOLUME_TO_ML[unit], METHOD_VOLUME
    return None, METHOD_MISS


def compute_grams(name: str, unit: str, weight: float,
                  ai_mapping: Optional[Dict[Tuple[str, str], float]] = None) -> Optional[float]:
    """Convert `weight` in `unit` to grams (see resolve() for the priority order).

    Returns grams (float) or None when no rule applies. Thin wrapper over
    resolve() so the priority logic has a single source of truth.
    """
    return resolve(name, unit, weight, ai_mapping)[0]
