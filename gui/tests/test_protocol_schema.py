"""SPEC.md §20.1's golden-file test for the JSON protocol schema.

§20.1 asks for "pytest for GUI logic + IPC contract tests against a mock engine, **and a
golden-file test for the JSON protocol schema**". The first two exist
(``test_engine_control.py``, ``test_workflows.py``, ``test_framing.py``). This is the third.

What it is for
--------------
The wire vocabulary is declared **twice** -- once in ``engine/core/ipc/protocol.cpp`` and
once in ``gui/framecapture_gui/ipc/protocol.py`` -- because the two sides are different
languages in different processes. Two declarations of one contract drift, and SPEC.md
§15.1's compatibility rule makes the drift *quiet*: an engine that renames a command
answers ``IPC_UNKNOWN_COMMAND``, and a GUI that renames an event ignores it and carries on.
Neither crashes. A feature simply stops working, in a build that passes every other test.

So the golden file is a third copy that neither side owns, and this module asserts all
three agree. A rename is then a deliberate act -- update the golden -- rather than an
accident that ships.

Why the C++ side is parsed from source rather than asked
--------------------------------------------------------
There is no ``get_protocol`` command to ask an engine what it speaks, and adding one to
serve a test would be a change to §15.1's specified command list. Parsing the declaration
tables keeps this hermetic: no build, no engine process, no GPU, so it runs in the hosted
CI tier where the C++ tests that *could* assert this do not.

The cost is that a regex can stop matching. ``scripts/pr-gates.ps1`` learned this the
expensive way and its lesson is copied here rather than relearned: **a gate whose pattern
has quietly stopped matching reports clean forever.** Every extractor below therefore
asserts it found a plausible number of entries before it compares anything, and
``test_the_extractors_still_match_the_declarations_they_read`` is the self-test that fails
if the C++ is reshaped into a form these patterns cannot see.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Final

import pytest

from framecapture_gui.ipc import framing, protocol

_REPO_ROOT: Final = Path(__file__).resolve().parents[2]
_CPP_PROTOCOL: Final = _REPO_ROOT / "engine" / "core" / "ipc" / "protocol.cpp"
_CPP_FRAMING: Final = _REPO_ROOT / "engine" / "core" / "ipc" / "framing.h"
_GOLDEN: Final = Path(__file__).parent / "golden" / "protocol_schema.json"

#: Floors for the self-test. Not the exact counts -- this file would then need editing for
#: every additive change, which SPEC.md §15.1 explicitly permits -- but low enough that a
#: pattern matching nothing, or matching one stray line, is caught.
_MIN_COMMANDS: Final = 16
_MIN_EVENTS: Final = 9
_MIN_STATES: Final = 6


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------


def _cpp_source() -> str:
    return _CPP_PROTOCOL.read_text(encoding="utf-8")


def _extract_commands(source: str) -> list[str]:
    """The wire spellings from ``kCommandNames``.

    One table in the C++, both directions, deliberately -- so there is exactly one place
    to read and no second switch to disagree with it.
    """
    return re.findall(r"\{\s*Command::\w+\s*,\s*\"([^\"]+)\"\s*\}", source)


def _extract_switch_names(source: str, enum_name: str) -> list[str]:
    """The wire spellings from a ``to_string`` switch over ``enum_name``.

    ``"unknown"`` is the default return, not a member, and is excluded: it is what the
    function says when handed a value outside the enum.
    """
    pattern = rf"case\s+{re.escape(enum_name)}::\w+\s*:\s*return\s+\"([^\"]+)\"\s*;"
    return [name for name in re.findall(pattern, source) if name != "unknown"]


def _extract_size_constant(source: str, name: str) -> int:
    """Evaluate a ``inline constexpr std::size_t <name> = <expr>;`` initialiser.

    The initialisers in ``framing.h`` are written for a reader (``std::size_t{64} * 1024``
    rather than ``65536``), so the value is computed rather than string-matched. Sums of
    products of integer literals are the whole grammar this needs and the whole grammar it
    accepts -- an initialiser that grows past that fails loudly here rather than being
    guessed at, and nothing in the expression is executed.
    """
    match = re.search(
        rf"constexpr\s+std::size_t\s+{re.escape(name)}\s*=\s*([^;]+);",
        source,
    )
    assert match is not None, (
        f"{name} was not found in {_CPP_FRAMING.name}. This extractor reads a declaration "
        f"form, so a reformat can leave it matching nothing -- which is a gate reporting "
        f"clean forever, not a passing test."
    )

    expression = re.sub(r"std::size_t\s*\{\s*(\d+)\s*\}", r"\1", match.group(1))

    total = 0
    for term in expression.split("+"):
        product = 1
        for factor in term.split("*"):
            literal = factor.strip()
            assert literal.isdigit(), (
                f"{name}'s initialiser is {match.group(1).strip()!r}, which is not a sum of "
                f"products of integer literals. Extend this extractor deliberately rather "
                f"than letting it report a wrong number."
            )
            product *= int(literal)
        total += product
    return total


# ---------------------------------------------------------------------------
# The golden
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def golden() -> dict[str, object]:
    assert _GOLDEN.exists(), (
        f"{_GOLDEN} is missing. It is the third copy of the wire contract, owned by "
        f"neither side; without it this test compares the engine against the GUI and both "
        f"can move together."
    )
    loaded: object = json.loads(_GOLDEN.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), f"{_GOLDEN.name} must hold a JSON object at the top level"
    return {str(key): value for key, value in loaded.items()}


# ---------------------------------------------------------------------------
# The self-test, first -- everything below it is worthless if this fails
# ---------------------------------------------------------------------------


def test_the_extractors_still_match_the_declarations_they_read() -> None:
    """Do the patterns still see the C++ they were written against?

    This is the check ``pr-gates.ps1 -SelfTest`` exists for, applied here. Both extractors
    match a *declaration form*: reshape ``kCommandNames`` into a different literal, or
    replace the ``to_string`` switches with a table, and the patterns match nothing, every
    comparison below trivially succeeds against an empty list, and the contract stops
    being checked without anybody finding out.
    """
    source = _cpp_source()

    commands = _extract_commands(source)
    events = _extract_switch_names(source, "Event")
    states = _extract_switch_names(source, "RecordingState")

    assert len(commands) >= _MIN_COMMANDS, (
        f"extracted {len(commands)} command spellings from {_CPP_PROTOCOL.name}, expected "
        f"at least {_MIN_COMMANDS}. The kCommandNames table has been reshaped and this "
        f"pattern no longer sees it."
    )
    assert len(events) >= _MIN_EVENTS, (
        f"extracted {len(events)} event spellings, expected at least {_MIN_EVENTS}. The "
        f"to_string(Event) switch has been reshaped."
    )
    assert len(states) >= _MIN_STATES, (
        f"extracted {len(states)} state spellings, expected at least {_MIN_STATES}. The "
        f"to_string(RecordingState) switch has been reshaped."
    )

    # Nothing may appear twice: two enumerators mapping to one wire name makes the
    # reverse lookup ambiguous, and `command_from_string` returns the first match.
    for label, extracted in (("command", commands), ("event", events), ("state", states)):
        assert len(extracted) == len(set(extracted)), f"duplicate {label} wire spelling in {extracted}"


# ---------------------------------------------------------------------------
# Three-way agreement
# ---------------------------------------------------------------------------


def test_the_engines_commands_are_the_golden_ones(golden: dict[str, object]) -> None:
    assert _extract_commands(_cpp_source()) == golden["commands"]


def test_the_guis_commands_are_the_golden_ones(golden: dict[str, object]) -> None:
    """Order matters as well as membership.

    A ``StrEnum``'s declaration order is stable and carries meaning here -- SPEC.md
    §15.1's sixteen come first, and the two added on 2026-08-03 come after, which is what
    makes the extension visible in a diff rather than scattered through the list.
    """
    assert [command.value for command in protocol.Command] == golden["commands"]


def test_the_engines_events_are_the_golden_ones(golden: dict[str, object]) -> None:
    assert _extract_switch_names(_cpp_source(), "Event") == golden["events"]


def test_the_guis_events_are_the_golden_ones(golden: dict[str, object]) -> None:
    assert [event.value for event in protocol.Event] == golden["events"]


def test_the_engines_recording_states_are_the_golden_ones(golden: dict[str, object]) -> None:
    assert _extract_switch_names(_cpp_source(), "RecordingState") == golden["recording_states"]


def test_the_gui_adds_exactly_one_state_the_engine_never_sends(golden: dict[str, object]) -> None:
    """``offline`` is the GUI's own and must not leak into the engine's set.

    SPEC.md §16.1 requires the GUI be "fully functional and honest when the engine is
    down", which needs a state no engine can report. Pinning the asymmetry in both
    directions is the point: an engine that ever sent ``offline`` would be claiming to
    have observed its own absence, and a GUI that lost it would have to render "idle"
    for a dead engine -- which invites a user to press start on a recording that may
    already be running.
    """
    gui_states = [state.value for state in protocol.RecordingState]

    engine_states = golden["recording_states"]
    gui_only = golden["gui_only_recording_states"]
    assert isinstance(engine_states, list)
    assert isinstance(gui_only, list)

    assert gui_states == [*engine_states, *gui_only]
    assert "offline" not in engine_states


# ---------------------------------------------------------------------------
# Transport
# ---------------------------------------------------------------------------


def test_the_framing_constants_agree_on_both_sides(golden: dict[str, object]) -> None:
    """A disagreement here is a hang, not an error message.

    The length prefix is how the reader sizes its buffer. If one side writes a 4-byte
    prefix and the other reads 8, the reader waits for a message that will never be
    complete and the request times out at 5 s with nothing in the log to say why.
    """
    transport = golden["transport"]
    assert isinstance(transport, dict)

    cpp = _CPP_FRAMING.read_text(encoding="utf-8")
    assert _extract_size_constant(cpp, "kLengthPrefixBytes") == transport["length_prefix_bytes"]
    assert _extract_size_constant(cpp, "kMaxMessageBytes") == transport["max_message_bytes"]

    assert transport["length_prefix_bytes"] == framing.LENGTH_PREFIX_BYTES
    assert transport["max_message_bytes"] == framing.MAX_MESSAGE_BYTES


def test_the_pipe_name_is_the_golden_shape(golden: dict[str, object]) -> None:
    transport = golden["transport"]
    assert isinstance(transport, dict)

    template = transport["pipe_path_template"]
    assert isinstance(template, str)

    session_id = "00000000-0000-0000-0000-000000000000"
    assert protocol.pipe_path_for(session_id) == template.format(session_id=session_id)


def test_the_protocol_version_is_the_golden_one(golden: dict[str, object]) -> None:
    assert golden["protocol_version"] == protocol.PROTOCOL_VERSION
    assert golden["protocol_major"] == protocol.PROTOCOL_MAJOR


def test_the_command_timeouts_are_the_golden_ones(golden: dict[str, object]) -> None:
    """§15.1's 5 s, and the two commands that legitimately take longer.

    ``recover`` is not in §15.1's sentence -- it had no caller when that was written --
    and runs the same lossless remux a clean stop performs, measured at ~3.3 s plus ~1 s
    of validate on a 1.2 GB file (BUG-046). At 5 s it times out on every recording worth
    recovering. Pinned here so the divergence from the spec text stays deliberate; it
    needs the owner's pen on §15.1.
    """
    timeouts = golden["command_timeouts_s"]
    assert isinstance(timeouts, dict)

    assert timeouts["default"] == protocol.DEFAULT_TIMEOUT_S
    for command in protocol.Command:
        expected = timeouts.get(command.value, timeouts["default"])
        assert protocol.timeout_for(command) == expected, command.value


# ---------------------------------------------------------------------------
# Compatibility rule
# ---------------------------------------------------------------------------


def test_an_unknown_event_is_ignored_rather_than_fatal() -> None:
    """SPEC.md §15.1's compatibility rule, from the reader's side.

    This is what makes the golden file a *contract* and not a freeze: a later engine may
    add events, and this build must survive one. The golden records what this build knows,
    not what may ever be sent.
    """
    assert protocol.Event.from_wire("a_command_from_a_later_engine") is None
    assert protocol.Event.from_wire("state_changed") is protocol.Event.STATE_CHANGED


def test_an_unknown_state_falls_back_to_faulted_not_idle() -> None:
    assert protocol.RecordingState.from_wire("something_new") is protocol.RecordingState.FAULTED
    assert protocol.RecordingState.from_wire("paused") is protocol.RecordingState.PAUSED
