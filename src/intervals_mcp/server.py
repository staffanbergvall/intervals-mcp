"""MCP server that writes interval workouts to intervals.icu.

The workouts land in the calendar, from which Zwift (Workouts -> Custom ->
Intervals.icu) and Garmin pick them up.

The server's responsibility is transport, plus the check that intervals.icu
interpreted each workout as intended. The workouts themselves are built by
the caller. The tool bodies are thin adapters — the pure halves of every
operation live in blocks.py, behind the seam the tests cross.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import BaseModel, Field

from .blocks import (
    STALE_SEARCH_PAD_DAYS,
    build_events,
    event_date,
    find_stale,
    format_check,
    is_ours,
    parsed_seconds,
    ride_settings,
    slugify,
    verify_upload,
)
from .client import IntervalsClient, IntervalsError
from .outcomes import (
    REVIEW_FIELDS,
    build_review,
    format_activity,
    format_fitness,
    format_power_curve,
    format_review,
    local_today,
    pad_window,
    resolve_window,
)

mcp = MCPServer(
    "intervals-icu",
    instructions=(
        "Writes planned cycling workouts to the intervals.icu calendar, from which "
        "Zwift and Garmin pick them up — and reads the outcomes back. Run "
        "check_connection first to get the athlete's FTP and zones, and read the "
        "icu://workout-syntax resource before writing workout descriptions. To review "
        "completed training, start with review_period; it reports numbers, the "
        "judgement is yours. "
        "ALWAYS write block names, workout names and workout descriptions in "
        "ENGLISH, even when the conversation is in another language — the calendar, "
        "Zwift and Garmin are English, and the workouts outlive the conversation "
        "that created them. Talk to the user in their language; write the workouts "
        "in English."
    ),
)

SYNTAX_PATH = Path(__file__).parent / "workout_syntax.md"


class Workout(BaseModel):
    """One planned workout. Its text is always English — see `name`."""

    date: Annotated[str, Field(description="Calendar date, ISO format YYYY-MM-DD.")]
    name: Annotated[
        str,
        Field(
            description=(
                "Workout name, e.g. 'VO2max 6x4min with 3min recovery'. ALWAYS in "
                "ENGLISH, whatever language the conversation is in — this text lands "
                "in the calendar, in Zwift and on the Garmin head unit."
            )
        ),
    ]
    description: Annotated[
        str,
        Field(
            description=(
                "The workout structure in intervals.icu syntax, one step per line "
                "with a '- ' prefix. Read the icu://workout-syntax resource before "
                "writing this. Nested repeats (Nx directly after Nx) are NOT "
                "supported and fail silently. Any free text in here — step labels, "
                "notes — is ALWAYS in ENGLISH, like the name."
            )
        ),
    ]
    duration_minutes: Annotated[
        int,
        Field(
            description=(
                "The intended length of the workout in minutes. Compared against "
                "the server's interpretation; if they differ, upload_block warns. "
                "This is the check that catches DSL mistakes."
            ),
            gt=0,
        ),
    ]
    sport: Annotated[str, Field(description="intervals.icu activity type.")] = "Ride"
    indoor: Annotated[bool, Field(description="Indoors. True for Zwift workouts.")] = True
    start_time: Annotated[str, Field(description="Start time HH:MM:SS.")] = "18:00:00"
    tags: Annotated[list[str], Field(description="Labels, e.g. ['vo2max'].")] = []


@mcp.resource("icu://workout-syntax", mime_type="text/markdown")
def workout_syntax() -> str:
    """The complete syntax for intervals.icu workout descriptions.

    Read this before writing a workout. It covers how duration, power, heart
    rate, cadence, ramps and repeats are written — and the one trap that fails
    silently.
    """
    return SYNTAX_PATH.read_text(encoding="utf-8")


@mcp.tool()
def check_connection() -> str:
    """Verifies the connection and fetches the athlete's threshold values.

    Run this before building a workout. FTP, threshold heart rate and zone
    boundaries come from the account, so intensities are computed against the
    right numbers instead of a guess.
    """
    try:
        with IntervalsClient.from_env() as client:
            athlete = client.get_athlete()
            settings = ride_settings(athlete)
    except IntervalsError as exc:
        return f"Connection failed.\n\n{exc}"

    name = athlete.get("name") or "(no name)"
    lines = [f"Connected as {name} (athlete_id={athlete.get('id')})", ""]

    if not settings:
        lines.append(
            "No cycling profile found in sportSettings — ask the user for their "
            "FTP before writing workouts in %FTP."
        )
        return "\n".join(lines)

    ftp = settings.get("ftp")
    lines.append(f"FTP:            {ftp} W" if ftp else "FTP:            missing from the account")
    if settings.get("indoor_ftp"):
        lines.append(f"Indoor FTP:     {settings['indoor_ftp']} W")
    if settings.get("lthr"):
        lines.append(f"Threshold HR:   {settings['lthr']} bpm")
    if settings.get("max_hr"):
        lines.append(f"Max HR:         {settings['max_hr']} bpm")

    zones = settings.get("power_zones") or []
    names = settings.get("power_zone_names") or []
    if zones and ftp:
        lines.append("")
        lines.append("Power zones (upper bound in % of FTP, and in watts):")
        lower = 0
        for index, upper in enumerate(zones):
            label = names[index] if index < len(names) else f"Z{index + 1}"
            if upper >= 999:
                lines.append(f"  Z{index + 1} {label:<18} {lower}%+  ({round(ftp * lower / 100)} W+)")
            else:
                lines.append(
                    f"  Z{index + 1} {label:<18} {lower}-{upper}%"
                    f"  ({round(ftp * lower / 100)}-{round(ftp * upper / 100)} W)"
                )
            lower = upper
    return "\n".join(lines)


@mcp.tool()
def upload_block(
    block_name: Annotated[
        str,
        Field(
            description=(
                "Name of the block, e.g. 'winter-block-2027'. ALWAYS in ENGLISH, "
                "whatever language the conversation is in. Becomes part of each "
                "workout's external_id and is the key for listing or deleting the "
                "block later. Uploading the same block name again UPDATES the "
                "workouts instead of duplicating them — re-run with the same name "
                "to correct a block."
            )
        ),
    ],
    workouts: Annotated[list[Workout], Field(description="The workouts to put in the calendar.")],
) -> str:
    """Puts a block of planned workouts in the intervals.icu calendar.

    From there the workouts sync to Zwift (Workouts -> Custom -> Intervals.icu)
    and Garmin.

    Write the block name, the workout names and the descriptions in ENGLISH,
    even when talking to the user in another language. The calendar, Zwift and
    Garmin are English, and these workouts outlive the conversation.

    After the upload, the server's interpretation of each workout is compared
    with the duration you stated. That catches DSL mistakes that would
    otherwise be silent — above all nested repeats, which make the workout
    shorter than intended without the server complaining. Read the warnings: a
    workout can upload without errors and still be wrong.

    Re-run with the same block_name to correct; it creates no duplicates.
    """
    if not workouts:
        return "No workouts given."

    events = build_events(block_name, workouts)
    try:
        with IntervalsClient.from_env() as client:
            created = client.create_events(events)
            # The stale search is advisory and runs after the upload has
            # already happened — a failure here must degrade to a note, never
            # report a successful upload as failed.
            try:
                stale = _find_stale_around(client, block_name, events)
                stale_error = None
            except IntervalsError as exc:
                stale, stale_error = [], exc
    except IntervalsError as exc:
        return f"Upload failed.\n\n{exc}"

    checks = verify_upload(block_name, workouts, created)
    problems = [c for c in checks if not c.ok]
    in_calendar = sum(1 for c in checks if c.found)
    header = (
        f"Block '{block_name}': {in_calendar} of {len(workouts)} workout(s) in the calendar"
        f"{f', {len(problems)} flagged' if problems else ', all clean'}."
    )
    body = "\n".join(format_check(c) for c in checks)
    footer = (
        "\nThe workouts appear in Zwift under Workouts -> Custom -> Intervals.icu. "
        "Restart Zwift if they do not show up right away."
    )
    if problems:
        footer = (
            "\nFix the flagged workouts and run upload_block again with the same "
            "block_name — it updates instead of duplicating." + footer
        )
    if stale:
        listing = "\n".join(
            f"  {event_date(e)}  {e.get('name')}  {e.get('external_id')}"
            for e in sorted(stale, key=event_date)
        )
        footer = (
            f"\nWARNING: {len(stale)} workout(s) from an earlier version of "
            f"'{block_name}' remain in the calendar and were NOT part of this "
            f"upload:\n{listing}\n"
            "Remove them with delete_block and re-run this upload, or delete "
            "them in intervals.icu." + footer
        )
    elif stale_error is not None:
        footer = (
            f"\nNote: the upload succeeded, but the calendar could not be read "
            f"back to check for leftovers from an earlier version of "
            f"'{block_name}': {stale_error}\nRun list_block to check by hand."
            + footer
        )
    return f"{header}\n\n{body}\n{footer}"


def _find_stale_around(client: IntervalsClient, block_name: str, events: list) -> list:
    """Lists the calendar around the uploaded span and returns this block's
    leftovers from an earlier, larger version. Unparsable dates skip the
    search rather than fail the upload — the upload itself already carried them."""
    try:
        dates = sorted(event_date(e) for e in events)
        search_start = (
            date.fromisoformat(dates[0]) - timedelta(days=STALE_SEARCH_PAD_DAYS)
        ).isoformat()
        search_end = (
            date.fromisoformat(dates[-1]) + timedelta(days=STALE_SEARCH_PAD_DAYS)
        ).isoformat()
    except (ValueError, IndexError):
        return []
    return find_stale(block_name, events, client.list_events(search_start, search_end))


@mcp.tool()
def list_block(
    start_date: Annotated[str, Field(description="From this date, YYYY-MM-DD.")],
    end_date: Annotated[str, Field(description="Up to and including this date, YYYY-MM-DD.")],
    block_name: Annotated[
        str | None,
        Field(description="Limit to one block. Omit to show all."),
    ] = None,
) -> str:
    """Shows workouts this server has put in the calendar during a period.

    Shows only its own workouts. Anything you added by hand, imported, or got
    from a coach is invisible here — and cannot be deleted by delete_block
    either.
    """
    try:
        with IntervalsClient.from_env() as client:
            events = client.list_events(start_date, end_date)
    except IntervalsError as exc:
        return f"Could not fetch the calendar.\n\n{exc}"

    # 'Foreign' means unstamped (CONTEXT.md) — this server's workouts in OTHER
    # blocks are neither listed nor foreign, and must be counted as their own
    # thing: delete_block CAN hit them, given their block name.
    mine = [e for e in events if is_ours(e)]
    ours = [e for e in mine if is_ours(e, block_name)] if block_name else mine
    other_blocks = len(mine) - len(ours)
    foreign = len(events) - len(mine)

    notes = []
    if other_blocks:
        notes.append(
            f"{other_blocks} workout(s) from other blocks of this server in the period"
        )
    if foreign:
        notes.append(f"{foreign} foreign event(s) in the period — untouched by this server")
    note = f" ({'; '.join(notes)}.)" if notes else ""

    if not ours:
        return (
            f"No workouts from this server"
            + (f" in block '{block_name}'" if block_name else "")
            + f" between {start_date} and {end_date}.{note}"
        )

    lines = [f"{len(ours)} workout(s) between {start_date} and {end_date}:", ""]
    for event in sorted(ours, key=lambda e: str(e.get("start_date_local"))):
        seconds = parsed_seconds(event)
        length = f"{seconds / 60:.0f} min" if seconds is not None else "unparsed"
        lines.append(
            f"  {event_date(event)}  "
            f"{str(event.get('name') or ''):<34} {length:>9}   "
            f"{event.get('external_id')}"
        )
    if note:
        lines.append(f"\n{note.strip()}")
    return "\n".join(lines)


@mcp.tool()
def delete_block(
    block_name: Annotated[str, Field(description="The block to remove.")],
    start_date: Annotated[str, Field(description="Search from this date, YYYY-MM-DD.")],
    end_date: Annotated[str, Field(description="Search up to this date, YYYY-MM-DD.")],
) -> str:
    """Removes a block from the calendar.

    Deletes only workouts this server created under the given block name.
    Workouts you added yourself, imported, or that belong to another block
    cannot be hit.
    """
    try:
        with IntervalsClient.from_env() as client:
            events = client.list_events(start_date, end_date)
            targets = [e for e in events if is_ours(e, block_name)]
            if not targets:
                return (
                    f"Found no workouts in block '{block_name}' between "
                    f"{start_date} and {end_date}. Nothing deleted."
                )
            ids = [str(e["external_id"]) for e in targets]
            deleted = client.delete_events_by_external_id(ids)
    except IntervalsError as exc:
        return f"Deletion failed.\n\n{exc}"

    listing = "\n".join(
        f"  {event_date(e)}  {e.get('name')}"
        for e in sorted(targets, key=lambda e: str(e.get("start_date_local")))
    )
    note = ""
    if deleted != len(targets):
        note = f"\n\nNote: the server reported {deleted} deleted, {len(targets)} expected."
    return f"Deleted {deleted} workout(s) from block '{block_name}':\n\n{listing}{note}"


@mcp.tool()
def export_block(
    block_name: Annotated[str, Field(description="The block to export.")],
    start_date: Annotated[str, Field(description="From this date, YYYY-MM-DD.")],
    end_date: Annotated[str, Field(description="Up to this date, YYYY-MM-DD.")],
    output_dir: Annotated[str, Field(description="Directory to save the files in. Created if needed.")],
    file_format: Annotated[
        Literal["zwo", "erg", "mrc", "fit"],
        Field(description="zwo = Zwift, erg/mrc = trainer apps, fit = Garmin."),
    ] = "zwo",
) -> str:
    """Downloads an uploaded block as workout files.

    The workouts must be in the calendar first — run upload_block before. The
    files are an alternative to the intervals.icu integration, useful when
    Zwift runs on a device where the integration is unavailable.

    .zwo files are used in Zwift by placing them under
    Documents/Zwift/Workouts/<your-zwift-id>/ and appear under Workouts -> Custom.
    """
    try:
        with IntervalsClient.from_env() as client:
            events = client.list_events(start_date, end_date)
            targets = sorted(
                (e for e in events if is_ours(e, block_name)),
                key=lambda e: str(e.get("start_date_local")),
            )
            if not targets:
                return (
                    f"Found no workouts in block '{block_name}' between {start_date} "
                    f"and {end_date}. Run upload_block first."
                )

            directory = Path(output_dir).expanduser()
            directory.mkdir(parents=True, exist_ok=True)

            written: list[str] = []
            failed: list[str] = []
            for index, event in enumerate(targets, start=1):
                day = event_date(event)
                label = f"{day} {event.get('name')}"
                event_id = event.get("id")
                if event_id is None:
                    failed.append(f"  {label}: the server response has no event id")
                    continue
                try:
                    numeric_id = int(str(event_id))
                except ValueError:
                    failed.append(f"  {label}: the event id {event_id!r} is not numeric")
                    continue
                try:
                    data = client.download_event(numeric_id, file_format)
                except IntervalsError as exc:
                    failed.append(f"  {label}: {exc}")
                    continue
                filename = f"{index:02d}-{day}-{slugify(str(event.get('name') or ''))}.{file_format}"
                try:
                    (directory / filename).write_bytes(data)
                except OSError as exc:
                    failed.append(f"  {label}: could not write the file: {exc}")
                    continue
                written.append(f"  {filename}  ({len(data)} bytes)")
    except (IntervalsError, OSError) as exc:
        return f"Export failed.\n\n{exc}"

    lines = [f"Exported {len(written)} of {len(targets)} workout(s) to {directory}:", ""]
    lines.extend(written)
    if failed:
        lines.append("\nFailed:")
        lines.extend(failed)
    return "\n".join(lines)


@mcp.tool()
def review_period(
    start_date: Annotated[
        str | None,
        Field(description="From this date, YYYY-MM-DD. Omit for the last 7 days."),
    ] = None,
    end_date: Annotated[
        str | None,
        Field(description="Up to and including this date, YYYY-MM-DD. Omit for today."),
    ] = None,
) -> str:
    """Reviews planned versus actual training in a period.

    Shows this server's planned workouts with their outcome — the paired
    activity and its server-computed compliance — flags missed workouts, and
    lists every other activity in the window: spontaneous rides and foreign
    plans count toward load all the same. Defaults to the last 7 days.

    The numbers are reported, not interpreted — the judgement about what they
    mean for the next block is yours. Use get_activity for the per-interval
    detail of one ride, get_fitness for the CTL/ATL/form trend.
    """
    try:
        with IntervalsClient.from_env() as client:
            start_date, end_date = _resolve_dates(client, start_date, end_date, days=7)
            if start_date > end_date:
                return (
                    f"start_date {start_date} is after end_date {end_date} — "
                    "nothing to review."
                )
            fetch_start, fetch_end = pad_window(start_date, end_date)
            events = client.list_events(fetch_start, fetch_end)
            activities = client.list_activities(
                fetch_start, fetch_end, fields=REVIEW_FIELDS
            )
    except IntervalsError as exc:
        return f"Could not fetch the review data.\n\n{exc}"
    except ValueError as exc:
        return f"Invalid date: {exc}. Use YYYY-MM-DD."
    return format_review(
        build_review(events, activities, start_date, end_date), start_date, end_date
    )


def _resolve_dates(
    client: IntervalsClient, start_date: str | None, end_date: str | None, days: int
) -> tuple[str, str]:
    """Fills in defaulted window ends, anchoring 'today' in the athlete's
    intervals.icu timezone — the API filters on the athlete's local dates,
    not this machine's clock. The athlete is only fetched when needed."""
    today = None
    if end_date is None:
        today = local_today(client.get_athlete().get("timezone"))
    return resolve_window(start_date, end_date, days, today=today)


