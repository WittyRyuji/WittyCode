# --------------------------------------------------------------------------
# Info      :   Verify structured investigation, scope reuse and host-owned negative evidence.
# Author    :   WittyCode contributors
# Date      :   2026-12-10
# Guide     :   Run with the managed test runner; all inference uses a local fake.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------

import asyncio
import json
import os
import subprocess

import pytest

from core.fusion.discussion.detail_dispatch import DetailDispatch
from core.fusion.discussion.detail_evidence import ReadEvidence
from core.fusion.discussion.detail_seat import investigate
from core.fusion.discussion import detail_query
from core.fusion.discussion.detail_query import DECLARATION, REPLY_CHARS, DetailQuery, decode
from tests.fake_responses import call, cut, say
from tests.test_fusion_identity_runtime import _fusion, _output, _turn


@pytest.mark.parametrize(
    "bad",
    [
        "Please check the file first: synthetic reply body",
        '```json\n{"read":"file"}\n```',
        '{"facts":[{"fact":"synthetic reply body"}',
        '{"facts":"synthetic reply body","unknown":[]}',
    ],
)
def test_protocol_correction_reuses_read_evidence_and_safe_diagnostics(tmp_path, caplog, bad):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            registry = main.active_team.registry
            (main.project / "inventory").write_text("items = 4\n", encoding="utf-8")
            fact = {"path": "inventory", "line": 1, "fact": "items = 4"}
            fake.script(
                call("detail_query", {"read": "inventory"}),
                say(bad),
                call("detail_query", {"facts": [fact], "unknown": []}),
            )
            receipt = await investigate(
                main, "L3", {"id": "stock", "question": "Check inventory"}, []
            )
            assert receipt["status"] == "verified" and receipt["facts"] == [fact]
            assert registry.calls == len(fake.requests) == 3
            retained = json.dumps(fake.requests[-1]["input"])
            assert "items = 4" in retained and "fusion.detail.protocol" in retained
            schema = fake.requests[0]["tools"][0]["parameters"]
            assert {
                "list",
                "read",
                "search",
                "tree",
                "search_under",
                "facts",
                "negative",
                "unknown",
            } <= schema["properties"].keys()
            assert bad not in caplog.text and "synthetic reply body" not in caplog.text
            assert any(
                getattr(record, "stage", None) == "fusion.detail.protocol"
                for record in caplog.records
            )

    asyncio.run(run())


def test_investigation_pairs_reads_and_corrections_with_the_original_calls(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "inventory").write_text("items = 4\n", encoding="utf-8")
            fact = {"path": "inventory", "line": 1, "fact": "items = 4"}
            read = call("detail_query", {"read": "inventory"}, call_id="stock", item_id="fc_read")
            read[1:1] = say("", thinking="Locate the count")[1:4]
            fake.script(
                read,
                call("detail_query", {"line": 1}, call_id="retry", item_id="fc_retry"),
                call("detail_query", {"facts": [fact], "unknown": []}, call_id="finish"),
            )
            result = await investigate(main, "L3", {"id": "one", "question": "Check stock"}, [])
            assert result["status"] == "verified" and result["facts"] == [fact]
            assert main.active_team.registry.calls == len(fake.requests) == 3
            first, second, third = (request["input"] for request in fake.requests)
            assert second[: len(first)] == first and third[: len(second)] == second
            reasoning, query, output = second[len(first) :]
            assert reasoning["encrypted_content"] == "enc-1"
            assert query == read[-2]["item"]
            assert output["type"] == "function_call_output" and output["call_id"] == "stock"
            assert json.loads(output["output"])["lines"][0]["text"] == "items = 4"
            retry, correction = third[len(second) :]
            assert retry["type"] == "function_call" and retry["call_id"] == "retry"
            assert correction["type"] == "function_call_output" and correction["call_id"] == "retry"
            assert json.loads(correction["output"])["error"]["reason"] == "fusion.detail.protocol"

    asyncio.run(run())


