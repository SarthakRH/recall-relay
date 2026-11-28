"""Read-only tool trial mode: only the four read tools may be listed or executed (T12, no DB)."""

import json
from pathlib import Path

import pytest
from django.test import override_settings

from assistant import agent_tools as tools

READ = ["get_case_context", "search_recall_candidates", "read_evidence", "compare_identifiers"]
DRAFT = ["draft_evidence_request", "draft_application_hold", "handoff_to_reviewer"]


class Member:
    """Reviewer holds every role: the widest permission the tools can ever see."""

    def has_role(self, role):
        return True


def test_default_mode_is_unchanged_and_lists_draft_tools_for_a_reviewer():
    with override_settings(AI_TOOL_TRIAL_MODE=False):
        assert set(tools.permitted_tools(Member())) == set(READ) | set(DRAFT)


def test_trial_mode_lists_only_the_read_tools_even_for_the_widest_role():
    with override_settings(AI_TOOL_TRIAL_MODE=True):
        assert tools.permitted_tools(Member()) == [n for n in tools.TOOL_NAMES if n in READ]
        assert set(tools.permitted_tools(Member())) == set(READ)


def test_trial_mode_still_respects_role_permissions():
    class NoRoles:
        def has_role(self, role):
            return False

    with override_settings(AI_TOOL_TRIAL_MODE=True):
        assert set(tools.permitted_tools(NoRoles())) <= set(READ)


def test_an_allowed_read_parses_and_is_dispatched_to_its_read_implementation():
    with override_settings(AI_TOOL_TRIAL_MODE=True):
        args = tools.parse_arguments("get_case_context", "{}", READ)
        assert args == {} and "get_case_context" in tools.READ_TOOLS
        assert not tools.trial_mode_blocks("read_evidence")


@pytest.mark.parametrize("name", DRAFT)
def test_a_draft_tool_requested_directly_is_refused_even_if_listed_as_permitted(name):
    # The model asks for the tool by name; even a permitted list that wrongly includes it cannot execute it.
    with override_settings(AI_TOOL_TRIAL_MODE=True):
        assert tools.trial_mode_blocks(name)
        with pytest.raises(tools.ToolRejected) as rejected:
            tools.parse_arguments(name, json.dumps({}), READ + DRAFT)
        assert rejected.value.code == "tool_not_permitted"


@pytest.mark.parametrize("name", DRAFT)
def test_the_same_draft_tool_is_not_blocked_outside_trial_mode(name):
    with override_settings(AI_TOOL_TRIAL_MODE=False):
        assert not tools.trial_mode_blocks(name)


def _trial_mode_from_env(value):
    """Evaluate the real settings module in a fresh interpreter with the given env value."""
    import os
    import subprocess
    import sys

    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings"}
    if value is None:
        env.pop("AI_TOOL_TRIAL_MODE", None)
    else:
        env["AI_TOOL_TRIAL_MODE"] = value
    code = "from django.conf import settings; print(settings.AI_TOOL_TRIAL_MODE)"
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip() == "True"


@pytest.mark.parametrize("value", [None, "", "0", "false", "False", "no", " OFF "])
def test_only_missing_or_explicit_false_values_leave_trial_mode_off(value):
    assert _trial_mode_from_env(value) is False


@pytest.mark.parametrize("value", ["true", "1", "yes", "banana", "{}", "[]", "null", "enabled"])
def test_any_other_or_invalid_value_turns_trial_mode_on(value):
    assert _trial_mode_from_env(value) is True


def test_the_read_ceiling_is_a_code_constant_without_draft_tools():
    assert tools.TRIAL_READ_TOOLS == frozenset(READ)
    assert not set(tools.TRIAL_READ_TOOLS) & set(tools.WRITE_TOOLS)
    assert set(tools.TRIAL_READ_TOOLS) == set(tools.READ_TOOLS)
