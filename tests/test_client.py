"""Tests for the intervals.icu client, crossed through its own interface.

httpx.MockTransport is the second adapter at the transport seam — the tests
exercise exactly the interface production crosses, no monkeypatching of httpx
internals. What these tests guard is regressions in our own code: the
empirically verified API facts in docs/design.md remain unverified in CI.
"""

import base64
import json

import httpx
import pytest

from intervals_mcp.client import IntervalsClient, IntervalsError


def _client(handler) -> IntervalsClient:
    return IntervalsClient("test-key", "42", transport=httpx.MockTransport(handler))


def _respond(status_code=200, content=b"", json_body=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if json_body is not None:
            return httpx.Response(status_code, json=json_body)
        return httpx.Response(status_code, content=content)

    return handler


# -- error mapping ----------------------------------------------------------


def test_401_maps_to_api_key_guidance():
    with _client(_respond(401)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_athlete()
    assert "INTERVALS_ICU_API_KEY" in str(exc.value)
    assert ".env" in str(exc.value)


def test_403_names_the_athlete_id_variable():
    with _client(_respond(403)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_athlete()
    assert "42" in str(exc.value)
    assert "INTERVALS_ICU_ATHLETE_ID" in str(exc.value)


def test_other_http_errors_carry_status_and_truncated_body():
    with _client(_respond(500, content=b"x" * 1000)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_athlete()
    message = str(exc.value)
    assert "HTTP 500" in message
    assert "x" * 400 in message
    assert "x" * 401 not in message


def test_network_errors_are_wrapped_never_leaked():
    """The interface invariant server.py relies on: only IntervalsError crosses it."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    with _client(handler) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_athlete()
    assert not isinstance(exc.value, httpx.HTTPError)
    assert "intervals.icu" in str(exc.value)


def test_download_event_inherits_the_curated_401_text():
    """The download path shares the status mapping — no raw 'HTTP 401' here."""
    with _client(_respond(401)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.download_event(123, "zwo")
    assert "INTERVALS_ICU_API_KEY" in str(exc.value)


# -- request contracts ------------------------------------------------------


def test_create_events_sends_the_upsert_contract():
    """upsert=true is the idempotency from docs/design.md — losing it means
    silent duplicates, exactly the failure class the design fears."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = request.url
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=[{"external_id": "mcp:x:001"}])

    events = [{"external_id": "mcp:x:001", "name": "W"}]
    with _client(handler) as client:
        created = client.create_events(events)

    assert seen["method"] == "POST"
    assert seen["url"].path == "/api/v1/athlete/42/events/bulk"
    assert seen["url"].params["upsert"] == "true"
    assert seen["url"].params["upsertOnUid"] == "false"
    assert seen["url"].params["updatePlanApplied"] == "false"
    assert seen["body"] == events
    assert created == [{"external_id": "mcp:x:001"}]


def test_create_events_empty_response_becomes_empty_list():
    with _client(_respond(200)) as client:
        assert client.create_events([{"name": "W"}]) == []


def test_list_events_sends_the_date_window():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json=[])

    with _client(handler) as client:
        client.list_events("2030-01-01", "2030-02-01")

    assert seen["url"].params["oldest"] == "2030-01-01"
    assert seen["url"].params["newest"] == "2030-02-01"


def test_delete_events_empty_list_returns_zero_without_a_request():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("the transport must not be hit for an empty list")

    with _client(handler) as client:
        assert client.delete_events_by_external_id([]) == 0


def test_delete_events_sends_ids_and_parses_the_counter():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = request.url
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"eventsDeleted": 2})

    with _client(handler) as client:
        deleted = client.delete_events_by_external_id(["mcp:x:001", "mcp:x:002"])

    assert seen["method"] == "PUT"
    assert seen["url"].path == "/api/v1/athlete/42/events/bulk-delete"
    assert seen["body"] == [{"external_id": "mcp:x:001"}, {"external_id": "mcp:x:002"}]
    assert deleted == 2


def test_delete_events_missing_counter_defaults_to_zero():
    with _client(_respond(200)) as client:
        assert client.delete_events_by_external_id(["mcp:x:001"]) == 0


def test_download_event_returns_the_raw_bytes():
    with _client(_respond(200, content=b"<workout/>")) as client:
        assert client.download_event(123, "zwo") == b"<workout/>"


def test_download_event_requests_the_right_event_and_format():
    """export_block plumbs the user's chosen file_format here — a regression
    gives the wrong file type or the wrong workout without any test going red."""
    seen: dict = {"paths": []}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["paths"].append(request.url.path)
        return httpx.Response(200, content=b"data")

    with _client(handler) as client:
        client.download_event(123, "zwo")
        client.download_event(456, "fit")

    assert seen["paths"] == [
        "/api/v1/athlete/42/events/123/download.zwo",
        "/api/v1/athlete/42/events/456/download.fit",
    ]