def test_truncated_stream_can_correct_and_exhausted_corrections_remain_unknown(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            registry = main.active_team.registry
            (main.project / "file").write_text("value = 2", encoding="utf-8")
            fact = {"path": "file", "line": 1, "fact": "value = 2"}
            fake.script(
                cut('{"read":"'),
                call("detail_query", {"read": "file"}),
                call("detail_query", {"facts": [fact], "unknown": []}),
            )
            assert (await investigate(main, "L3", {"id": "one", "question": "Read file"}, []))[
                "status"
            ] == "verified"
            fake.script(*(say("ordinary explanation") for _ in range(8)))
            receipt = await investigate(main, "L3", {"id": "two", "question": "Read file"}, [])
            assert receipt["status"] == "unknown"
            assert len(fake.requests) == registry.calls == 11

    asyncio.run(run())


@pytest.mark.parametrize(
    "path", [".github/workflow", ".gitignore", ".witty_map.md", "Dockerfile", "source.custom"]
)
def test_plain_utf8_files_are_read_without_name_or_suffix_filters(tmp_path, path):
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("source = 42\n", encoding="utf-8")
    ledger = ReadEvidence()
    result = DetailQuery(tmp_path).execute(decode(json.dumps({"read": path})), ledger)
    assert result["lines"] == [{"line": 1, "text": "source = 42", "partial": False}]
    assert ledger.verified([{"path": path, "line": 1, "fact": "source = 42"}])


def test_text_skips_are_explicit_and_read_segments_do_not_forge_partial_lines(tmp_path):
    queries, ledger = DetailQuery(tmp_path), ReadEvidence()
    (tmp_path / "binary").write_bytes(b"text\0binary")
    (tmp_path / "legacy").write_bytes(b"\xff\xfe")
    assert queries.execute({"read": "binary"}, ledger)["skipped"] == "nul"
    assert queries.execute({"read": "legacy"}, ledger)["skipped"] == "non_utf8"
    text = "界" * (detail_query.READ_BYTES // 3 + 20) + "\nlast = 7\n"
    (tmp_path / "long").write_text(text, encoding="utf-8")
    after, fragments = None, []
    while True:
        result = queries.execute({"read": "long", **({"after": after} if after else {})}, ledger)
        assert len(json.dumps(result, ensure_ascii=False)) <= REPLY_CHARS
        fragments.extend(row["text"] for row in result["lines"] if row["line"] == 1)
        if not result["truncated"]:
            break
        assert result["after"] != after
        after = result["after"]
    assert "".join(fragments).rstrip("\n") == text.splitlines()[0]
    assert ledger.verified([{"path": "long", "line": 2, "fact": "last = 7"}])
    assert not ledger.verified([{"path": "long", "line": 1, "fact": text.splitlines()[0]}])
    (tmp_path / "empty").write_text("", encoding="utf-8")
    assert queries.execute({"read": "empty"}, ledger)["lines"] == []


def test_inventory_content_cache_and_protected_scope_are_shared_without_rescans(
    tmp_path, monkeypatch
):
    (tmp_path / "src" / "nested").mkdir(parents=True)
    (tmp_path / "secret").mkdir()
    (tmp_path / "src" / "one").write_text("needle\n", encoding="utf-8")
    target = tmp_path / "src" / "nested" / "two"
    target.write_text("needle\n", encoding="utf-8")
    (tmp_path / "secret" / "private").write_text("needle", encoding="utf-8")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "ignored").write_text("needle", encoding="utf-8")
    inventory_calls, loaded_pages = [], []
    inventory, data = detail_query.project_files, detail_query._Content.data

    def counted_inventory(*args, **kwargs):
        inventory_calls.append(1)
        return inventory(*args, **kwargs)

    def counted_data(content, stream, offset, length):
        before = set(content.pages)
        result = data(content, stream, offset, length)
        loaded_pages.extend(set(content.pages) - before)
        return result

    monkeypatch.setattr(detail_query, "project_files", counted_inventory)
    monkeypatch.setattr(detail_query._Content, "data", counted_data)
    queries, ledger = DetailQuery(tmp_path, (tmp_path / "secret",)), ReadEvidence()
    assert queries.execute({"tree": True, "under": "."}, ledger)["files"] == [
        "src/nested/two",
        "src/one",
    ]
    first = queries.execute({"search_under": "needle", "under": "src"}, ledger)
    second = queries.execute({"search_under": "needle", "under": "src/nested"}, ReadEvidence())
    assert first["covered_files"] == first["searched_files"] == 2
    assert second["covered_files"] == 1
    queries.execute({"read": "src/nested/two"}, ledger)
    assert inventory_calls == [1] and len(loaded_pages) == 2
    stamp = target.stat().st_mtime_ns
    target.write_text("changed\n", encoding="utf-8")
    os.utime(target, ns=(stamp + 1, stamp + 1))
    assert queries.execute({"search_under": "changed", "under": "src/nested"}, ledger)[
        "matches"
    ] == [{"path": "src/nested/two", "line": 1}]
    assert len(loaded_pages) == 3 and inventory_calls == [1]


def test_git_inventory_uses_tracked_and_unignored_files(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".gitignore").write_text("ignored\n", encoding="utf-8")
    for name in ("tracked", "untracked", "ignored"):
        (tmp_path / name).write_text("value", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "tracked"], check=True)
    result = DetailQuery(tmp_path).execute({"tree": True, "under": "."}, ReadEvidence())
    assert result["files"] == [".gitignore", "tracked", "untracked"]


