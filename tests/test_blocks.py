"""Tests for the external_id scheme, ride-profile selection, and the length check."""

from intervals_mcp.blocks import (
    UploadCheck,
    block_prefix,
    build_events,
    check_upload,
    event_date,
    external_id,
    find_nested_repeats,
    format_check,
    is_ours,
    parsed_seconds,
    ride_settings,
    slugify,
    verify_upload,
)
from intervals_mcp.server import Workout


# -- external_id ------------------------------------------------------------


def test_slugify_keeps_swedish_vowels_as_ascii():
    assert slugify("Vinterblock Åsa Ärlig Öst") == "vinterblock-asa-arlig-ost"


def test_slugify_falls_back_when_no_ascii_remains():
    assert slugify("!!!") == "block"


def test_external_id_is_zero_padded_so_sorting_is_chronological():
    ids = [external_id("winter", i) for i in (2, 10)]
    assert ids == ["mcp:winter:002", "mcp:winter:010"]
    assert sorted(ids) == ids


def test_is_ours_recognises_our_own_workouts():
    assert is_ours({"external_id": "mcp:winter:001"})
    assert is_ours({"external_id": "mcp:winter:001"}, block="winter")


def test_is_ours_rejects_foreign_workouts():
    """What protects manually added workouts from delete_block."""
    assert not is_ours({"external_id": "garmin-12345"})
    assert not is_ours({"external_id": None})
    assert not is_ours({})


def test_is_ours_scopes_to_the_right_block():
    """One block must not be able to delete another block's workouts."""
    assert not is_ours({"external_id": "mcp:summer:001"}, block="winter")


def test_block_prefix_does_not_match_blocks_sharing_a_prefix():
    """'winter' must not hit 'winter-2027'."""
    assert not is_ours({"external_id": external_id("winter-2027", 1)}, block="winter")
    assert block_prefix("winter") == "mcp:winter:"


# -- ride-profile selection -------------------------------------------------


def test_ride_settings_picks_the_cycling_profile():
    athlete = {
        "sportSettings": [
            {"types": ["Run", "Walk"], "ftp": 999},
            {"types": ["Ride", "VirtualRide"], "ftp": 315},
        ]
    }
    assert ride_settings(athlete) == {"types": ["Ride", "VirtualRide"], "ftp": 315}


def test_ride_settings_returns_none_without_a_cycling_profile():
    assert ride_settings({"sportSettings": [{"types": ["Run"]}]}) is None
    assert ride_settings({"sportSettings": []}) is None
    assert ride_settings({}) is None


def test_ride_settings_first_match_wins():
    """Regression lock: the API does not define an order when several profiles
    match, so we lock in current first-match behaviour."""
    athlete = {
        "sportSettings": [
            {"types": ["VirtualRide"], "ftp": 300},
            {"types": ["Ride"], "ftp": 315},
        ]
    }
    assert ride_settings(athlete) == {"types": ["VirtualRide"], "ftp": 300}


# -- wire-form accessors ----------------------------------------------------


def test_event_date_takes_the_date_part():
    assert event_date({"start_date_local": "2030-01-07T18:00:00"}) == "2030-01-07"


def test_event_date_is_empty_when_missing_never_the_string_none():
    assert event_date({}) == ""
    assert event_date({"start_date_local": None}) == ""


def test_parsed_seconds_reads_the_workout_doc():
    assert parsed_seconds({"workout_doc": {"duration": 3600}}) == 3600
    assert parsed_seconds({"workout_doc": {}}) is None
    assert parsed_seconds({}) is None


# -- the nesting detector ---------------------------------------------------


NESTED = """Warmup
- 15m ramp 50-75% 90rpm

Main set
3x
13x
- 30s 112% 100rpm
- 15s 55% 90rpm
"""

FLAT = """Warmup
- 15m ramp 50-75% 90rpm

Set 1 13x
- 30s 112% 100rpm
- 15s 55% 90rpm

- 3m 50% 85rpm

Set 2 13x
- 30s 112% 100rpm
- 15s 55% 90rpm
"""


def test_finds_nested_repeat():
    found = find_nested_repeats(NESTED)
    assert len(found) == 1
    lineno, outer, inner = found[0]
    assert (lineno, outer, inner) == (6, "3x", "13x")


def test_flat_workout_gives_no_hit():
    assert find_nested_repeats(FLAT) == []


