"""Pure logic for the analysis leg: pairing planned workouts with their
outcomes, the anti-join for missed workouts, form (TSB), and power-curve
downsampling.

The read twin of blocks.py. No network traffic here — everything takes and
returns data. The wire form of an intervals.icu *activity* is known in this
module and nowhere else; the event wire form stays in blocks.py, whose
accessors are reused.

The review window is asymmetric by design (ADR-0003): the plan side is
stamp-scoped, the outcome side shows every Activity. Judgement stays with the
caller — this module joins, subtracts and filters, it never interprets.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .blocks import event_date, is_ours

# The activity fields review_period asks the API for. The full objects carry
# 183 fields; trimming server-side is the token economy of the analysis leg.
REVIEW_FIELDS = (
    "id",
    "start_date_local",
    "name",
    "type",
    "moving_time",
    "distance",
    "icu_training_load",
    "compliance",
    "paired_event_id",
    "source",
)

# The durations get_power_curve reports. The raw curve carries one point per
# second; a PT conversation needs the classic landmarks, not all of them.
CANONICAL_DURATIONS = (5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600)

# How far beyond the review window events and activities are fetched, so a
# workout executed a little early or late is still seen as paired instead of
# reported MISSED. Pairings further out than this stay invisible.
PAIRING_PAD_DAYS = 3


def window(days: int, today: date | None = None) -> tuple[str, str]:
    """The last `days` days ending today, as an inclusive ISO date pair."""
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    return start.isoformat(), end.isoformat()


def resolve_window(
    start_date: str | None,
    end_date: str | None,
    days: int,
    today: date | None = None,
) -> tuple[str, str]:
    """Fills in missing window ends.

    The default start anchors to the END of the window, never to today — a
    past end_date must yield a past window, not an inverted one. Raises
    ValueError on a non-ISO date, for the adapter to report.
    """
    end = end_date or (today or date.today()).isoformat()
    end_day = date.fromisoformat(end)  # validates a caller-supplied end
    start = start_date or (end_day - timedelta(days=days - 1)).isoformat()
    date.fromisoformat(start)  # ... and a caller-supplied start
    return start, end


def pad_window(
    start_date: str, end_date: str, days: int = PAIRING_PAD_DAYS
) -> tuple[str, str]:
    """The fetch window: the review window widened by the pairing pad."""
    return (
        (date.fromisoformat(start_date) - timedelta(days=days)).isoformat(),
        (date.fromisoformat(end_date) + timedelta(days=days)).isoformat(),
    )


def local_today(timezone_name: Any) -> date:
    """Today in the athlete's intervals.icu timezone.

    The API filters oldest/newest against the athlete's local dates, so the
    default window must anchor there, not at the machine's clock. Falls back
    to the machine-local date when the name is missing or unknown.
    """
    if timezone_name:
        try:
            return datetime.now(ZoneInfo(str(timezone_name))).date()
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return date.today()


# -- activity wire-form accessors -------------------------------------------


def activity_date(activity: dict[str, Any]) -> str:
    """The calendar date (YYYY-MM-DD) of an activity, or '' when missing."""
    return str(activity.get("start_date_local") or "")[:10]


def block_of(external_id: str) -> str:
    """The block slug inside a stamp: 'mcp:winter-block:001' -> 'winter-block'."""
    parts = str(external_id).split(":")
    return parts[1] if len(parts) >= 3 else ""


def form(day: dict[str, Any]) -> float | None:
    """Form (TSB) = CTL − ATL. Computed here — the API has no form field."""
    ctl, atl = day.get("ctl"), day.get("atl")
    if ctl is None or atl is None:
        return None
    return ctl - atl


def is_hidden(activity: dict[str, Any]) -> bool:
    """True for the API's stub form of an activity — no type, no name, no data.

    Strava-sourced activities come back like this (Strava's API terms):
    id, date and source only, with a note that details are unavailable.
    """
    return not activity.get("type") and not activity.get("name")


def format_compliance(value: float | None) -> str:
    """Renders the server-computed compliance, passing its special values
    through untouched: null = not computed, negative = ignore."""
    if value is None:
        return "compliance not computed"
    if value < 0:
        return "compliance ignored"
    return f"compliance {value:.0f}%"


# -- the review -------------------------------------------------------------


@dataclass
class ReviewedWorkout:
    """One stamped workout in the window, with every Activity paired to it."""

    event: dict[str, Any]
    activities: list[dict[str, Any]]
    same_day_unpaired: bool = False

    @property
    def missed(self) -> bool:
        return not self.activities

    @property
    def primary(self) -> dict[str, Any] | None:
        """The longest paired Activity — the session itself rather than a
        separately logged warm-up. A mechanical tie-break, not a judgement."""
        if not self.activities:
            return None
        return max(self.activities, key=lambda a: a.get("moving_time") or 0)


@dataclass
class Review:
    """The asymmetric picture: stamped plan on one side, every Activity on the other."""

    planned: list[ReviewedWorkout]
    others: list[dict[str, Any]]
    stamped_event_ids: set[str]


def build_review(
    events: list[dict[str, Any]],
    activities: list[dict[str, Any]],
    start_date: str,
    end_date: str,
) -> Review:
    """Joins the plan side with the outcome side for the review window.

    `events` and `activities` should be fetched over the padded window
    (pad_window) so pairings that spill a few days over the edge are seen;
    start_date..end_date then decides membership: the plan side lists stamped
    events inside the window, the outcome side lists in-window activities.

    The join key is activity.paired_event_id — the one pairing field present in
    both the published schema and live responses (event.paired_activity_id is
    observed live but non-contractual, see ADR-0003). Every activity paired to
    a workout is kept, and the longest becomes the primary outcome. Missed
    workouts fall out of the anti-join; a missed workout with an unpaired
    activity on the same day is flagged as a possible pairing failure —
    pairing is never guaranteed.
    """
    stamped_all = sorted(
        (e for e in events if is_ours(e)),
        key=lambda e: str(e.get("start_date_local")),
    )
    in_window = [e for e in stamped_all if start_date <= event_date(e) <= end_date]

    paired_by_event: dict[str, list[dict[str, Any]]] = {}
    for activity in activities:
        pid = activity.get("paired_event_id")
        if pid is not None:
            paired_by_event.setdefault(str(pid), []).append(activity)

    planned = [
        ReviewedWorkout(event, paired_by_event.get(str(event.get("id")), []))
        for event in in_window
    ]

    claimed = {str(a.get("id")) for w in planned for a in w.activities}
    others = sorted(
        (
            a
            for a in activities
            if str(a.get("id")) not in claimed
            and start_date <= activity_date(a) <= end_date
        ),
        key=activity_date,
    )

    unpaired_dates = {
        activity_date(a) for a in others if a.get("paired_event_id") is None
    }
    for reviewed in planned:
        if reviewed.missed and event_date(reviewed.event) in unpaired_dates:
            reviewed.same_day_unpaired = True

    return Review(
        planned=planned,
        others=others,
        stamped_event_ids={str(e.get("id")) for e in stamped_all},
    )


def _fmt_secs(seconds: Any) -> str:
    if seconds is None:
        return "?"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _num(value: Any) -> str:
    return "-" if value is None else str(round(value))


def _dec(value: Any, signed: bool = False) -> str:
    if value is None:
        return "-"
    return f"{value:+.1f}" if signed else f"{value:.1f}"


def _outcome_parts(event: dict[str, Any], activity: dict[str, Any]) -> list[str]:
    parts = [format_compliance(activity.get("compliance"))]
    load = activity.get("icu_training_load")
    if load is not None:
        planned_load = event.get("icu_training_load")
        suffix = f" (planned {planned_load})" if planned_load is not None else ""
        parts.append(f"load {load}{suffix}")
    parts.append(f"activity {activity.get('id')}")
    return parts


def format_reviewed(reviewed: ReviewedWorkout) -> str:
    """Renders one planned workout with its outcome, as lines of the review."""
    event = reviewed.event
    name = str(event.get("name") or "")
    if reviewed.missed:
        line = f"  MISSED  {event_date(event)}  {name:<30} no paired activity"
        if reviewed.same_day_unpaired:
            line += (
                "\n          (an unpaired activity exists the same day — pairing may "
                "have failed; pair manually in intervals.icu if that was this workout)"
            )
        return line
    primary = reviewed.primary or {}
    line = (
        f"  DONE    {event_date(event)}  {name:<30} "
        + "  ".join(_outcome_parts(event, primary))
    )
    if activity_date(primary) != event_date(event):
        line += f"\n          (executed {activity_date(primary)}, not the planned day)"
    for extra in reviewed.activities:
        if extra is primary:
            continue
        line += (
            f"\n          also paired: {activity_date(extra)}  "
            + "  ".join(_outcome_parts(event, extra))
        )
    return line


def format_other(activity: dict[str, Any], stamped_event_ids: set[str]) -> str:
    """Renders one activity outside the plan. Unplanned rides and foreign plans
    are shown because they load the same legs (ADR-0003)."""
    pid = activity.get("paired_event_id")
    if pid is None:
        label = "unplanned"
    elif str(pid) in stamped_event_ids:
        # Paired to one of this server's own workouts that lies outside the
        # review window — not foreign, just out of frame.
        label = "executes a planned workout outside this window"
    else:
        label = "executes a foreign plan"
    load = activity.get("icu_training_load")
    load_part = f"load {load}  " if load is not None else ""
    return (
        f"  {activity_date(activity)}  {str(activity.get('name') or ''):<30} "
        f"{str(activity.get('type') or ''):<12} {_fmt_secs(activity.get('moving_time')):>8}  "
        f"{load_part}{label}  ({activity.get('id')})"
    )


def format_review(review: Review, start_date: str, end_date: str) -> str:
    """Renders the whole review, plan side grouped per block."""
    done = sum(1 for w in review.planned if not w.missed)
    lines = [
        f"Review {start_date}..{end_date}: "
        f"{done} of {len(review.planned)} planned workout(s) executed, "
        f"{len(review.others)} other activit{'y' if len(review.others) == 1 else 'ies'} "
        "in the window."
    ]
    if not review.planned:
        lines.append("")
        lines.append("No planned workouts from this server in the window.")
    # Group per block, not per contiguous run — two blocks with interleaving
    # dates must not produce duplicate headers. Blocks appear in order of
    # first workout; within a block the chronological order is preserved.
    by_block: dict[str, list[ReviewedWorkout]] = {}
    for reviewed in review.planned:
        block = block_of(str(reviewed.event.get("external_id") or ""))
        by_block.setdefault(block, []).append(reviewed)
    for block, workouts in by_block.items():
        lines.append("")
        lines.append(f"Block '{block}':")
        for reviewed in workouts:
            lines.append(format_reviewed(reviewed))
    visible = [a for a in review.others if not is_hidden(a)]
    hidden = [a for a in review.others if is_hidden(a)]
    if visible:
        lines.append("")
        lines.append("Other activities (they count toward load all the same):")
        for activity in visible:
            lines.append(format_other(activity, review.stamped_event_ids))
    if hidden:
        sources = sorted({str(a.get("source") or "unknown") for a in hidden})
        lines.append("")
        lines.append(
            f"(+ {len(hidden)} activit{'y' if len(hidden) == 1 else 'ies'} the API "
            f"returns no details for — source {', '.join(sources)}. Strava-sourced "
            "activities are hidden by Strava's API terms.)"
        )
    return "\n".join(lines)


# -- one activity in detail -------------------------------------------------


def format_activity(activity: dict[str, Any]) -> str:
    """Renders one activity with its intervals — the per-rep actuals."""
    if is_hidden(activity):
        source = activity.get("source") or "unknown"
        return (
            f"{activity_date(activity)}  activity {activity.get('id')}: details "
            f"unavailable — source {source} publishes no data via the API. "
            "(Strava-sourced activities are hidden by Strava's API terms.)"
        )
    lines = [
        f"{activity_date(activity)}  {str(activity.get('name') or '(no name)')}  "
        f"({str(activity.get('type') or '?')}, {activity.get('id')})"
    ]

    facts: list[str] = []
    if activity.get("moving_time") is not None:
        facts.append(f"{_fmt_secs(activity['moving_time'])} moving")
    if activity.get("distance"):
        facts.append(f"{activity['distance'] / 1000:.1f} km")
    if facts:
        lines.append("  " + ", ".join(facts))

    metrics: list[str] = []

    def add(label: str, value: Any, unit: str = "") -> None:
        if value is not None:
            if isinstance(value, float):
                value = round(value, 1)
            metrics.append(f"{label} {value}{unit}")

    add("load", activity.get("icu_training_load"))
    add("intensity", activity.get("icu_intensity"))
    add("NP", activity.get("icu_weighted_avg_watts"), " W")
    add("avg", activity.get("icu_average_watts"), " W")
    add("avg HR", activity.get("average_heartrate"), " bpm")
    add("decoupling", activity.get("decoupling"), "%")
    if activity.get("compliance") is not None:
        metrics.append(format_compliance(activity.get("compliance")))
    if metrics:
        lines.append("  " + ", ".join(metrics))

    context: list[str] = []
    for key, label in (("icu_ftp", "FTP at ride time"), ("icu_ctl", "CTL"), ("icu_atl", "ATL")):
        value = activity.get(key)
        if value is not None:
            if isinstance(value, float):
                value = round(value, 1)
            unit = " W" if key == "icu_ftp" else ""
            context.append(f"{label} {value}{unit}")
    if context:
        lines.append("  " + ", ".join(context))

    intervals = activity.get("icu_intervals") or []
    lines.append("")
    if not intervals:
        lines.append("No detected intervals on this activity.")
        return "\n".join(lines)

    lines.append(f"Intervals ({len(intervals)}):")
    lines.append("   #  label            type      time     avg W  max W  avg HR  cadence")
    for index, interval in enumerate(intervals, start=1):
        lines.append(
            f"  {index:>2}  {str(interval.get('label') or ''):<15}  "
            f"{str(interval.get('type') or ''):<8}  "
            f"{_fmt_secs(interval.get('moving_time')):>7}  "
            f"{_num(interval.get('average_watts')):>5}  "
            f"{_num(interval.get('max_watts')):>5}  "
            f"{_num(interval.get('average_heartrate')):>6}  "
            f"{_num(interval.get('average_cadence')):>7}"
        )
    return "\n".join(lines)


# -- fitness ----------------------------------------------------------------


def format_fitness(days: list[dict[str, Any]], start_date: str, end_date: str) -> str:
    """Renders the wellness range with client-computed form."""
    if not days:
        return f"No wellness data between {start_date} and {end_date}."
    ordered = sorted(days, key=lambda d: str(d.get("id")))
    lines = [
        f"Fitness {start_date}..{end_date} — form (TSB) = CTL - ATL, "
        "computed here; the API has no form field.",
        "",
        "  date          CTL     ATL    form    ramp  day load",
    ]
    for day in ordered:
        lines.append(
            f"  {day.get('id')}  {_dec(day.get('ctl')):>6}  {_dec(day.get('atl')):>6}  "
            f"{_dec(form(day), signed=True):>6}  {_dec(day.get('rampRate'), signed=True):>6}  "
            f"{_dec(day.get('ctlLoad')):>8}"
        )
    valued = [d for d in ordered if form(d) is not None]
    if len(valued) >= 2:
        first, last = valued[0], valued[-1]
        lines.append("")
        lines.append(
            "Change over the window: "
            f"CTL {last['ctl'] - first['ctl']:+.1f}, "
            f"ATL {last['atl'] - first['atl']:+.1f}, "
            f"form {(form(last) or 0) - (form(first) or 0):+.1f}"
        )
    return "\n".join(lines)


# -- power curve ------------------------------------------------------------


def pick_curve_points(
    curve: dict[str, Any], durations: tuple[int, ...] = CANONICAL_DURATIONS
) -> list[tuple[int, Any, Any]]:
    """Downsamples a power curve to the canonical durations.

    For each target the longest available duration not exceeding it is picked;
    targets beyond the longest effort fall away, duplicates collapse.
    """
    secs = curve.get("secs") or []
    watts = curve.get("watts") or []
    wkg = curve.get("watts_per_kg") or []
    points: list[tuple[int, Any, Any]] = []
    seen: set[int] = set()
    for target in durations:
        best: int | None = None
        for index, sec in enumerate(secs):
            if sec > target:
                break
            best = index
        if best is None or secs[best] in seen:
            continue
        seen.add(secs[best])
        points.append(
            (
                secs[best],
                watts[best] if best < len(watts) else None,
                wkg[best] if best < len(wkg) else None,
            )
        )
    return points


def _fmt_duration_label(seconds: int) -> str:
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds / 60:g} min"
    return f"{seconds / 3600:g} h"


def format_power_curve(
    curve: dict[str, Any], period: str, sport: str, activity_count: int | None = None
) -> str:
    """Renders the athlete-level power curve at the canonical durations."""
    points = pick_curve_points(curve)
    if not points:
        return f"No power curve data for {sport} over {period}."
    counted = f", {activity_count} activities" if activity_count is not None else ""
    lines = [f"Power curve — {sport}, {period}{counted}:", ""]
    for seconds, watts, wkg in points:
        line = f"  {_fmt_duration_label(seconds):>7}  {_num(watts):>5} W"
        if wkg is not None:
            line += f"  {wkg:.1f} W/kg"
        lines.append(line)
    lines.append("")
    lines.append("Durations beyond the longest effort in the period are omitted.")
    return "\n".join(lines)
