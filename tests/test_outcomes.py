"""Tests for the analysis leg's pure logic.

What they guard is the review's honesty: the asymmetric window (stamped plan
side, complete outcome side), the anti-join for missed workouts, the pairing
join on the one contractual field, and the pass-through of compliance's
special values. Same regime as test_blocks.py — data in, data out, no network.
"""

from intervals_mcp.outcomes import (
    Review,
    ReviewedWorkout,
    activity_date,
    block_of,
    build_review,
    form,
    format_activity,
    format_compliance,
    format_fitness,
    format_power_curve,
    format_review,
    local_today,
    pad_window,
    pick_curve_points,
    resolve_window,
    window,
)

WINDOW = ("2030-01-01", "2030-01-08")


def _review(events, activities):
    return build_review(events, activities, *WINDOW)


def _event(event_id=1, external_id="mcp:test-block:001", **overrides):
    event = {
        "id": event_id,
        "external_id": external_id,
        "name": "VO2max 4x4",
        "start_date_local": "2030-01-06T18:00:00",
        "icu_training_load": 88,
    }
    event.update(overrides)
    return event


def _activity(activity_id="i100", paired_event_id=1, **overrides):
    activity = {
        "id": activity_id,
        "paired_event_id": paired_event_id,
        "name": "Morning Ride",
        "type": "VirtualRide",
        "start_date_local": "2030-01-06T18:03:12",
        "moving_time": 3600,
        "icu_training_load": 81,
        "compliance": 92.045456,
    }
    activity.update(overrides)
    return activity


# -- accessors and small helpers --------------------------------------------


def test_block_of_extracts_the_slug():
    assert block_of("mcp:winter-block:001") == "winter-block"


def test_block_of_tolerates_garbage():
    assert block_of("") == ""
    assert block_of("no-colons") == ""


def test_activity_date_truncates_to_the_day():
    assert activity_date({"start_date_local": "2030-01-06T18:03:12"}) == "2030-01-06"
    assert activity_date({}) == ""


def test_form_is_ctl_minus_atl():
    assert form({"ctl": 36.0, "atl": 38.7}) == 36.0 - 38.7


def test_form_is_none_when_either_half_is_missing():
    """A day without CTL or ATL has no form — 0.0 would be a fabricated value."""
    assert form({"ctl": 36.0}) is None
    assert form({"atl": 38.7}) is None
    assert form({}) is None


def test_window_is_inclusive_of_both_ends():
    from datetime import date

    start, end = window(7, today=date(2030, 1, 7))
    assert start == "2030-01-01"
    assert end == "2030-01-07"


def test_resolve_window_anchors_the_default_start_to_the_end_date():
    """A past end_date must yield a past window — anchoring the default start
    to today would invert the range and report an empty, legit-looking review."""
    assert resolve_window(None, "2026-03-01", 7) == ("2026-02-23", "2026-03-01")


def test_resolve_window_defaults_the_end_to_today():
    from datetime import date

    assert resolve_window(None, None, 7, today=date(2030, 1, 7)) == (
        "2030-01-01",
        "2030-01-07",
    )
    assert resolve_window("2030-01-05", None, 7, today=date(2030, 1, 7)) == (
        "2030-01-05",
        "2030-01-07",
    )


def test_resolve_window_rejects_garbage_dates():
    import pytest

    with pytest.raises(ValueError):
        resolve_window(None, "not-a-date", 7)
    with pytest.raises(ValueError):
        resolve_window("also-bad", "2030-01-07", 7)
    # Both supplied: the end must be validated too, not only the start.
    with pytest.raises(ValueError):
        resolve_window("2030-01-01", "not-a-date", 7)


def test_pad_window_widens_both_ends():
    assert pad_window("2030-01-04", "2030-01-10", days=3) == ("2030-01-01", "2030-01-13")


def test_local_today_falls_back_on_unknown_timezones():
    from datetime import date

    assert local_today("Not/AZone") == date.today()
    assert local_today(None) == date.today()
    # A real IANA zone resolves without raising.
    assert local_today("Europe/Stockholm") is not None


# -- compliance special values ----------------------------------------------


def test_compliance_percentage_is_rendered():
    assert format_compliance(92.045456) == "compliance 92%"


def test_compliance_null_means_not_computed():
    assert format_compliance(None) == "compliance not computed"


def test_compliance_negative_means_ignored():
    """< 0 is the API's own 'ignore this' marker — it must not render as -50%."""
    assert format_compliance(-50.0) == "compliance ignored"


def test_compliance_zero_is_a_real_percentage():
    """0% means unpaired-in-a-planned-week — a value, not a missing value."""
    assert format_compliance(0.0) == "compliance 0%"