def test_repeat_in_a_heading_counts_as_a_repeat():
    """'Main set 4x' is a repeat marker just like '4x'."""
    assert find_nested_repeats("Main set 4x\n8x\n- 1m 100%") != []


def test_blank_line_breaks_nesting():
    """Two Nx separated by a blank line are two standalone blocks, not nesting."""
    assert find_nested_repeats("3x\n- 1m 100%\n\n4x\n- 2m 90%") == []


def test_step_between_repeats_breaks_nesting():
    assert find_nested_repeats("3x\n- 1m 100%\n4x\n- 2m 90%") == []


# -- build_events -----------------------------------------------------------


def _workout(**overrides):
    fields = {
        "date": "2030-01-07",
        "name": "Test workout",
        "description": FLAT,
        "duration_minutes": 63,
    }
    fields.update(overrides)
    return Workout(**fields)


def test_build_events_stamps_and_shapes_the_payload():
    events = build_events("winter", [_workout(tags=["vo2max"])])
    assert events == [
        {
            "category": "WORKOUT",
            "start_date_local": "2030-01-07T18:00:00",
            "type": "Ride",
            "indoor": True,
            "name": "Test workout",
            "description": FLAT,
            "moving_time": 63 * 60,
            "external_id": "mcp:winter:001",
            "tags": ["vo2max"],
        }
    ]


def test_build_events_numbers_workouts_in_order():
    events = build_events("winter", [_workout(), _workout(date="2030-01-09")])
    assert [e["external_id"] for e in events] == ["mcp:winter:001", "mcp:winter:002"]


def test_build_events_sends_empty_tags_as_none():
    assert build_events("winter", [_workout()])[0]["tags"] is None


# -- check_upload -----------------------------------------------------------


def _event(seconds, steps=3, **extra):
    return {
        "name": "Test workout",
        "start_date_local": "2030-01-07T18:00:00",
        "external_id": "mcp:test:001",
        "workout_doc": {"duration": seconds, "steps": [{}] * steps},
        **extra,
    }


def test_correct_duration_gives_no_warnings():
    check = check_upload(_event(3795), stated_minutes=63, dsl=FLAT)
    assert check.ok
    assert check.step_count == 3
    assert check.parsed_minutes == 63.25


def test_deviating_duration_warns():
    """The nesting trap in practice: 63 min stated, 36 min parsed."""
    check = check_upload(_event(2175), stated_minutes=63, dsl=NESTED)
    assert not check.ok
    assert any("Duration mismatch" in w for w in check.warnings)
    assert any("Nested" in w for w in check.warnings)


def test_small_deviation_is_tolerated():
    """Rounding in warmups must not raise an alarm."""
    check = check_upload(_event(3660), stated_minutes=60, dsl=FLAT)
    assert check.ok


def test_unparsed_workout_warns_even_without_a_stated_duration():
    check = check_upload(_event(None, steps=0), stated_minutes=None, dsl="gibberish")
    assert not check.ok
    # The no-steps branch returns early, so its warning is by construction
    # the only one — assert structurally instead of on prose fragments.
    assert check.step_count == 0
    assert len(check.warnings) == 1


def test_zero_parsed_duration_warns_instead_of_passing_silently():
    """A workout the server parsed to 0 seconds is maximal drift, not a
    missing value — the falsy trap must not let it through the length check."""
    check = check_upload(_event(0), stated_minutes=63, dsl=FLAT)
    assert not check.ok
    assert any("Duration mismatch" in w for w in check.warnings)


def test_steps_without_total_duration_warns_instead_of_passing():
    """workout_doc with steps but no duration means the length check cannot
    run — which must be a finding, never an 'OK ... unparsed' silent pass."""
    event = _event(None, steps=3)
    del event["workout_doc"]["duration"]
    check = check_upload(event, stated_minutes=63, dsl=FLAT)
    assert not check.ok
    assert any("could not run" in w for w in check.warnings)


def test_push_errors_from_the_server_are_included():
    event = _event(3600, push_errors=["Zwift rejected the workout"])
    check = check_upload(event, stated_minutes=60, dsl=FLAT)
    assert not check.ok
    assert check.push_errors == ["Zwift rejected the workout"]


# -- verify_upload ----------------------------------------------------------


def test_verify_upload_checks_every_workout_in_order():
    workouts = [_workout(), _workout(date="2030-01-09", name="Second")]
    created = [
        {**_event(3795), "external_id": "mcp:winter:001"},
        {**_event(3795), "external_id": "mcp:winter:002", "name": "Second"},
    ]
    checks = verify_upload("winter", workouts, created)
    assert [c.external_id for c in checks] == ["mcp:winter:001", "mcp:winter:002"]
    assert all(c.ok for c in checks)


