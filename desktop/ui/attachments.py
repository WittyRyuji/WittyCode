"""Translate Qt clipboard and drag-and-drop data into prompt attachments."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QEvent, QMimeData, Qt
from PySide6.QtGui import QDropEvent, QImage, QPixmap

from desktop.core.prompt.attachment import (
    BROKEN_IMAGE,
    HARD_ATTACHMENTS,
    PASTED_NAME,
    Attachment,
    Loaded,
    Rejection,
    load_bytes,
    load_paths,
)
from desktop.ui import imaging


def load_image(image: QImage, name: str = PASTED_NAME) -> Attachment | Rejection:
    """Encode the platform clipboard pixels and use the common upload policy."""

    if image.isNull():
        return Rejection(name, BROKEN_IMAGE)
    encoded = imaging.encode(image, "PNG")
    result = load_bytes(name + ".png", encoded)
    if isinstance(result, Attachment) and result.media_type == "image/jpeg":
        return replace(result, name=name + ".jpg")
    return result


# --------------------------------------------------------------------------- clipboard and drag-and-drop data

DROP_EVENTS = (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop)


def copy_action(event: QDropEvent) -> Qt.DropAction:
    """How to answer a drag of files or a picture: copy, never move.

    Explorer deletes the original files when a drop is accepted as a move; attaching must leave them alone.
    ``IgnoreAction`` means the drag offers nothing else, and so cannot be accepted.
    """
    offered = event.possibleActions()
    for action in (Qt.DropAction.CopyAction, Qt.DropAction.LinkAction):
        if offered & action:
            return action
    return Qt.DropAction.IgnoreAction


def accept_drag(event: QDropEvent) -> bool:
    """Accept a drag that carries files or a picture (as a copy); ``False`` for anything else, which is left alone."""
    action = copy_action(event)
    if action is Qt.DropAction.IgnoreAction or not wants_attachments(event.mimeData()):
        return False
    event.setDropAction(action)
    event.accept()
    return True


def claim_drag(event: QDropEvent) -> bool:
    """Deal with a drag of files or a picture: accept it as a copy or, when it offers nothing but a move, refuse it.

    ``False`` means the drag is none of our business and the widget may handle it as it would otherwise. A refused
    drag must not reach a widget that accepts files as text or navigates to them: that one would take it as a move,
    and Explorer then deletes the originals. Check ``event.isAccepted()`` to tell the two outcomes apart.
    """
    if accept_drag(event):
        return True
    if wants_attachments(event.mimeData()):
        event.ignore()
        return True
    return False


def mime_paths(mime: QMimeData) -> list[str]:
    """Local files in a clipboard or drag payload (Explorer puts them there as ``file:`` URLs)."""
    return [url.toLocalFile() for url in mime.urls() if url.isLocalFile() and url.toLocalFile()]


def mime_image(mime: QMimeData) -> QImage | None:
    if not mime.hasImage():
        return None
    data = mime.imageData()
    if isinstance(data, QPixmap):
        data = data.toImage()
    return data if isinstance(data, QImage) and not data.isNull() else None


def _has_plain_text(mime: QMimeData) -> bool:
    return mime.hasFormat("text/plain") and bool(mime.text().strip())


def wants_attachments(mime: QMimeData) -> bool:
    """Whether pasting or dropping this should attach something instead of inserting text.

    Local files always attach. A picture attaches unless the data also carries text (cells copied from a
    spreadsheet come with a picture of themselves, and the user wants the text then).
    """
    if mime_paths(mime):
        return True
    return mime.hasImage() and not _has_plain_text(mime)


def load_mime(mime: QMimeData, *, room: int = HARD_ATTACHMENTS) -> Loaded:
    paths = mime_paths(mime)
    if paths:
        return load_paths(paths, room=room)
    result = Loaded()
    image = mime_image(mime)
    if image is not None:
        result.add(load_image(image))
    return result
