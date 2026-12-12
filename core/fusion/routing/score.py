# --------------------------------------------------------------------------
# Info      :   Exact input domain shared by allocation and plan parsing.
# Author    :   WittyCode contributors
# Date      :   2026-12-12
# Guide     :   Keep decimal conversion independent of routing and execution.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from fractions import Fraction


_SCORE_DIGITS = 30
"""A score may carry at most 30 significant digits and a 30-shift decimal exponent; anything wilder is refused
before it can construct a giant ``Fraction`` or a huge ``Decimal`` mantissa."""
_MAX_SCORE_BITS = 160
"""A supplied ``Fraction``'s numerator/denominator bit bound; the exact decimals above need far less."""


def _bounded_decimal(value: Decimal) -> Decimal:
    if (
        not value.is_finite()
        or len(value.as_tuple().digits) > _SCORE_DIGITS
        or abs(value.adjusted()) > _SCORE_DIGITS
    ):
        raise ValueError("The score must be a finite decimal in 0..1.")
    return value


def check_score(value: object) -> Fraction:
    """One decimal score in ``0..1``, converted exactly; bool and non-finite values are refused."""
    score: Fraction
    if isinstance(value, bool):
        raise ValueError("The score must be a decimal in 0..1.")
    if isinstance(value, Fraction):
        score = value
    elif isinstance(value, int):
        score = Fraction(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("The score must be a finite decimal in 0..1.")
        score = Fraction(str(value))
    elif isinstance(value, Decimal):
        score = Fraction(_bounded_decimal(value))
    elif isinstance(value, str):
        try:
            parsed = Decimal(value)
        except InvalidOperation:
            raise ValueError("The score must be a decimal in 0..1.") from None
        score = Fraction(_bounded_decimal(parsed))
    else:
        raise ValueError("The score must be a decimal in 0..1.")
    if (
        score.denominator.bit_length() > _MAX_SCORE_BITS
        or score.numerator.bit_length() > _MAX_SCORE_BITS
    ):
        raise ValueError("The score must be a decimal in 0..1.")
    if not 0 <= score <= 1:
        raise ValueError("The score must be a decimal in 0..1.")
    return score