# -- the review join ---------------------------------------------------------


def test_build_review_pairs_on_paired_event_id():
    review = _review([_event(event_id=7)], [_activity(paired_event_id=7)])
    assert len(review.planned) == 1
    assert not review.planned[0].missed
    assert review.planned[0].primary["id"] == "i100"
    assert review.others == []


def test_build_review_flags_the_missed_workout():
    review = _review([_event(event_id=7)], [])
    assert review.planned[0].missed


def test_build_review_ignores_foreign_events_on_the_plan_side():
    """The asymmetry, plan half: a coach's event is not the block's business."""
    review = _review([_event(external_id=None), _event(external_id="")], [])
    assert review.planned == []


def test_build_review_shows_every_activity_on_the_outcome_side():
    """The asymmetry, outcome half: the spontaneous Sunday ride and the foreign
    plan's outcome load the same legs — hiding them would mislead the PT."""
    unplanned = _activity(activity_id="i200", paired_event_id=None)
    foreign = _activity(activity_id="i300", paired_event_id=999)
    review = _review([_event(event_id=7)], [unplanned, foreign])
    assert review.planned[0].missed
    assert {a["id"] for a in review.others} == {"i200", "i300"}


def test_build_review_does_not_list_a_claimed_activity_twice():
    paired = _activity(paired_event_id=7)
    review = _review([_event(event_id=7)], [paired])
    assert review.others == []


def test_build_review_keeps_every_activity_paired_to_a_workout():
    """Both the session and a separately logged warm-up belong to the workout;
    the longest one is the primary outcome — a mechanical tie-break that stops
    a late recovery spin from being crowned as THE result (API order is
    descending by date, so the spin arrives first)."""
    spin = _activity(activity_id="i200", paired_event_id=7, moving_time=900)
    session = _activity(activity_id="i100", paired_event_id=7, moving_time=3600)
    review = _review([_event(event_id=7)], [spin, session])  # descending order
    workout = review.planned[0]
    assert workout.primary["id"] == "i100"
    assert {a["id"] for a in workout.activities} == {"i100", "i200"}
    assert review.others == []


def test_build_review_sees_a_pairing_just_outside_the_window():
    """A workout ridden a day late is DONE, not MISSED — activities are fetched
    over the padded window, and the join must use them all; only the outcome
    LISTING is window-scoped."""
    event = _event(event_id=7, start_date_local="2030-01-08T18:00:00")
    late_ride = _activity(paired_event_id=7, start_date_local="2030-01-09T06:00:00")
    review = _review([event], [late_ride])
    assert not review.planned[0].missed
    assert review.others == []  # outside the window — joined, never listed


def test_build_review_scopes_the_plan_side_to_the_window():
    """Padded fetching must not leak out-of-window workouts into the plan side."""
    outside = _event(event_id=9, start_date_local="2030-01-10T18:00:00")
    review = _review([outside], [])
    assert review.planned == []
    assert "9" in review.stamped_event_ids  # still known, for honest labeling


def test_build_review_hints_at_a_same_day_pairing_failure():
    """Pairing is never guaranteed — a missed workout with an unpaired activity
    the same day is exactly the silent-failure shape the report must surface."""
    missed_event = _event(event_id=7, start_date_local="2030-01-06T18:00:00")
    unpaired = _activity(
        activity_id="i200", paired_event_id=None, start_date_local="2030-01-06T07:00:00"
    )
    review = _review([missed_event], [unpaired])
    assert review.planned[0].same_day_unpaired


def test_build_review_no_hint_when_the_unpaired_activity_is_another_day():
    missed_event = _event(event_id=7, start_date_local="2030-01-06T18:00:00")
    unpaired = _activity(
        activity_id="i200", paired_event_id=None, start_date_local="2030-01-05T07:00:00"
    )
    review = _review([missed_event], [unpaired])
    assert not review.planned[0].same_day_unpaired


def test_build_review_sorts_the_plan_side_chronologically():
    late = _event(event_id=2, external_id="mcp:b:002", start_date_local="2030-01-08T18:00:00")
    early = _event(event_id=1, external_id="mcp:b:001", start_date_local="2030-01-06T18:00:00")
    review = _review([late, early], [])
    assert [w.event["id"] for w in review.planned] == [1, 2]


# -- rendering ---------------------------------------------------------------


def test_format_review_groups_by_block():
    events = [
        _event(event_id=1, external_id="mcp:block-a:001"),
        _event(event_id=2, external_id="mcp:block-b:001", start_date_local="2030-01-08T18:00:00"),
    ]
    text = format_review(_review(events, []), *WINDOW)
    assert "Block 'block-a':" in text
    assert "Block 'block-b':" in text


