# --------------------------------------------------------------------------
# Info      :   Deterministic Fusion seat and model selection.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-26
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Deterministic Fusion seat and model selection.

Pure Python: no I/O, no network and no model request. The harness supplies raw facts and trusted
provider-native model identities; the returned receipt is JSON-serializable and compact enough to
freeze or show in the UI.

Supported API: ``rank_order_pool(preference, seat, offers)`` ranks one configured V1.2 pool (each offer ``{"id", "score", "cost"}``) by the cost-quality preference; who checks a delivery is ``review_seat``.

``chatgpt:``, ``devin:`` and ``factory:`` page ids carry their native model id. An ``api:`` page id
is only a page alias: pass ``actual_model`` (or ``native``) from the provider record. Unknown profile
fields stay unknown; they are never filled with zero.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from functools import cmp_to_key
import math

from core.provider.chatgpt.models import split_speed_model
from core.provider.sources import backend_for

SEATS = ("L1", "L2", "L3")
_VERSION = 1
_MAX_TEXT = 512
_MAX_ITEMS = 128
_METRIC_DIGITS = 30


@dataclass(frozen=True, slots=True)
class _Offer:
    model: str
    actual: str
    score: Decimal | None
    cost: Decimal | None
    position: int

    def utility(self, x: Fraction) -> Fraction | None:
        score = Fraction(self.score) if self.score is not None else None
        cost = Fraction(self.cost) if self.cost is not None else None
        if x == 0:
            return None if cost is None else -cost / 5
        if x == 1:
            return None if score is None else score / 5
        if score is None or cost is None:
            return None
        return x * score / 5 - (1 - x) * cost / 5


def _index(name: str, value: object, upper: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= upper:
        raise ValueError(f"{name} must be an integer in 0..{upper}.")
    return value


def _flag(name: str, value: object) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be true or false.")
    return value


def _text(value: object, name: str, limit: int = _MAX_TEXT) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or any(ord(c) < 32 for c in value)
    ):
        raise ValueError(f"{name} must be a short non-empty string.")
    return value.strip()


def actual_model_id(page_id: object, native: object = None) -> str:
    """The trusted actual model id for a configured page model id.

    Non-API Fusion page ids encode their native model id. API page ids are aliases and require the
    provider-native ``native`` value; using the alias itself is refused because it cannot prove identity.
    """
    model = _text(page_id, "A model id")
    if native is not None:
        return _text(native, "The provider-native model id")
    backend = backend_for(model)
    if backend is None:
        raise ValueError("A model id must use a configured Fusion backend prefix.")
    if backend.fusion_backend == "api":
        raise ValueError("An API page model id is an alias; pass the provider-native model id.")
    speed = split_speed_model(model)
    return speed[0] if speed is not None else model[len(backend.prefix) :].strip()


def _explicit_actual(item: Mapping[str, object]) -> object:
    values = [
        item[key] for key in ("actual_model", "actual", "native") if item.get(key) is not None
    ]
    if (
        len(values) > 1
        and len({_text(value, "The provider-native model id") for value in values}) != 1
    ):
        raise ValueError("Conflicting provider-native model ids.")
    return values[0] if values else None


def _model_and_actual(item: Mapping[str, object], owner: str) -> tuple[str, str]:
    raw_model = item.get("id", item.get("model"))
    model = _text(raw_model, f"A {owner} model id")
    backend = backend_for(model)
    if backend is None:
        raise ValueError(f"A {owner} model id must use a configured Fusion backend prefix.")
    actual = (
        _text(_explicit_actual(item), "The provider-native model id")
        if _explicit_actual(item) is not None
        else None
    )
    if backend.fusion_backend == "api":
        if actual is None:
            raise ValueError(
                f"A {owner} API page model id is an alias; pass the provider-native model id."
            )
        return model, actual
    encoded = actual_model_id(model)
    if actual is not None and actual != encoded:
        raise ValueError(f"A {owner} native model id does not match its non-API page model id.")
    return model, encoded