def test_recursive_pagination_records_cumulative_coverage_and_absence(tmp_path):
    (tmp_path / "src").mkdir()
    names = [f"src/{number:04d}-{'name' * 24}" for number in range(240)]
    for name in names:
        (tmp_path / name).write_text("present", encoding="utf-8")
    queries, ledger = DetailQuery(tmp_path), ReadEvidence()
    result = queries.execute({"tree": True, "under": "src"}, ledger)
    assert result["truncated"] and result["after"] and result["uncovered_subdirs"]
    candidate = {"query_id": result["query_id"], "kind": "absent", "target": "src/missing"}
    assert ledger.verified_negative([candidate]) == []
    seen = result["files"][:]
    while result["truncated"]:
        result = queries.execute({"tree": True, "under": "src", "after": result["after"]}, ledger)
        assert len(json.dumps(result, ensure_ascii=False)) <= REPLY_CHARS
        seen.extend(result["files"])
    assert seen == names and result["covered_files"] == len(names)
    proof = ledger.verified_negative([{**candidate, "query_id": result["query_id"]}])[0]
    assert proof["complete"] and proof["scope"] == "project_file_inventory"
    assert proof["under"] == "src" and proof["skipped"] == []


def test_search_pagination_reuses_file_and_preserves_matches_and_skip_reasons(tmp_path):
    (tmp_path / "many").write_text("needle\n" * 3000, encoding="utf-8")
    (tmp_path / "nul-data").write_bytes(b"\0")
    (tmp_path / "large").write_bytes(b"x" * (2 * 1024 * 1024 + 1))
    queries, ledger = DetailQuery(tmp_path), ReadEvidence()
    result = queries.execute({"search_under": "needle", "under": "."}, ledger)
    assert result["truncated"]
    hits = result["matches"][:]
    while result["truncated"]:
        result = queries.execute(
            {"search_under": "needle", "under": ".", "after": result["after"]}, ledger
        )
        assert len(json.dumps(result, ensure_ascii=False)) <= REPLY_CHARS
        hits.extend(result["matches"])
    assert [hit["line"] for hit in hits] == list(range(1, 3001))
    record = ledger.coverage(result["query_id"])
    assert record["searched_files"] == 1 and record["covered_files"] == 3
    assert record["skipped"] == [
        {"path": "large", "reason": "too_large"},
        {"path": "nul-data", "reason": "nul"},
    ]
    absent = queries.execute({"search_under": "missing", "under": "."}, ledger)
    proof = ledger.verified_negative([{"query_id": absent["query_id"], "kind": "no_match"}])[0]
    assert proof["complete"] and proof["skipped"] == record["skipped"]
    single = queries.execute({"search": "missing", "path": "many"}, ledger)
    assert (
        ledger.verified_negative([{"query_id": single["query_id"], "kind": "no_match"}])[0]["scope"]
        == "named_file"
    )


def test_line_offsets_across_crlf_chunk_boundaries(tmp_path):
    (tmp_path / "source").write_bytes(b"x" * (detail_query.READ_BYTES - 1) + b"\r\nnext = 3\r\n")
    ledger = ReadEvidence()
    result = DetailQuery(tmp_path).execute({"read": "source", "line": 2}, ledger)
    assert result["lines"] == [{"line": 2, "text": "next = 3", "partial": False}]
    assert ledger.verified([{"path": "source", "line": 2, "fact": "next = 3"}])


