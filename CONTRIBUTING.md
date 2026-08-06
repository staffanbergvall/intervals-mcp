# Contributing

Thanks for looking. This is a spare-time project — issues and pull requests
are welcome, but replies may take a while.

## Getting set up

```bash
uv sync
uv run python -m pytest -q      # 138 tests, no network traffic
```

Tests never touch the live API. The client is exercised through
`httpx.MockTransport`, so a green suite means the code is right, not that
intervals.icu is up.

## The one design rule

**Claude builds the workouts. This server is the transport.**

There is deliberately no workout library, no training theory and no DSL parser
in this code. The server knows how to talk to intervals.icu, how to recognise
its own workouts, and how to check that what came back matches what was asked
for. Everything that requires judgement — what to train, what a compliance
number means, whether a block is too hard — belongs to the model on the other
side of the tool call.

The read tools follow the same rule in reverse: they join, filter and
subtract, but never interpret.

A change that moves judgement into the server is the one kind of PR likely to
be turned down, however well written.

## Settled decisions

Some things look like obvious improvements but were considered and rejected on
purpose:

- **A `preview_workout` / dry-run tool.** intervals.icu has no dry-run
  endpoint — `POST /download-workout` needs a parsed `workout_doc`, which only
  exists after upload. Any implementation is upload-to-a-scratch-date plus
  delete, with orphaned events as a new failure mode. Uploading is idempotent
  and the length check gives the verdict in the response, so a preview would
  be a second door to the same answer.
- **Client-side parsing of the workout DSL.** intervals.icu is the
  authoritative parser; this code only reads the result. The nested-repeat
  detector is a lint that runs *alongside* the server's verdict, never as a
  gate in front of it.
- **Per-second activity streams.** A single ride is thousands of samples
  across nine streams. Interval-level data answers the same questions at a
  fraction of the context cost. If streams are ever added they will be
  aggregated server-side first.

If you disagree with one of these, an issue arguing the case is more useful
than a PR.

## Pull requests

- Add a test that fails before your change and passes after.
- Keep the tool surface small; every new tool competes for the model's
  attention. Prefer extending a tool over adding one.
- Workout text (names, descriptions, block names) is always English.
- Code, comments, docstrings and tool descriptions are English too.

## Reporting a bug

Include what you asked Claude to do, what the tool returned, and what you
expected. **Never paste your API key**, and remember that intervals.icu
activity ids identify your account.
