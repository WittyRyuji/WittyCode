# --------------------------------------------------------------------------
# Info      :   Translate contention on a plugin configuration file into a settings error.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   Use the common process lock; errors from the protected operation must reach the caller unchanged.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from contextlib import ExitStack, contextmanager
from pathlib import Path

from core.extension.plugin_http import PluginError
from core.file_lock import transaction_lock


@contextmanager
def lock_file(file: Path):
    with ExitStack() as stack:
        try:
            stack.enter_context(transaction_lock(file, busy_message="plugin.busy"))
        except TimeoutError as error:
            raise PluginError("plugin.busy") from error
        yield
