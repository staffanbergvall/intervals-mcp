"""Pure logic: the external_id scheme, ride-profile selection, and the length
check — building the event payloads and verifying the server interpreted each
workout as intended.

No network traffic here — everything takes and returns data, so it can all be
tested without touching a calendar.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .server import Workout

PREFIX = "mcp"

# How far the parsed duration may drift from the stated one before we warn.
DURATION_TOLERANCE = 0.10

# A line like "3x", "13x" or "Main set 4x" — a repeat marker.
_REPEAT_LINE = re.compile(r"^\s*(?:.*\s)?(\d+)\s*x\s*$", re.IGNORECASE)

# Cycling types in intervals.icu sportSettings. The profile containing any of
# these carries the FTP we want to compute against.
RIDE_TYPES = {"Ride", "VirtualRide", "GravelRide", "MountainBikeRide", "TrackRide", "Cyclocross"}


def slugify(text: str) -> str:
    """Makes an identifier out of free text. Å/Ä/Ö become a/a/o, not dropped."""
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", ascii_text).strip("-").lower()
    return slug or "block"


def block_prefix(block: str) -> str:
    return f"{PREFIX}:{slugify(block)}:"


def external_id(block: str, index: int) -> str:
    """mcp:<block>:<sequence number>. Zero-padded so sorting is chronological."""
    return f"{block_prefix(block)}{index:03d}"


def is_ours(event: dict[str, Any], block: str | None = None) -> bool:
    """True only for events this server created — and only in the given block."""
    eid = str(event.get("external_id") or "")
    return eid.startswith(block_prefix(block) if block else f"{PREFIX}:")


def ride_settings(athlete: dict[str, Any]) -> dict[str, Any] | None:
    """Picks the sportSettings profile that applies to cycling.

    The first matching profile wins. The API does not define which profile is
    authoritative when several match (e.g. both Ride and VirtualRide), so this
    simply locks in first-match order.
    """
    for settings in athlete.get("sportSettings") or []:
        if RIDE_TYPES & set(settings.get("types") or []):
            return settings
    return None


# -- wire-form accessors ----------------------------------------------------
# The only place that knows how dates and parsed durations sit in an
# intervals.icu event dict.


def event_date(event: dict[str, Any]) -> str:
    """The calendar date (YYYY-MM-DD) of an event, or '' when missing."""
    return str(event.get("start_date_local") or "")[:10]


def parsed_seconds(event: dict[str, Any]) -> int | None:
    """The server-parsed workout duration of an event, in seconds."""
    doc = event.get("workout_doc") or {}
    return doc.get("duration")


def find_nested_repeats(dsl: str) -> list[tuple[int, str, str]]:
    """Finds repeat lines that directly follow another repeat line.

    intervals.icu does not support nested repeats: the outer one swallows the
    inner. "3x" followed by "13x" gives 3 rounds, not 39 — without the server
    complaining. Returns (line number, outer line, inner line).
    """
    findings: list[tuple[int, str, str]] = []
    previous: tuple[int, str] | None = None
    for lineno, raw in enumerate(dsl.splitlines(), start=1):
        line = raw.strip()
        if not line:
            previous = None
            continue
        if _REPEAT_LINE.match(line):
            if previous is not None:
                findings.append((lineno, previous[1], line))
            previous = (lineno, line)
        else:
            previous = None
    return findings


def build_events(block_name: str, workouts: "Sequence[Workout]") -> list[dict[str, Any]]:
    """Builds the event payloads for a block, stamped with the external_id scheme.

    The stamp's producer lives next to its parser (external_id/is_ours) — the
    wire form of an event is known in this module and nowhere else.
    """
    events: list[dict[str, Any]] = []
    for index, workout in enumerate(workouts, start=1):
        events.append(
            {
                "category": "WORKOUT",
                "start_date_local": f"{workout.date}T{workout.start_time}",
                "type": workout.sport,
                "indoor": workout.indoor,
                "name": workout.name,
                "description": workout.description,
                "moving_time": workout.duration_minutes * 60,
                "external_id": external_id(block_name, index),
                "tags": workout.tags or None,
            }
        )
    return events


@dataclass
class UploadCheck:
    """The result of comparing what we asked for with what the server did."""

    name: str
    date: str
    external_id: str
    stated_minutes: int | None
    parsed_seconds: int | None
    step_count: int
    found: bool = True
    push_errors: list[Any] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def parsed_minutes(self) -> float | None:
        return None if self.parsed_seconds is None else self.parsed_seconds / 60

    @property
    def ok(self) -> bool:
        return not self.warnings and not self.push_errors


def check_upload(
    event: dict[str, Any],
    stated_minutes: int | None,
    dsl: str,
) -> UploadCheck:
    """Reads the server's response and decides whether the workout came out as intended.

    The dangerous failure mode is not an HTTP error — it is a workout that is
    accepted but interpreted differently from what we meant. The parsed
    duration exposes it.
    """
    doc = event.get("workout_doc") or {}
    steps = doc.get("steps") or []

    check = UploadCheck(
        name=str(event.get("name") or ""),
        date=event_date(event),
        external_id=str(event.get("external_id") or ""),
        stated_minutes=stated_minutes,
        parsed_seconds=parsed_seconds(event),
        step_count=len(steps),
        # push_errors is on the event wire form (verified live 2026-08-06,
        # null when clean); its non-null semantics are unprobed.
        push_errors=list(event.get("push_errors") or []),
    )

    if not steps:
        check.warnings.append(
            "The server could not interpret the description into any steps — the "
            "workout lands in the calendar without structure. Check that every "
            "step starts with '- '."
        )
        return check

    for lineno, outer, inner in find_nested_repeats(dsl):
        check.warnings.append(
            f"Line {lineno}: '{inner}' directly follows '{outer}'. Nested repeats "
            f"are not supported — the outer one swallows the inner. Write the "
            f"sets out one by one instead."
        )

    # A parse with steps but no total duration means the length check cannot
    # run — which is itself a finding, never a silent pass.
    if stated_minutes and check.parsed_seconds is None:
        check.warnings.append(
            "The server parsed the steps but reported no total duration, so the "
            "length check could not run. Verify the workout length by eye in "
            "intervals.icu before riding it."
        )

    # "is not None": a workout parsed to 0 seconds is maximal drift, not a
    # missing value — it must warn, not slip through as falsy.
    if stated_minutes and check.parsed_seconds is not None:
        stated_seconds = stated_minutes * 60
        drift = abs(check.parsed_seconds - stated_seconds) / stated_seconds
        if drift > DURATION_TOLERANCE:
            check.warnings.append(
                f"Duration mismatch: you stated {stated_minutes} min, the server "
                f"parsed {check.parsed_seconds / 60:.1f} min ({drift:.0%} off). "
                f"Something in the description was not read the way you meant."
            )

    return check


def verify_upload(
    block_name: str,
    workouts: "Sequence[Workout]",
    created: list[dict[str, Any]],
) -> list[UploadCheck]:
    """Pairs the server's response with what we asked for — one check per workout.

    A workout the server returned no event for is itself a finding, never a gap
    in the report: silence on a mismatch is exactly the failure class the
    length check exists to catch.
    """
    by_external_id = {str(e.get("external_id")): e for e in created}
    checks: list[UploadCheck] = []
    for index, workout in enumerate(workouts, start=1):
        eid = external_id(block_name, index)
        event = by_external_id.get(eid)
        if event is None:
            checks.append(
                UploadCheck(
                    name=workout.name,
                    date=workout.date,
                    external_id=eid,
                    stated_minutes=workout.duration_minutes,
                    parsed_seconds=None,
                    step_count=0,
                    found=False,
                    warnings=[
                        f"The server returned no event for {eid} — the workout is "
                        "unverified and may not be in the calendar. Check with "
                        "list_block, or re-run upload_block with the same block name."
                    ],
                )
            )
            continue
        checks.append(check_upload(event, workout.duration_minutes, workout.description))
    return checks


# How far around the uploaded span upload_block searches for stale leftovers.
# Wide enough to cover a rescheduled block; a leftover further away than this
# is only caught by list_block/delete_block.
STALE_SEARCH_PAD_DAYS = 120


def find_stale(
    block_name: str,
    uploaded: "Sequence[dict[str, Any]]",
    listed: "Sequence[dict[str, Any]]",
) -> list[dict[str, Any]]:
    """Events of this block in the calendar that the latest upload did not contain.

    Upsert only touches the external_ids present in the request, so correcting
    a block with a shorter version leaves the tail of the earlier version
    planned. Those leftovers must be reported, never silently kept.
    """
    current = {str(e.get("external_id")) for e in uploaded}
    return [
        e
        for e in listed
        if is_ours(e, block_name) and str(e.get("external_id")) not in current
    ]


def format_check(check: UploadCheck) -> str:
    """Renders one check as the per-workout lines of the upload report."""
    mark = "OK  " if check.ok else "!!  "
    # "unparsed" is reserved for None — 0 seconds is a parsed (alarming) value.
    parsed = f"{check.parsed_minutes:.0f} min" if check.parsed_minutes is not None else "unparsed"
    line = (
        f"{mark}{check.date}  {check.name}\n"
        f"      {check.step_count} steps, {parsed}"
    )
    if check.stated_minutes:
        line += f" (stated: {check.stated_minutes} min)"
    for warning in check.warnings:
        line += f"\n      WARNING: {warning}"
    for error in check.push_errors:
        line += f"\n      SERVER ERROR: {error}"
    return line