def test_verify_upload_warns_about_a_missing_event_instead_of_staying_silent():
    """A workout the server returned no event for is a finding, not a gap.

    Silence here would be exactly the failure class the length check exists to
    catch: the report would say 'all clean' while a workout is unverified.
    """
    workouts = [_workout(), _workout(date="2030-01-09", name="Dropped")]
    created = [{**_event(3795), "external_id": "mcp:winter:001"}]
    checks = verify_upload("winter", workouts, created)

    assert len(checks) == len(workouts)
    dropped = checks[1]
    assert not dropped.ok
    assert dropped.external_id == "mcp:winter:002"
    assert dropped.name == "Dropped"
    assert dropped.date == "2030-01-09"
    assert any("returned no event" in w for w in dropped.warnings)
    assert any("list_block" in w for w in dropped.warnings)


def test_verify_upload_plumbs_dsl_and_duration_into_the_check():
    """Locks that the path upload_block actually uses runs the full length
    check — a verify_upload that dropped the dsl or the stated duration would
    silently disarm both the mismatch warning and the nesting detector."""
    workouts = [_workout(description=NESTED)]
    created = [{**_event(2175), "external_id": "mcp:winter:001"}]
    checks = verify_upload("winter", workouts, created)
    assert not checks[0].ok
    assert any("Duration mismatch" in w for w in checks[0].warnings)
    assert any("Nested" in w for w in checks[0].warnings)


def test_verify_upload_ignores_foreign_events_in_the_response():
    checks = verify_upload("winter", [_workout()], [
        {**_event(3795), "external_id": "mcp:winter:001"},
        {**_event(1200), "external_id": "garmin-999"},
    ])
    assert len(checks) == 1
    assert checks[0].ok


# -- find_stale -------------------------------------------------------------


def test_find_stale_reports_leftovers_from_a_larger_earlier_upload():
    """Upsert only touches the external_ids in the request — correcting a
    block with a shorter version must surface the tail, never keep it silently."""
    from intervals_mcp.blocks import find_stale

    uploaded = [{"external_id": "mcp:winter:001"}, {"external_id": "mcp:winter:002"}]
    listed = [
        {"external_id": "mcp:winter:001"},
        {"external_id": "mcp:winter:002"},
        {"external_id": "mcp:winter:003", "name": "Leftover"},
        {"external_id": "mcp:summer:001"},
        {"external_id": None},
    ]
    stale = find_stale("winter", uploaded, listed)
    assert [e["external_id"] for e in stale] == ["mcp:winter:003"]


def test_find_stale_is_empty_when_the_upload_covers_the_block():
    from intervals_mcp.blocks import find_stale

    uploaded = [{"external_id": "mcp:winter:001"}]
    listed = [{"external_id": "mcp:winter:001"}, {"external_id": "garmin-1"}]
    assert find_stale("winter", uploaded, listed) == []


# -- format_check -----------------------------------------------------------


def test_format_check_renders_a_clean_workout():
    check = check_upload(_event(3795), stated_minutes=63, dsl=FLAT)
    text = format_check(check)
    assert text.startswith("OK  2030-01-07  Test workout")
    assert "3 steps, 63 min (stated: 63 min)" in text
    assert "WARNING" not in text


def test_format_check_marks_and_lists_warnings():
    check = check_upload(_event(2175), stated_minutes=63, dsl=NESTED)
    text = format_check(check)
    assert text.startswith("!!  ")
    assert "WARNING: " in text
    assert "Duration mismatch" in text


def test_format_check_renders_unparsed_and_server_errors():
    check = UploadCheck(
        name="Broken",
        date="2030-01-07",
        external_id="mcp:test:001",
        stated_minutes=None,
        parsed_seconds=None,
        step_count=0,
        push_errors=["Zwift rejected the workout"],
    )
    text = format_check(check)
    assert "unparsed" in text
    assert "SERVER ERROR: Zwift rejected the workout" in text


def test_format_check_renders_zero_minutes_not_unparsed():
    """'unparsed' is reserved for None — 0 is a parsed, alarming value."""
    text = format_check(check_upload(_event(0), stated_minutes=63, dsl=FLAT))
    assert "0 min" in text
    assert "unparsed" not in text