def test_format_review_reports_compliance_and_loads():
    text = format_review(
        _review([_event(event_id=7)], [_activity(paired_event_id=7)]), *WINDOW
    )
    assert "DONE" in text
    assert "compliance 92%" in text
    assert "load 81 (planned 88)" in text


def test_format_review_labels_the_outcome_side():
    unplanned = _activity(activity_id="i200", paired_event_id=None)
    foreign = _activity(
        activity_id="i300", paired_event_id=999, start_date_local="2030-01-07T09:00:00"
    )
    text = format_review(_review([], [unplanned, foreign]), *WINDOW)
    assert "unplanned" in text
    assert "executes a foreign plan" in text
    assert "No planned workouts from this server" in text


def test_format_review_labels_a_pairing_to_an_out_of_window_own_workout():
    """An activity executing this server's own workout planned outside the
    window is out of frame — calling it 'a foreign plan' would invent a coach."""
    outside_event = _event(event_id=9, start_date_local="2030-01-10T18:00:00")
    activity = _activity(paired_event_id=9, start_date_local="2030-01-07T09:00:00")
    text = format_review(_review([outside_event], [activity]), *WINDOW)
    assert "executes a planned workout outside this window" in text
    assert "executes a foreign plan" not in text


def test_format_review_marks_a_workout_executed_on_another_day():
    event = _event(event_id=7, start_date_local="2030-01-06T18:00:00")
    late = _activity(paired_event_id=7, start_date_local="2030-01-07T06:00:00")
    text = format_review(_review([event], [late]), *WINDOW)
    assert "DONE" in text
    assert "executed 2030-01-07, not the planned day" in text


def test_format_review_renders_the_pairing_failure_hint():
    review = Review(
        planned=[ReviewedWorkout(event=_event(), activities=[], same_day_unpaired=True)],
        others=[],
        stamped_event_ids={"1"},
    )
    text = format_review(review, *WINDOW)
    assert "MISSED" in text
    assert "pairing may have failed" in text


def test_format_review_keeps_interleaving_blocks_under_one_header_each():
    """Two blocks with alternating dates must not scatter into duplicate
    identically named sections — that invites double-counting."""
    events = [
        _event(event_id=1, external_id="mcp:block-a:001", start_date_local="2030-01-06T18:00:00"),
        _event(event_id=2, external_id="mcp:block-b:001", start_date_local="2030-01-07T18:00:00"),
        _event(event_id=3, external_id="mcp:block-a:002", start_date_local="2030-01-08T18:00:00"),
    ]
    text = format_review(_review(events, []), *WINDOW)
    assert text.count("Block 'block-a':") == 1
    assert text.count("Block 'block-b':") == 1


def test_a_warm_up_is_listed_under_its_workout_with_the_session_as_primary():
    """A separately logged warm-up pairs to the same stamped event as the main
    ride — the session leads the line, the warm-up follows as 'also paired',
    and nothing is mislabeled as a foreign plan."""
    warmup = _activity(
        activity_id="i101",
        paired_event_id=7,
        moving_time=900,
        start_date_local="2030-01-06T17:00:00",
    )
    main = _activity(activity_id="i100", paired_event_id=7, moving_time=3600)
    text = format_review(_review([_event(event_id=7)], [warmup, main]), *WINDOW)
    assert "activity i100" in text.splitlines()[3]  # the DONE line leads with the session
    assert "also paired:" in text
    assert "executes a foreign plan" not in text


def test_format_review_collapses_hidden_activities():
    """Strava-sourced activities come back as stubs (id, date, source only) —
    21 of them must not flood the report as blank lines. Verified live
    2026-08-06: the API answers '_note: STRAVA activities are not available'."""
    hidden = [
        {"id": str(n), "start_date_local": f"2030-01-0{n}T08:00:00", "source": "STRAVA"}
        for n in range(1, 4)
    ]
    visible = _activity(activity_id="i200", paired_event_id=None)
    text = format_review(_review([], hidden + [visible]), *WINDOW)
    assert "3 activities the API returns no details for" in text
    assert "source STRAVA" in text
    assert text.count("2030-01-0") <= 3  # header dates + the one visible line
    assert "Morning Ride" in text


def test_format_review_hidden_only_window_still_reports_the_count():
    hidden = [{"id": "1", "start_date_local": "2030-01-02T08:00:00", "source": "STRAVA"}]
    text = format_review(_review([], hidden), *WINDOW)
    assert "1 activity the API returns no details for" in text
    assert "Other activities" not in text


