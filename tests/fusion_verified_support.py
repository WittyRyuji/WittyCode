# --------------------------------------------------------------------------
# Info      :   Test data for work orders grounded in a real, read-only evidence file.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-12-09
# Guide     :   Run with the managed test runner.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""Test data for work orders grounded in a real, read-only evidence file."""


def detail_question(level="L3"):
    return {
        "questions": [
            {
                "id": "evidence",
                "question": "Read evidence.txt and report its first line.",
                "level": level,
                "deps": [],
            }
        ]
    }


def evidence_responses(line):
    """Replies for detail_seat: request a real read before citing its exact line."""
    return (
        {"read": "evidence.txt"},
        {"facts": [{"path": "evidence.txt", "line": 1, "fact": line}], "unknown": []},
    )


def native_constraints(prompt, goal):
    import json

    marker = "\nMatrix constraints: "
    return (
        json.loads(prompt.split(marker, 1)[1].splitlines()[0])
        if marker in prompt
        else read_constraints(goal)
    )


def read_constraints(goal):
    """An explicit read-only task; the source must have been verified by get_detail."""
    source = {"path": "evidence.txt", "line": 1}
    return {
        "tasks": [
            {
                "id": "matrix",
                "goal": goal,
                "deps": [],
                "paths": [],
                "inputs": [
                    {
                        "artifact": "evidence.txt",
                        "contract": "First line of evidence.txt",
                        "source": source,
                    }
                ],
                "outputs": [],
                "acceptance": "Report the evidence exactly.",
            }
        ],
        "complexity_detail": {
            "files": [],
            "relations": [],
            "acceptance": [
                {
                    "object": "evidence",
                    "condition": "Report the evidence exactly.",
                    "source": source,
                }
            ],
        },
    }
