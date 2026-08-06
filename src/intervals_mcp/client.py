"""Thin client for the intervals.icu API v1.

Covers only the calls the server actually makes. Every endpoint method maps to
an endpoint verified against the live API — see docs/design.md. Credential
loading lives here too: knowing how to talk to intervals.icu includes knowing
how to authenticate with it.
"""

from __future__ import annotations

import base64
import os
import re
from pathlib import Path
from typing import Any

import httpx

BASE_URL = "https://intervals.icu"
TIMEOUT = httpx.Timeout(60.0, connect=15.0)

# Cloudflare challenges generic Python user agents (first-party guidance in the
# research note) — identify honestly but not as python-httpx.
USER_AGENT = "intervals-mcp/1.0"

ENV_API_KEY = "INTERVALS_ICU_API_KEY"
ENV_ATHLETE_ID = "INTERVALS_ICU_ATHLETE_ID"


class IntervalsError(RuntimeError):
    """An API call failed, or the credentials for making one are missing."""


def _read_env_file(env_file: Path) -> dict[str, str]:
    """Parses a .env file into a dict. Mutates nothing — returns a result.

    utf-8-sig tolerates the BOM that Notepad and some PowerShell cmdlets write,
    and is transparent for files without one. A file that cannot be read at all
    is reported as IntervalsError — the one error class that crosses the seam.
    """
    values: dict[str, str] = {}
    if not env_file.exists():
        return values
    try:
        text = env_file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise IntervalsError(
            f"Could not read {env_file}: {exc}. Check that the file is readable "
            "and saved as UTF-8."
        ) from exc
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
            value = value[1:-1]
        else:
            # Unquoted values lose inline comments — 'KEY=abc  # note' must
            # yield 'abc', not a corrupted credential.
            value = re.split(r"\s+#", value, maxsplit=1)[0].rstrip()
        values[key.strip()] = value
    return values


