# --------------------------------------------------------------------------
# Info      :   Pin non-interactive Git configuration for workspace tools.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Neutral Git child-process defaults shared by shell and file inventory."""

_GIT_NEUTRAL = (
    ("core.fsmonitor", "false"),
    ("core.pager", "cat"),
    ("core.askPass", ""),
    ("core.gitProxy", ""),
    ("core.alternateRefsCommand", ""),
    ("uploadpack.packObjectsHook", ""),
)
"""Repository settings that would let a repository choose a program for Git to run, with a value that stops it.

Only the ones that no ordinary command needs: ``diff.external``, a ``textconv`` or ``filter`` driver, ``gpg.program``,
``core.hooksPath`` and ``credential.helper`` have no neutral value here. Emptying ``diff.external`` makes every
``git diff`` fail ("cannot spawn"), and pointing ``core.hooksPath`` at a folder that does not exist would move the
hooks Git runs from ``.git/hooks`` (which a write has to be confirmed for) to a name inside the project (which it does
not). ``git_metadata.git_runs_own_programs`` asks about those instead.
"""


def neutralize_git_environment(env: dict[str, str]) -> None:
    """Add the neutralising settings as ``GIT_CONFIG_*`` entries, after any the environment already carries.

    Git applies them like ``-c`` options, which beat the repository's own ``.git/config``, and passes them on to every
    Git it starts itself. Done for every command, not only for one that names Git: a script, a build or a hook may run
    Git too, and these values take nothing away from it.
    """
    try:
        start = int(env.get("GIT_CONFIG_COUNT", "0"))
    except ValueError:
        start = 0
    for offset, (key, value) in enumerate(_GIT_NEUTRAL):
        env[f"GIT_CONFIG_KEY_{start + offset}"] = key
        env[f"GIT_CONFIG_VALUE_{start + offset}"] = value
    env["GIT_CONFIG_COUNT"] = str(start + len(_GIT_NEUTRAL))
