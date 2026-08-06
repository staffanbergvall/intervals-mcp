"""Tests for the tool bodies in server.py — the adapter seam itself.

The pure halves are covered by test_blocks/test_outcomes and the client by
test_client; these tests cross the tool bodies the way an MCP client does,
with the real IntervalsClient behind httpx.MockTransport. Only from_env is
substituted — the factory, not the transport machinery.
"""

import httpx
import pytest

import intervals_mcp.server as server
from intervals_mcp.client import IntervalsClient
from intervals_mcp.server import Workout


@pytest.fixture
def route(monkeypatch):
    """Routes tool-body API calls into a handler; returns the seen-requests list."""
    seen: list[httpx.Request] = []
    handlers: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for prefix, respond in handlers.items():
            if request.url.path.startswith(prefix):
                return respond(request)
        return httpx.Response(200, json=[])

    def install(mapping: dict) -> list[httpx.Request]:
        handlers.update(mapping)
        client = IntervalsClient("k", "42", transport=httpx.MockTransport(handler))
        monkeypatch.setattr(
            server.IntervalsClient, "from_env", classmethod(lambda cls, **kw: client)
        )
        return seen

    return install


def test_english_is_required_on_every_surface_the_caller_reads():
    """Workout text is always English (docs/design.md) — and since the caller
    writes the workouts, the requirement only exists where the caller reads it.
    Dropping it from any of these surfaces silently loses the rule."""
    assert "ENGLISH" in server.mcp.instructions
    assert "ENGLISH" in Workout.model_fields["name"].description
    assert "ENGLISH" in Workout.model_fields["description"].description
    assert "ENGLISH" in server.upload_block.__doc__
    syntax = server.SYNTAX_PATH.read_text(encoding="utf-8")
    assert "in English" in syntax


def _workout(**overrides):
    values = {
        "date": "2030-01-06",
        "name": "VO2max 4x4",
        "description": "- 4x\n- 4m 110%\n- 3m 50%",
        "duration_minutes": 60,
    }
    values.update(overrides)
    return Workout(**values)


def _created_event(external_id, seconds=3600, **extra):
    return {
        "id": 1,
        "external_id": external_id,
        "name": "VO2max 4x4",
        "start_date_local": "2030-01-06T18:00:00",
        "workout_doc": {"duration": seconds, "steps": [{}] * 3},
        **extra,
    }


# -- upload_block ------------------------------------------------------------


def test_upload_block_warns_about_stale_leftovers_from_a_larger_upload(route):
    """Correcting a block with fewer workouts must surface the tail of the
    earlier version — upsert leaves it in the calendar, and 'all clean'
    without the warning sends the athlete out riding deleted plans."""
    route(
        {
            "/api/v1/athlete/42/events/bulk": lambda r: httpx.Response(
                200, json=[_created_event("mcp:winter:001")]
            ),
            "/api/v1/athlete/42/events": lambda r: httpx.Response(
                200,
                json=[
                    _created_event("mcp:winter:001"),
                    {
                        "id": 2,
                        "external_id": "mcp:winter:002",
                        "name": "Old workout",
                        "start_date_local": "2030-01-08T18:00:00",
                    },
                ],
            ),
        }
    )
    text = server.upload_block("winter", [_workout()])
    assert "1 of 1 workout(s) in the calendar" in text
    assert "WARNING: 1 workout(s) from an earlier version of 'winter'" in text
    assert "mcp:winter:002" in text
    assert "delete_block" in text


def test_upload_block_header_counts_matched_workouts_not_response_entries(route):
    """The headline must come from the same set as the checks below it — a
    response with a stray extra entry must not read '2 of 1, all clean'."""
    route(
        {
            "/api/v1/athlete/42/events/bulk": lambda r: httpx.Response(
                200,
                json=[
                    _created_event("mcp:winter:001"),
                    _created_event("garmin-999"),
                ],
            ),
        }
    )
    text = server.upload_block("winter", [_workout()])
    assert "1 of 1 workout(s) in the calendar" in text


def test_upload_block_reports_a_successful_upload_when_the_stale_check_fails(route):
    """The stale search runs after the workouts are already created — a failure
    there must degrade to a note, never turn a successful upload into
    'Upload failed' and discard the verification report."""
    route(
        {
            "/api/v1/athlete/42/events/bulk": lambda r: httpx.Response(
                200, json=[_created_event("mcp:winter:001")]
            ),
            "/api/v1/athlete/42/events": lambda r: httpx.Response(500, text="boom"),
        }
    )
    text = server.upload_block("winter", [_workout()])
    assert "Upload failed" not in text
    assert "1 of 1 workout(s) in the calendar" in text
    assert "the upload succeeded" in text
    assert "list_block" in text


def test_upload_block_counts_a_missing_event_as_not_in_the_calendar(route):
    route(
        {
            "/api/v1/athlete/42/events/bulk": lambda r: httpx.Response(200, json=[]),
        }
    )
    text = server.upload_block("winter", [_workout()])
    assert "0 of 1 workout(s) in the calendar" in text
    assert "returned no event" in text


# -- list_block --------------------------------------------------------------