def test_list_activities_sends_the_window_and_the_field_filter():
    """The fields param is the token economy of the analysis leg — losing it
    means 183-field objects flood the model context without any test going red."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json=[])

    with _client(handler) as client:
        client.list_activities("2030-01-01", "2030-01-08", fields=("id", "compliance"))

    assert seen["url"].path == "/api/v1/athlete/42/activities"
    assert seen["url"].params["oldest"] == "2030-01-01"
    assert seen["url"].params["newest"] == "2030-01-08"
    assert seen["url"].params["fields"] == "id,compliance"


def test_list_activities_without_fields_omits_the_param():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json=[])

    with _client(handler) as client:
        client.list_activities("2030-01-01", "2030-01-08")

    assert "fields" not in seen["url"].params


def test_list_activities_empty_response_becomes_empty_list():
    with _client(_respond(200)) as client:
        assert client.list_activities("2030-01-01", "2030-01-08") == []


def test_get_activity_lives_under_the_activity_path_not_the_athlete():
    """The one endpoint outside the athlete path — a regression that athlete-
    scopes it would 404 on every real activity id."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json={"id": "i123"})

    with _client(handler) as client:
        client.get_activity("i123")

    assert seen["url"].path == "/api/v1/activity/i123"
    assert seen["url"].params["intervals"] == "true"


def test_get_activity_can_skip_the_intervals():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json={"id": "i123"})

    with _client(handler) as client:
        client.get_activity("i123", include_intervals=False)

    assert "intervals" not in seen["url"].params


def test_list_wellness_sends_the_date_window():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json=[])

    with _client(handler) as client:
        client.list_wellness("2030-01-01", "2030-01-28")

    assert seen["url"].path == "/api/v1/athlete/42/wellness"
    assert seen["url"].params["oldest"] == "2030-01-01"
    assert seen["url"].params["newest"] == "2030-01-28"


def test_get_power_curves_sends_period_and_sport():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = request.url
        return httpx.Response(200, json={"activities": [], "list": []})

    with _client(handler) as client:
        client.get_power_curves("90d", "Ride")

    assert seen["url"].path == "/api/v1/athlete/42/power-curves.json"
    assert seen["url"].params["curves"] == "90d"
    assert seen["url"].params["type"] == "Ride"


def test_get_power_curves_empty_response_becomes_empty_dict():
    with _client(_respond(200)) as client:
        assert client.get_power_curves("90d", "Ride") == {}


def test_read_methods_reject_a_text_body_as_intervals_error():
    """_request's text fallback returns a str on a 200 non-JSON body (a proxy
    or challenge page). Letting that cross the seam would crash the tool
    bodies with AttributeError — the read methods must map it to the one
    error class the tools catch."""
    with _client(_respond(200, content=b"<html>challenge</html>")) as client:
        for call in (
            lambda: client.list_activities("2030-01-01", "2030-01-08"),
            lambda: client.get_activity("i123"),
            lambda: client.list_wellness("2030-01-01", "2030-01-08"),
            lambda: client.get_power_curves("90d", "Ride"),
        ):
            with pytest.raises(IntervalsError) as exc:
                call()
            assert "non-JSON" in str(exc.value)


def test_write_methods_reject_a_text_body_as_intervals_error():
    """A 200 non-JSON body (proxy or challenge page) must never cross the seam
    as a str — the tool bodies would crash with AttributeError instead of the
    one error class they catch."""
    with _client(_respond(200, content=b"<html>challenge</html>")) as client:
        for call in (
            lambda: client.get_athlete(),
            lambda: client.create_events([{"name": "W"}]),
            lambda: client.list_events("2030-01-01", "2030-01-08"),
            lambda: client.delete_events_by_external_id(["mcp:x:001"]),
        ):
            with pytest.raises(IntervalsError) as exc:
                call()
            assert "non-JSON" in str(exc.value)