def test_recursive_queries_do_not_rescan_after_building_the_inventory(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "source").write_text("value = 3", encoding="utf-8")
    queries = DetailQuery(tmp_path)
    queries.execute({"tree": True, "under": "."}, ReadEvidence())

    def unexpected_scan(*args, **kwargs):
        pytest.fail("a cached recursive query rescanned a directory")

    monkeypatch.setattr(os, "scandir", unexpected_scan)
    result = queries.execute(
        {"search_under": "value", "under": "SRC" if os.name == "nt" else "src"}, ReadEvidence()
    )
    assert result["matches"] == [{"path": "src/source", "line": 1}]


def test_unsent_inference_request_releases_its_call_reservation(tmp_path, monkeypatch):
    from core.harness.errors import WittyHarnessError

    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):

            async def unavailable(body):
                raise WittyHarnessError("harness.request.not_sent", sent="no")
                yield

            monkeypatch.setattr(main.manager, "stream", unavailable)
            receipt = await investigate(main, "L3", {"id": "one", "question": "Read source"}, [])
            assert receipt["unknown"] == ["harness.request.not_sent"]
            assert main.active_team.registry.calls == 0 and not fake.requests

    asyncio.run(run())


def test_zero_match_search_has_no_independent_file_count_limit(tmp_path):
    for index in range(520):
        (tmp_path / f"file-{index:04d}").write_text("present", encoding="utf-8")
    result = DetailQuery(tmp_path).execute(
        {"search_under": "missing", "under": "."}, ReadEvidence()
    )
    assert result["covered_files"] == result["searched_files"] == 520
    assert not result["truncated"] and not result["uncovered_subdirs"]


def test_dispatch_preserves_verified_negative_and_reuses_one_inventory(tmp_path, monkeypatch):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            registry = main.active_team.registry
            (main.project / "file").write_text("present", encoding="utf-8")
            calls, original = [], detail_query.project_files

            def inventory(*args, **kwargs):
                calls.append(1)
                return original(*args, **kwargs)

            monkeypatch.setattr(detail_query, "project_files", inventory)
            dispatch = DetailDispatch(main)
            for qid in ("one", "two"):
                fake.script(
                    call("detail_query", {"search_under": "missing", "under": "."}),
                    call(
                        "detail_query",
                        {
                            "facts": [],
                            "unknown": [],
                            "negative": [{"query_id": "q1", "kind": "no_match"}],
                        },
                    ),
                )
                result = await dispatch.run(
                    [{"id": qid, "question": "Find missing", "level": "L3", "deps": []}]
                )
                assert result["ready"] and result["receipts"][0]["negative"][0]["complete"]
            assert calls == [1]
            assert (
                await dispatch.run(
                    [{"id": "one", "question": "Find missing", "level": "L3", "deps": []}]
                )
            )["ready"]
            assert registry.calls == 4

    asyncio.run(run())


def test_single_success_does_not_hide_other_unresolved_questions(tmp_path):
    async def run():
        async with _fusion(tmp_path, active=("v3",)) as (main, fake):
            (main.project / "file").write_text("present", encoding="utf-8")

            def question(qid):
                return {"id": qid, "question": "Read file", "level": "L3", "deps": []}

            await _turn(
                main,
                fake,
                call(
                    "declare_topic",
                    {"intent": "discussion", "topic": "Evidence", "discussion": False},
                ),
                call("get_detail", {"questions": [question("gap")]}, call_id="gap"),
                call("detail_query", {"facts": [], "unknown": ["Not established"]}),
                call("get_detail", {"questions": [question("known")]}, call_id="known"),
                call("detail_query", {"read": "file"}),
                call(
                    "detail_query",
                    {"facts": [{"path": "file", "line": 1, "fact": "present"}], "unknown": []},
                ),
                say("The known item is verified; the other remains unresolved."),
            )
            result = json.loads(_output(main, "known"))
            assert not result["ready"] and result["unresolved"] == ["gap"]
            assert result["receipts"][0]["status"] == "verified"

    asyncio.run(run())
