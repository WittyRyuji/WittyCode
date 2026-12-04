# --------------------------------------------------------------------------
# Info      :   Verify stable logical identity across browse, resume, replacement and close.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-04
# Guide     :   Handles deliberately compare equal; only object identity can grant ownership.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from dataclasses import dataclass

import pytest

from core.session.registry import SessionRegistry


@dataclass
class Handle:
    native: str = "same-native-id"


@dataclass
class Session:
    cid: str
    controller: Handle


def test_replacement_is_conditional_and_preserves_other_sessions_and_ids():
    registry = SessionRegistry[Session]()
    view, resumed, other = Handle(), Handle(), Handle()
    session = Session(registry.next_id(), view)
    another = Session(registry.next_id(), other)
    registry.register(session)
    registry.register(another)
    assert not registry.bind(session, view, other)
    assert registry.for_handle(other) is another
    with pytest.raises(ValueError):
        registry.register(Session(registry.next_id(), view))

    def interrupted():
        raise OSError("failed to prepare")

    with pytest.raises(OSError):
        registry.bind(session, view, resumed, prepare=interrupted)
    assert session.controller is view and registry.for_handle(resumed) is None
    assert registry.bind(session, view, resumed)
    assert registry[session.cid] is session and registry.for_handle(view) is None
    assert registry.for_handle(resumed) is session and not registry.bind(session, view, Handle())
    assert registry.release(session) and not registry.release(session)
    assert not registry.bind(session, resumed, Handle()) and registry.for_handle(resumed) is None
    assert registry[another.cid] is another


def test_restore_reservations_hide_only_the_same_backend_and_native_id_until_cleanup():
    registry = SessionRegistry()
    with pytest.raises(OSError):
        with registry.restore("source", "n") as reserved:
            assert reserved and registry.restoring("source", "n")
            assert not registry.restoring("other", "n")
            with registry.restore("source", "n") as second:
                assert not second
            assert registry.restoring("source", "n")
            raise OSError("failed to restore")
    assert not registry.restoring("source", "n") and not registry