def test_list_block_counts_other_blocks_separately_from_foreign(route):
    """This server's other blocks are not 'foreign' — foreign means unstamped
    (CONTEXT.md), and delete_block CAN hit other blocks given their name."""
    route(
        {
            "/api/v1/athlete/42/events": lambda r: httpx.Response(
                200,
                json=[
                    _created_event("mcp:winter:001"),
                    _created_event("mcp:summer:001"),
                    {"id": 9, "name": "Coach ride", "start_date_local": "2030-01-07T10:00:00"},
                ],
            ),
        }
    )
    text = server.list_block("2030-01-01", "2030-01-08", block_name="winter")
    assert "1 workout(s)" in text
    assert "1 workout(s) from other blocks of this server" in text
    assert "1 foreign event(s)" in text
    assert "untouched by this server" in text


# -- export_block ------------------------------------------------------------


def test_export_block_writes_files_and_reports_a_non_numeric_event_id(route, tmp_path):
    """The int() cast must not let ValueError escape past the except clauses —
    a bad id is a per-file failure line, and the good file is still written."""
    route(
        {
            "/api/v1/athlete/42/events/1/download.zwo": lambda r: httpx.Response(
                200, content=b"<workout/>"
            ),
            "/api/v1/athlete/42/events": lambda r: httpx.Response(
                200,
                json=[
                    _created_event("mcp:winter:001"),
                    {
                        "id": "not-numeric",
                        "external_id": "mcp:winter:002",
                        "name": "Broken id",
                        "start_date_local": "2030-01-07T18:00:00",
                    },
                ],
            ),
        }
    )
    text = server.export_block(
        "winter", "2030-01-01", "2030-01-08", output_dir=str(tmp_path)
    )
    assert "Exported 1 of 2" in text
    assert "is not numeric" in text
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].read_bytes() == b"<workout/>"


# -- review_period / get_fitness window handling ------------------------------


def test_review_period_anchors_a_defaulted_start_to_the_given_end(route):
    seen = route({})
    text = server.review_period(end_date="2026-03-01")
    assert "Review 2026-02-23..2026-03-01" in text
    events_call = next(r for r in seen if r.url.path.endswith("/events"))
    # The fetch window is padded by the pairing pad (3 days) on both sides.
    assert events_call.url.params["oldest"] == "2026-02-20"
    assert events_call.url.params["newest"] == "2026-03-04"


def test_review_period_rejects_an_inverted_window(route):
    route({})
    text = server.review_period(start_date="2030-01-08", end_date="2030-01-01")
    assert "after end_date" in text
    assert "Review" not in text


def test_review_period_reports_garbage_dates_instead_of_crashing(route):
    route({})
    text = server.review_period(start_date="next tuesday", end_date="2030-01-08")
    assert "Invalid date" in text


def test_get_fitness_rejects_a_garbage_end_date(route):
    """A bad end_date must be reported, not passed to the API — where a benign
    response renders 'No wellness data between 2030-01-01 and not-a-date.'"""
    seen = route({})
    text = server.get_fitness(start_date="2030-01-01", end_date="not-a-date")
    assert "Invalid date" in text
    assert not any("/wellness" in r.url.path for r in seen)


def test_review_period_uses_the_athlete_timezone_for_the_default_window(route):
    """When end_date is omitted, 'today' comes from the athlete's intervals.icu
    timezone, not the machine clock — the athlete is fetched for exactly that."""
    seen = route(
        {
            "/api/v1/athlete/42/activities": lambda r: httpx.Response(200, json=[]),
        }
    )
    server.review_period()
    assert any(r.url.path == "/api/v1/athlete/42" for r in seen)


def test_get_fitness_defaults_to_a_28_day_window_ending_at_the_given_end(route):
    seen = route({})
    text = server.get_fitness(end_date="2026-03-01")
    assert "2026-02-02" in text and "2026-03-01" in text
    wellness_call = next(r for r in seen if "/wellness" in r.url.path)
    assert wellness_call.url.params["oldest"] == "2026-02-02"
    assert wellness_call.url.params["newest"] == "2026-03-01"
    # end_date supplied -> no athlete fetch needed for the default.
    assert not any(r.url.path == "/api/v1/athlete/42" for r in seen)


# -- error seam ---------------------------------------------------------------


def test_check_connection_reports_a_text_body_as_a_failure(route):
    """A challenge page must surface as the curated failure message, never as
    a raw AttributeError out of the tool body."""
    route(
        {
            "/api/v1/athlete/42": lambda r: httpx.Response(
                200, content=b"<html>challenge</html>"
            ),
        }
    )
    text = server.check_connection()
    assert text.startswith("Connection failed.")
    assert "non-JSON" in text


def test_get_activity_explains_a_hidden_stub(route):
    route(
        {
            "/api/v1/activity/19607746188": lambda r: httpx.Response(
                200,
                json={
                    "id": "19607746188",
                    "start_date_local": "2030-01-06T08:07:21",
                    "source": "STRAVA",
                },
            ),
        }
    )
    text = server.get_activity("19607746188")
    assert "details unavailable" in text