def test_format_activity_renders_the_interval_table():
    activity = _activity()
    activity["icu_intervals"] = [
        {
            "label": "Rep 1",
            "type": "WORK",
            "moving_time": 240,
            "average_watts": 340.2,
            "max_watts": 401,
            "average_heartrate": 172.4,
            "average_cadence": 95.1,
        },
        {"label": "Recovery", "type": "RECOVERY", "moving_time": 180},
    ]
    text = format_activity(activity)
    assert "Intervals (2):" in text
    assert "Rep 1" in text
    assert "340" in text
    assert "4:00" in text
    # Missing per-interval values render as '-', never crash or fabricate.
    assert "-" in text


def test_format_activity_without_intervals_says_so():
    text = format_activity(_activity())
    assert "No detected intervals" in text


def test_format_activity_explains_a_hidden_stub_instead_of_printing_none():
    """The /activity/{id} response is oneOf Activity/.../Hidden — a Strava stub
    must render an explanation, never '2030-01-06  None  (None, ...)'."""
    stub = {"id": "19607746188", "start_date_local": "2030-01-06T08:07:21", "source": "STRAVA"}
    text = format_activity(stub)
    assert "details unavailable" in text
    assert "STRAVA" in text
    assert "None" not in text


def test_format_activity_falls_back_when_name_or_type_is_missing():
    activity = _activity(name=None)
    text = format_activity(activity)
    assert "(no name)" in text
    assert "None" not in text.splitlines()[0].replace("(no name)", "")


# -- fitness -----------------------------------------------------------------


def test_format_fitness_computes_form_and_the_window_delta():
    days = [
        {"id": "2030-01-01", "ctl": 30.0, "atl": 25.0, "rampRate": 0.1, "ctlLoad": 60.0},
        {"id": "2030-01-02", "ctl": 31.0, "atl": 29.0, "rampRate": 0.2, "ctlLoad": 0.0},
    ]
    text = format_fitness(days, "2030-01-01", "2030-01-02")
    assert "+5.0" in text  # form on day 1
    assert "+2.0" in text  # form on day 2
    assert "CTL +1.0" in text
    assert "form -3.0" in text


def test_format_fitness_orders_days_by_date():
    days = [
        {"id": "2030-01-02", "ctl": 31.0, "atl": 29.0},
        {"id": "2030-01-01", "ctl": 30.0, "atl": 25.0},
    ]
    text = format_fitness(days, "2030-01-01", "2030-01-02")
    assert text.index("2030-01-01  ") < text.index("2030-01-02  ")


def test_format_fitness_empty_range_is_reported_not_silent():
    assert "No wellness data" in format_fitness([], "2030-01-01", "2030-01-02")


# -- power curve -------------------------------------------------------------


def test_pick_curve_points_takes_exact_durations():
    curve = {
        "secs": [1, 2, 3, 4, 5, 60, 300],
        "watts": [900, 880, 870, 860, 850, 450, 340],
        "watts_per_kg": [11.5, 11.3, 11.1, 11.0, 10.9, 5.8, 4.4],
    }
    points = pick_curve_points(curve, durations=(5, 60, 300))
    assert points == [(5, 850, 10.9), (60, 450, 5.8), (300, 340, 4.4)]


def test_pick_curve_points_falls_back_to_the_nearest_below():
    curve = {"secs": [1, 55, 290], "watts": [900, 460, 345], "watts_per_kg": []}
    points = pick_curve_points(curve, durations=(60, 300))
    assert [(s, w) for s, w, _ in points] == [(55, 460), (290, 345)]


def test_pick_curve_points_omits_durations_beyond_the_longest_effort():
    """A 40-minute ride has no 1 h point — omitting is honest, padding is not."""
    curve = {"secs": [1, 60, 2400], "watts": [900, 450, 280], "watts_per_kg": []}
    points = pick_curve_points(curve, durations=(60, 3600))
    assert [s for s, _, _ in points] == [60, 2400]


def test_pick_curve_points_collapses_duplicates():
    curve = {"secs": [1, 30], "watts": [900, 500], "watts_per_kg": []}
    points = pick_curve_points(curve, durations=(60, 120, 300))
    assert [s for s, _, _ in points] == [30]


def test_format_power_curve_renders_watts_and_wkg():
    curve = {"secs": [5, 60], "watts": [850, 450], "watts_per_kg": [10.9, 5.8]}
    text = format_power_curve(curve, "90d", "Ride", activity_count=48)
    assert "Power curve — Ride, 90d, 48 activities:" in text
    assert "850 W" in text
    assert "10.9 W/kg" in text
    assert "1 min" in text


def test_format_power_curve_empty_is_reported_not_silent():
    assert "No power curve data" in format_power_curve({}, "90d", "Ride")
