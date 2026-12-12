# --------------------------------------------------------------------------
# Info      :   Shipping nest assets are repeatable, animated and distinguishable without colour.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-20
# Guide     :   Run with the managed test runner; the test creates and owns its data.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Shipping nest assets are repeatable, animated and distinguishable without colour."""

from itertools import combinations
from pathlib import Path
from runpy import run_path

from PIL import Image, ImageSequence


ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "desktop/frontend/src/assets"
ROLES = ("coder", "quality-sampler", "runner", "observer", "researcher")


def rgba(image: Image.Image) -> tuple[int, ...]:
    assert image.size == (48, 48)
    # Ignore the undefined RGB value below a fully transparent pixel.
    return tuple(
        (a << 24 | r << 16 | g << 8 | b) if a else 0
        for r, g, b, a in image.convert("RGBA").get_flattened_data()
    )


def still_pixels(path: Path) -> tuple[int, ...]:
    with Image.open(path) as image:
        return rgba(image)


def test_role_nests_regenerate_without_touching_generic(tmp_path):
    script = run_path(str(ROOT / "desktop/frontend/build/generate_dragon_nest.py"))
    assets = tmp_path / "desktop/frontend/src/assets"
    script["generate"](tmp_path, sheet=False)
    assert not list(assets.glob("dragon-nest.*"))
    script["generate"](tmp_path, generic=True)
    for name in ("dragon-nest", *(f"dragon-nests/{role}" for role in ROLES)):
        for ext in ("gif", "png"):
            path = f"{name}.{ext}"
            assert (assets / path).read_bytes() == (ASSETS / path).read_bytes(), path


def test_role_nests_have_distinct_alpha_shapes_and_matching_animated_first_frames():
    masks = {"generic": tuple(map(bool, still_pixels(ASSETS / "dragon-nest.png")))}
    for role in ROLES:
        path = ASSETS / "dragon-nests" / role
        still = still_pixels(path.with_suffix(".png"))
        assert set(pixel >> 24 for pixel in still) == {0, 255}, role
        masks[role] = tuple(map(bool, still))
        with Image.open(path.with_suffix(".gif")) as gif:
            assert gif.is_animated and gif.n_frames == 12 and gif.info["loop"] == 0, role
            decoded = [
                (rgba(frame), frame.info["duration"]) for frame in ImageSequence.Iterator(gif)
            ]
        frames, durations = zip(*decoded, strict=True)
        assert frames[0] == still, role
        assert sum(durations) == 2200 and len(set(frames)) == 7, (
            role
        )  # Rest, plus three eye poses per dragon.
        assert all(frame[36 * 48 :] == still[36 * 48 :] for frame in frames), (
            role
        )  # The nest stays put.
        assert all({pixel >> 24 for pixel in frame} == {0, 255} for frame in frames), role
    for (left, a), (right, b) in combinations(masks.items(), 2):
        # Require real silhouette changes, not just a recolour or a couple of dots.
        assert sum(x != y for x, y in zip(a, b)) >= 32 * 4, (left, right)
