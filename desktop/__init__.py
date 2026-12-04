# --------------------------------------------------------------------------
# Info      :   WittyCode: a Windows desktop client for coding agents.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""WittyCode: a Windows desktop client for coding agents."""

from desktop import _pyguard  # noqa: F401  (must stay first: aborts unless Python 3.11.x)
from desktop.core.version import __version__ as __version__
