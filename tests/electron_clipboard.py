# --------------------------------------------------------------------------
# Info      :   Scope clipboard tests to a real Chromium renderer, not the user.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-03
# Guide     :   Install after loading a window; navigation resets the clipboard.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Virtualize only the clipboard device; use the real page, keyboard and menus."""

from __future__ import annotations

import base64
import json

from tests.electron_support import Rig
from tests.ui_support import wait_for


class Clipboard:
    """Observe requested text/PNG bytes without reading or writing the Windows clipboard."""

    def __init__(self, rig: Rig) -> None:
        self._rig = rig

    async def install(self) -> None:
        await self._rig.js("""(() => {
            const state = window.testClipboard = {text: '', image: null};
            const clipboard = navigator.clipboard;
            clipboard.writeText = async text => { state.text = text; state.image = null; };
            clipboard.readText = async () => state.text;
            clipboard.write = async items => {
                state.image = await items[0].getType('image/png');
                state.text = '';
            };
            clipboard.read = async () => state.image ? [new ClipboardItem({'image/png': state.image})] : [];
            document.addEventListener('copy', event => {
                event.preventDefault();
                const input = event.target;
                state.image = null;
                state.text = typeof input.selectionStart === 'number' ?
                    input.value.slice(input.selectionStart, input.selectionEnd) : getSelection().toString();
            });
            document.addEventListener('keydown', event => {
                if (!event.ctrlKey || event.key.toLowerCase() !== 'v') return;
                event.preventDefault();
                const data = new DataTransfer();
                if (state.image) data.items.add(new File([state.image], 'clipboard.png', {type: 'image/png'}));
                else data.setData('text/plain', state.text);
                if (event.target.dispatchEvent(new ClipboardEvent('paste', {
                    clipboardData: data, bubbles: true, cancelable: true,
                })) && !state.image) document.execCommand('insertText', false, state.text);
            }, true);
        })()""")

    async def write_text(self, text: str) -> None:
        await self._rig.js(
            f"Object.assign(testClipboard, {{text: {json.dumps(text)}, image: null}}); null"
        )

    async def text(self) -> str:
        return await self._rig.js("testClipboard.text")

    async def wait_text(self, text: str) -> None:
        await wait_for(
            lambda: self._rig.js(f"testClipboard.text === {json.dumps(text)}"),
            5,
            "the requested clipboard text",
        )

    async def write_image(self, png: bytes) -> None:
        encoded = base64.b64encode(png).decode("ascii")
        await self._rig.js(f"""(() => {{
            const bytes = Uint8Array.from(atob({json.dumps(encoded)}), ch => ch.charCodeAt(0));
            testClipboard.image = new Blob([bytes], {{type: 'image/png'}});
            testClipboard.text = '';
        }})()""")

    async def image(self) -> bytes:
        await wait_for(
            lambda: self._rig.js("testClipboard.image instanceof Blob"),
            5,
            "the requested clipboard PNG",
        )
        encoded = await self._rig.js("""new Promise(resolve => {
            const reader = new FileReader();
            reader.onload = () => resolve(reader.result.split(',')[1]);
            reader.readAsDataURL(testClipboard.image);
        })""")
        return base64.b64decode(encoded)