def test_get_athlete_rejects_an_empty_body_instead_of_fabricating():
    """A single-resource GET with an empty 200 body is an error to report,
    never an empty athlete to compute against."""
    with _client(_respond(200)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_athlete()
    assert "Empty response" in str(exc.value)


def test_get_activity_rejects_an_empty_body_instead_of_fabricating():
    with _client(_respond(200)) as client:
        with pytest.raises(IntervalsError) as exc:
            client.get_activity("i123")
    assert "Empty response" in str(exc.value)


def test_requests_carry_an_identifying_user_agent():
    """Cloudflare challenges generic Python UAs (first-party guidance) — the
    client must not go out as python-httpx."""
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["ua"] = request.headers.get("User-Agent", "")
        return httpx.Response(200, json={})

    with _client(handler) as client:
        client.get_athlete()

    assert seen["ua"].startswith("intervals-mcp/")


# -- from_env ---------------------------------------------------------------


def _clear_env(monkeypatch):
    monkeypatch.delenv("INTERVALS_ICU_API_KEY", raising=False)
    monkeypatch.delenv("INTERVALS_ICU_ATHLETE_ID", raising=False)


def _auth_capturing_handler(seen: dict):
    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["Authorization"]
        seen["path"] = request.url.path
        return httpx.Response(200, json={})

    return handler


def _basic_token(api_key: str) -> str:
    return "Basic " + base64.b64encode(f"API_KEY:{api_key}".encode()).decode()


def test_from_env_reads_the_env_file(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\nINTERVALS_ICU_API_KEY='file-key'\nINTERVALS_ICU_ATHLETE_ID=i77\n",
        encoding="utf-8",
    )
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["auth"] == _basic_token("file-key")
    assert seen["path"] == "/api/v1/athlete/i77"


def test_from_env_real_environment_wins_over_the_file(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    monkeypatch.setenv("INTERVALS_ICU_API_KEY", "env-key")
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_API_KEY=file-key\n", encoding="utf-8")
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["auth"] == _basic_token("env-key")


def test_from_env_real_environment_wins_for_the_athlete_id_too(monkeypatch, tmp_path):
    """The athlete id has its own code path in from_env — the priority rule
    must be locked for both variables, not just the API key."""
    _clear_env(monkeypatch)
    monkeypatch.setenv("INTERVALS_ICU_API_KEY", "env-key")
    monkeypatch.setenv("INTERVALS_ICU_ATHLETE_ID", "env-id")
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_ATHLETE_ID=file-id\n", encoding="utf-8")
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["path"] == "/api/v1/athlete/env-id"


def test_from_env_strips_inline_comments_from_unquoted_values(monkeypatch, tmp_path):
    """'KEY=abc123  # from Developer Settings' must yield 'abc123' — keeping
    the comment silently corrupts the credential into an unexplainable 401."""
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "INTERVALS_ICU_API_KEY=abc123  # from Developer Settings\n", encoding="utf-8"
    )
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["auth"] == _basic_token("abc123")


def test_from_env_keeps_a_hash_inside_a_quoted_value(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_API_KEY='ab#c123'\n", encoding="utf-8")
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["auth"] == _basic_token("ab#c123")


def test_from_env_tolerates_a_utf8_bom_in_the_env_file(monkeypatch, tmp_path):
    """Notepad and some PowerShell cmdlets write a BOM — the key must still be
    found, not silently reported as missing."""
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_API_KEY=file-key\n", encoding="utf-8-sig")
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["auth"] == _basic_token("file-key")


def test_from_env_wraps_an_undecodable_env_file_in_intervals_error(monkeypatch, tmp_path):
    """A UTF-16 .env (e.g. PowerShell 5 '>' redirect) must not leak
    UnicodeDecodeError past the seam server.py catches IntervalsError on."""
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_bytes("INTERVALS_ICU_API_KEY=file-key\n".encode("utf-16"))
    with pytest.raises(IntervalsError) as exc:
        IntervalsClient.from_env(env_file=env_file)
    assert str(env_file) in str(exc.value)


def test_from_env_missing_key_raises_intervals_error(monkeypatch, tmp_path):
    """One error class crosses the seam — server.py catches IntervalsError only."""
    _clear_env(monkeypatch)
    with pytest.raises(IntervalsError) as exc:
        IntervalsClient.from_env(env_file=tmp_path / ".env")
    assert ".env.example" in str(exc.value)
    assert "MCP client" in str(exc.value)


def test_from_env_does_not_mutate_the_environment(monkeypatch, tmp_path):
    import os

    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_API_KEY=file-key\n", encoding="utf-8")
    IntervalsClient.from_env(env_file=env_file).close()
    assert "INTERVALS_ICU_API_KEY" not in os.environ


def test_from_env_defaults_athlete_id_to_zero(monkeypatch, tmp_path):
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text("INTERVALS_ICU_API_KEY=file-key\n", encoding="utf-8")
    seen: dict = {}
    with IntervalsClient.from_env(
        env_file=env_file, transport=httpx.MockTransport(_auth_capturing_handler(seen))
    ) as client:
        client.get_athlete()
    assert seen["path"] == "/api/v1/athlete/0"
