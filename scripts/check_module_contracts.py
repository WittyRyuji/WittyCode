# --------------------------------------------------------------------------
# Info      :   Run the public module contracts with desktop assembly unavailable.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-06
# Guide     :   From the repository root, run this module in the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
from __future__ import annotations

import sys

# Select by node, not a name substring: a renamed or missing contract must fail the gate.
CASES = (
    "workspace_project::test_select_projects_and_remove_one_without_touching_its_files",
    "workspace_project::test_reordering_operates_only_on_registered_identities",
    "session_messages::test_submitted_input_does_not_drop_a_missing_attachment_or_consume_a_reused_id",
    "checkpoint_page_boundary::test_raw_pages_never_need_rendering_or_start_execution",
    "provider_stream_boundary::test_cold_api_stream_without_a_desktop_or_harness",
    "harness_tools::test_file_registry_and_regex_worker_run_with_only_the_tool_package",
    "harness_runtime::test_provider_acceptance_is_distinct_from_scheduling_and_completion",
    "harness_runtime::test_a_local_failure_never_fabricates_provider_acceptance",
    "fusion_v12_contract::test_report_text_cannot_finish_a_running_ticket_or_replace_its_formal_result",
    "connection_boundaries::test_extension_entry_points_run_without_a_desktop_memory_or_model_adapter",
    "import_destinations::test_source_preview_without_desktop_or_either_concrete_destination",
    "import_destinations::test_undo_cannot_forget_unrelated_or_subsequently_edited_notes",
    "memory_store::test_a_note_is_a_markdown_file_that_reads_back_the_same",
    "memory_store::test_what_cannot_be_a_note_is_refused_with_a_reason",
    "desktop_command_bridge::test_the_bridge_does_not_normalize_names_replace_owners_or_replay_uncertain_calls",
)


class WithoutAssembly:
    def find_spec(self, fullname, path, target=None):
        if fullname in {"desktop.assembly", "desktop.app_core", "tests.app_support"}:
            raise AssertionError(f"Public module contract depended on {fullname}")


if __name__ == "__main__":
    sys.meta_path.insert(0, WithoutAssembly())
    import pytest

    nodes = []
    for case in CASES:
        module, test = case.split("::")
        nodes.append(f"tests/test_{module}.py::{test}")
    raise SystemExit(pytest.main(["-n", "0", "-p", "no:cacheprovider", "--tb=short", "-q", *nodes]))