@mcp.tool()
def get_activity(
    activity_id: Annotated[
        str,
        Field(
            description=(
                "The activity id, e.g. 'i12345678'. review_period lists the ids "
                "of the activities in a window."
            )
        ),
    ],
) -> str:
    """Fetches one completed activity with its intervals.

    The per-rep actuals — watts, heart rate, cadence per detected interval —
    for checking how a structured workout actually went. Run review_period
    first to find the activity id.
    """
    try:
        with IntervalsClient.from_env() as client:
            activity = client.get_activity(activity_id)
    except IntervalsError as exc:
        return f"Could not fetch the activity.\n\n{exc}"
    return format_activity(activity)


@mcp.tool()
def get_fitness(
    start_date: Annotated[
        str | None,
        Field(description="From this date, YYYY-MM-DD. Omit for the last 28 days."),
    ] = None,
    end_date: Annotated[
        str | None,
        Field(description="Up to and including this date, YYYY-MM-DD. Omit for today."),
    ] = None,
) -> str:
    """Shows the fitness trend: CTL, ATL and form (TSB) per day.

    Form is computed here as CTL − ATL — intervals.icu exposes no form field.
    Defaults to the last 28 days. The trend says whether the athlete is
    peaking or digging a hole; what to do about it is the caller's judgement.
    """
    try:
        with IntervalsClient.from_env() as client:
            start_date, end_date = _resolve_dates(client, start_date, end_date, days=28)
            if start_date > end_date:
                return (
                    f"start_date {start_date} is after end_date {end_date} — "
                    "nothing to show."
                )
            days = client.list_wellness(start_date, end_date)
    except IntervalsError as exc:
        return f"Could not fetch the wellness data.\n\n{exc}"
    except ValueError as exc:
        return f"Invalid date: {exc}. Use YYYY-MM-DD."
    return format_fitness(days, start_date, end_date)


@mcp.tool()
def get_power_curve(
    period: Annotated[
        str,
        Field(description="Curve period, e.g. '90d', '42d', '1y'."),
    ] = "90d",
    sport: Annotated[
        str,
        Field(description="intervals.icu activity type the curve is computed over."),
    ] = "Ride",
) -> str:
    """Shows the athlete's power curve — best average power per duration.

    The strength profile of a cyclist: best 5 s, 1 min, 5 min, 20 min and
    longer efforts over the period, in watts and W/kg. Downsampled to the
    classic durations; the raw curve carries one point per second.
    """
    try:
        with IntervalsClient.from_env() as client:
            response = client.get_power_curves(period, sport)
    except IntervalsError as exc:
        return f"Could not fetch the power curve.\n\n{exc}"
    curves = response.get("list") or []
    curve = curves[0] if curves else {}
    activities = response.get("activities")
    activity_count = len(activities) if isinstance(activities, list) else None
    return format_power_curve(curve, period, sport, activity_count)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