class IntervalsClient:
    def __init__(
        self,
        api_key: str,
        athlete_id: str,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        token = base64.b64encode(f"API_KEY:{api_key}".encode()).decode()
        self._athlete_id = athlete_id
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"Authorization": f"Basic {token}", "User-Agent": USER_AGENT},
            timeout=TIMEOUT,
            transport=transport,
        )

    @classmethod
    def from_env(
        cls,
        env_file: Path | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> "IntervalsClient":
        """Builds a client from the environment, with the project .env as fallback.

        Real environment variables win over the .env file.
        """
        if env_file is None:
            env_file = Path(__file__).resolve().parents[2] / ".env"
        dotenv = _read_env_file(env_file)
        api_key = (os.environ.get(ENV_API_KEY) or dotenv.get(ENV_API_KEY, "")).strip()
        if not api_key:
            raise IntervalsError(
                f"{ENV_API_KEY} is missing. Copy .env.example to .env and fill in the "
                "key from intervals.icu -> Settings -> Developer Settings — or set the "
                "variable in your MCP client's server configuration."
            )
        athlete_id = (
            os.environ.get(ENV_ATHLETE_ID) or dotenv.get(ENV_ATHLETE_ID, "0")
        ).strip() or "0"
        return cls(api_key=api_key, athlete_id=athlete_id, transport=transport)

    @property
    def athlete_path(self) -> str:
        return f"/api/v1/athlete/{self._athlete_id}"

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "IntervalsClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internal -----------------------------------------------------------

    def _raw(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Performs a request and maps network and HTTP failures to IntervalsError.

        The single home of the status mapping — every request, including file
        downloads, inherits the curated 401/403 guidance from here.
        """
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise IntervalsError(f"Network error talking to intervals.icu: {exc}") from exc

        if response.status_code == 401:
            raise IntervalsError(
                f"401 Unauthorized — the API key was rejected. Check {ENV_API_KEY} in .env."
            )
        if response.status_code == 403:
            raise IntervalsError(
                f"403 Forbidden — the key has no access to athlete "
                f"{self._athlete_id}. Check {ENV_ATHLETE_ID}."
            )
        if response.status_code >= 400:
            raise IntervalsError(
                f"HTTP {response.status_code} on {method} {path}: {response.text[:400]}"
            )
        return response

    def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        response = self._raw(method, path, **kwargs)
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            return response.text

    def _expect(self, data: Any, shape: type, path: str, *, required: bool = False) -> Any:
        """Validates the response shape at the seam.

        _request's text fallback returns a str for a 200 non-JSON body (a proxy
        or challenge page), and an empty 200 body returns None. Letting either
        cross the seam would crash the tool bodies with something other than
        IntervalsError. `required` marks single-resource GETs, where an empty
        body is an error to report, never a value to fabricate.
        """
        if data is None:
            if required:
                raise IntervalsError(
                    f"Empty response from {path} — the resource could not be fetched."
                )
            return shape()
        if not isinstance(data, shape):
            raise IntervalsError(
                f"Unexpected non-JSON response from {path} — got "
                f"{type(data).__name__} instead of {shape.__name__}."
            )
        return data

    # -- athlete ------------------------------------------------------------

    def get_athlete(self) -> dict[str, Any]:
        """The athlete including sportSettings. FTP lives here, not on /profile."""
        return self._expect(
            self._request("GET", self.athlete_path), dict, self.athlete_path, required=True
        )

    # -- events -------------------------------------------------------------

    def create_events(self, events: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Bulk-creates events. upsert=true makes the call idempotent on external_id."""
        path = f"{self.athlete_path}/events/bulk"
        return self._expect(
            self._request(
                "POST",
                path,
                params={"upsert": "true", "upsertOnUid": "false", "updatePlanApplied": "false"},
                json=events,
            ),
            list,
            path,
        )

    def list_events(self, oldest: str, newest: str) -> list[dict[str, Any]]:
        path = f"{self.athlete_path}/events"
        return self._expect(
            self._request("GET", path, params={"oldest": oldest, "newest": newest}),
            list,
            path,
        )

    def delete_events_by_external_id(self, external_ids: list[str]) -> int:
        """Deletes via external_id — no event-id lookup needed."""
        if not external_ids:
            return 0
        path = f"{self.athlete_path}/events/bulk-delete"
        result = self._expect(
            self._request(
                "PUT", path, json=[{"external_id": eid} for eid in external_ids]
            ),
            dict,
            path,
        )
        return result.get("eventsDeleted", 0)

    # -- the analysis leg ---------------------------------------------------

    def list_activities(
        self, oldest: str, newest: str, fields: list[str] | tuple[str, ...] | None = None
    ) -> list[dict[str, Any]]:
        """Completed activities in a window. `fields` trims the ~183-field
        objects server-side — the token economy of the analysis leg."""
        path = f"{self.athlete_path}/activities"
        params: dict[str, str] = {"oldest": oldest, "newest": newest}
        if fields:
            params["fields"] = ",".join(fields)
        return self._expect(self._request("GET", path, params=params), list, path)

    def get_activity(
        self, activity_id: str, include_intervals: bool = True
    ) -> dict[str, Any]:
        """One activity. Lives under /activity/{id}, not the athlete path.

        intervals=true folds the per-interval actuals into the same response —
        one call instead of two.
        """
        path = f"/api/v1/activity/{activity_id}"
        params = {"intervals": "true"} if include_intervals else {}
        return self._expect(
            self._request("GET", path, params=params), dict, path, required=True
        )

    def list_wellness(self, oldest: str, newest: str) -> list[dict[str, Any]]:
        """Daily wellness rows — CTL and ATL live here. No form field: TSB is
        computed client-side (outcomes.form)."""
        path = f"{self.athlete_path}/wellness"
        return self._expect(
            self._request("GET", path, params={"oldest": oldest, "newest": newest}),
            list,
            path,
        )

    def get_power_curves(self, curves: str, sport: str) -> dict[str, Any]:
        """Athlete-level best power per duration, e.g. curves='90d'.

        Returns {activities, list}; list[0] carries the secs/watts arrays.
        """
        path = f"{self.athlete_path}/power-curves.json"
        return self._expect(
            self._request("GET", path, params={"curves": curves, "type": sport}),
            dict,
            path,
        )

    # -- file download ------------------------------------------------------

    def download_event(self, event_id: int, ext: str) -> bytes:
        """Downloads a planned workout as .zwo/.mrc/.erg/.fit.

        Goes through the event rather than /download-workout, since the latter
        requires a fully parsed workout_doc and answers 500 on raw description
        text.
        """
        return self._raw(
            "GET", f"{self.athlete_path}/events/{event_id}/download.{ext}"
        ).content
