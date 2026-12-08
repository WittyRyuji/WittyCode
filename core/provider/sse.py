# --------------------------------------------------------------------------
# Info      :   Frame the data payload of a server-sent event without interpreting any model protocol.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-05
# Guide     :   A final unterminated frame may contain data; only its protocol decoder can confirm completion.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from collections.abc import AsyncIterator


async def sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    data: list[str] = []
    async for line in lines:
        if line == "":
            if data:
                yield "\n".join(data)
                data.clear()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip(" "))
    if data:
        yield "\n".join(data)
