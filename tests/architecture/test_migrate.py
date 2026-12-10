# --------------------------------------------------------------------------
# Info      :   Verify the mechanical rewriting done by the migration tool.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Pure-function checks on synthetic source text; no repository file is moved.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""The migration tool must keep every importer working after files change package."""

from __future__ import annotations

from architecture.migrate import build_patterns, module_of, rewrite_text

NAMES = {
    "pkg.alpha.http": "pkg.common.http",
    "pkg.beta": "pkg.beta.models",
    "pkg.gamma.factory_guard": "pkg.beta.guarded",
}


def rewrite(source: str) -> str:
    pattern, _ = build_patterns(NAMES, {})
    return rewrite_text(source, pattern, NAMES, True)[0]


def test_module_names_follow_package_initialisers():
    assert module_of("pkg/alpha/__init__.py") == "pkg.alpha"
    assert module_of("pkg/alpha/http.py") == "pkg.alpha.http"


def test_dotted_references_in_code_and_strings_are_rewritten_whole_names_only():
    source = (
        "import pkg.alpha.http as h\n"
        'target = "pkg.alpha.http.Client"\n'
        "other = pkg.alpha.http_extra\n"
    )
    assert rewrite(source) == (
        "import pkg.common.http as h\n"
        'target = "pkg.common.http.Client"\n'
        "other = pkg.alpha.http_extra\n"
    )


def test_submodule_imports_are_split_by_destination():
    source = "from pkg.alpha import http, jwt\n"
    assert rewrite(source) == ("from pkg.alpha import jwt\nfrom pkg.common import http\n")


def test_renamed_submodule_keeps_the_name_callers_use():
    source = "from pkg.gamma import factory_guard\n\nfactory_guard.run()\n"
    assert rewrite(source) == (
        "from pkg.beta import guarded as factory_guard\n\nfactory_guard.run()\n"
    )