def _metric(value: object, name: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite non-negative decimal or null.")
    try:
        if isinstance(value, int):
            number = Decimal(value)
        elif isinstance(value, float):
            if not math.isfinite(value):
                raise ValueError
            number = Decimal(str(value))
        elif isinstance(value, Decimal):
            number = value
        elif isinstance(value, str):
            if not value.strip():
                raise ValueError
            number = Decimal(value.strip())
        else:
            raise ValueError
    except (InvalidOperation, ValueError, OverflowError):
        raise ValueError(f"{name} must be a finite non-negative decimal or null.") from None
    if (
        not number.is_finite()
        or number < 0
        or len(number.as_tuple().digits) > _METRIC_DIGITS
        or abs(number.adjusted()) > _METRIC_DIGITS
    ):
        raise ValueError(f"{name} must be a finite non-negative decimal or null.")
    return number


def _offer(item: object, seat: str, position: int) -> _Offer:
    if not isinstance(item, Mapping):
        raise ValueError(f"A {seat} model offer must be an object.")
    model, actual = _model_and_actual(item, f"{seat} model")
    return _Offer(
        model,
        actual,
        _metric(item.get("score"), "A model score"),
        _metric(item.get("cost"), "A model cost"),
        position,
    )


def _compare_metric(left: Decimal | None, right: Decimal | None, *, high_first: bool) -> int:
    """A known tie-break value outranks an unknown one; two unknowns stay tied for configured order."""
    if left is None or right is None:
        return 0 if left is right else (-1 if left is not None else 1)
    if left == right:
        return 0
    better = left > right if high_first else left < right
    return -1 if better else 1


def _compare_position(left: _Offer, right: _Offer) -> int:
    return (left.position > right.position) - (left.position < right.position)


def _stable_model_key(offer: _Offer) -> tuple[str, str, str, str]:
    """A case-normalized, input-order-independent model key; exact text only breaks casefold collisions."""
    return offer.model.casefold(), offer.model, offer.actual.casefold(), offer.actual


def _compare_model_id(left: _Offer, right: _Offer) -> int:
    left_key, right_key = _stable_model_key(left), _stable_model_key(right)
    return (left_key > right_key) - (left_key < right_key)


def _complete_metrics(offer: _Offer) -> bool:
    return offer.score is not None and offer.cost is not None


def _compare_offers(left: _Offer, right: _Offer, x: Fraction) -> int:
    left_utility, right_utility = left.utility(x), right.utility(x)
    if left_utility is None or right_utility is None:
        if left_utility is not None:
            return -1
        if right_utility is not None:
            return 1
        return _compare_position(left, right)
    if left_utility != right_utility:
        return -1 if left_utility > right_utility else 1
    cost_order = _compare_metric(left.cost, right.cost, high_first=False)
    if cost_order:
        return cost_order
    score_order = _compare_metric(left.score, right.score, high_first=True)
    if score_order:
        return score_order
    if _complete_metrics(left) and _complete_metrics(right):
        model_order = _compare_model_id(left, right)
        if model_order:
            return model_order
    return _compare_position(left, right)


def _ranked_pool(items: object, seat: str, x: Fraction) -> list[_Offer]:
    if items is None:
        return []
    if isinstance(items, (str, bytes)) or not isinstance(items, Iterable):
        raise ValueError(f"The {seat} model pool must be a list of model offers.")
    values = list(items)
    if len(values) > _MAX_ITEMS:
        raise ValueError(f"The {seat} model pool is too large.")
    ranked = sorted(
        (_offer(item, seat, position) for position, item in enumerate(values)),
        key=cmp_to_key(lambda left, right: _compare_offers(left, right, x)),
    )
    unique: dict[str, _Offer] = {}
    for offer in ranked:
        unique.setdefault(offer.actual.casefold(), offer)
    return list(unique.values())


def _decimal_text(value: Fraction | Decimal) -> str:
    fraction = Fraction(value)
    numerator, denominator = fraction.numerator, fraction.denominator
    sign = "-" if numerator < 0 else ""
    numerator = abs(numerator)
    twos = fives = 0
    rest = denominator
    while rest % 2 == 0:
        twos += 1
        rest //= 2
    while rest % 5 == 0:
        fives += 1
        rest //= 5
    if rest != 1:
        return f"{sign}{numerator}/{denominator}"
    scale = max(twos, fives)
    numerator *= 2 ** (scale - twos) * 5 ** (scale - fives)
    digits = str(numerator).zfill(scale + 1)
    whole, fraction_part = digits[: -scale or None], digits[-scale:] if scale else ""
    text = whole + (("." + fraction_part.rstrip("0")) if fraction_part.rstrip("0") else "")
    return sign + (text if text else "0")


def _rank_basis(offer: _Offer, x: Fraction) -> str:
    if offer.utility(x) is not None:
        if x == 0 and offer.score is None:
            return "cost-only endpoint utility; missing score cannot break ties, so configured order decides"
        if x == 1 and offer.cost is None:
            return "score-only endpoint utility; missing cost cannot break ties, so configured order decides"
        return "utility; ties use cost, score, then the casefolded stable model id"
    if x == 0:
        return "configured-order fallback: utility is unknown because cost is missing at the cost-only endpoint"
    if x == 1:
        return "configured-order fallback: utility is unknown because score is missing at the score-only endpoint"
    missing = ", ".join(
        name for name, value in (("score", offer.score), ("cost", offer.cost)) if value is None
    )
    return f"configured-order fallback: utility is unknown at 0<x<1; missing {missing}"


def _offer_json(offer: _Offer, seat: str, identity: str, x: Fraction) -> dict[str, object]:
    utility = offer.utility(x)
    return {
        "seat": seat,
        "identity": identity,
        "model": offer.model,
        "actual_model": offer.actual,
        "score": _decimal_text(offer.score) if offer.score is not None else None,
        "cost": _decimal_text(offer.cost) if offer.cost is not None else None,
        "utility": _decimal_text(utility) if utility is not None else None,
        "rank_basis": _rank_basis(offer, x),
    }


def rank_order_pool(preference: int, seat: str, offers: list[dict]) -> list[dict[str, object]]:
    """Rank a configured V1.2 expert pool without introducing a new seat or an execution stage."""

    weight = Fraction(_index("N", preference, 100), 100)
    return [_offer_json(offer, seat, "", weight) for offer in _ranked_pool(offers, seat, weight)]
