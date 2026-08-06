# Troubleshooting

## The server does not appear in Claude

**Claude Desktop needs a full restart** — File → Exit on Windows, Quit on
macOS. Closing the window is not enough. Then look for the tools icon in the
chat box.

**Claude Code** picks up `.mcp.json` from the project you opened. Check with
`/mcp`.

**After updating**, the running server is still the old process. Restart the
client to pick up a new version — a stale process is the usual reason a tool
you just read about is missing.

## `Failed to spawn: intervals-mcp — Access is denied`

Your machine blocks executables installed under the user profile — AppLocker
and similar policies do this on managed Windows machines. The package
installed correctly; only the generated console script is blocked.

Start the module directly instead of the entry point:

```json
"command": "uv",
"args": ["run", "--with", "git+https://github.com/staffanbergvall/intervals-mcp",
         "python", "-m", "intervals_mcp.server"]
```

The same restriction applies to `.venv/Scripts/` when developing: run
`uv run python -m pytest`, never `pytest`.

## `401 Unauthorized — the API key was rejected`

The key is wrong, expired, or has been corrupted on the way in. Get a fresh
one at <https://intervals.icu/settings>, in the **Developer Settings** section
at the bottom of the page. Regenerating there invalidates the previous key
immediately, so update every place you had stored it.

If the key *looks* right in your config, check for a trailing comment or stray
quotes. In a `.env` file, `KEY=abc123  # my key` is parsed as `abc123` — the
comment is stripped — but many other tools do not do that, so the safest form
is no comment on the same line.

## I cannot find Developer Settings

It is at the **bottom** of <https://intervals.icu/settings>, below the sport
and zone settings — far enough down that it is easy to miss. There is no app
registration and no OAuth flow: the key is simply displayed there.

## `403 Forbidden — the key has no access to athlete …`

`INTERVALS_ICU_ATHLETE_ID` points at an account your key cannot read. Unless
you are coaching someone else, remove the variable entirely: it defaults to
`0`, meaning the account the key belongs to.

## `Unexpected non-JSON response`

Something between you and intervals.icu answered with a web page instead of
data — a captive portal, a corporate proxy, or a bot challenge. Check that you
can open intervals.icu in a browser on the same network.

## The workouts are not in Zwift

Restart Zwift. They appear under **Workouts → Custom → Intervals.icu**, which
is a different list from your own custom workouts.

If they still do not show, check that the intervals.icu integration is
connected on the Zwift side. Failing that, `export_block` writes `.zwo` files
you can drop into `Documents/Zwift/Workouts/<your-zwift-id>/`.

## A workout says MISSED but I did it

intervals.icu pairs completed activities with planned workouts itself, and the
pairing can fail — most often when the load or duration differs a lot from the
plan, when the workout is heart-rate based, or after a device connection has
been reset.

Fix it in intervals.icu by dragging the activity onto the planned workout in
the calendar; the review picks it up on the next run. If the review noticed an
unpaired activity on the same day, it will already have suggested this.

## An activity has no details

If it came from **Strava**, that is expected and permanent: Strava's API terms
do not let intervals.icu republish those activities, so the API returns only
an id, a date and a source. `review_period` counts them rather than listing
them.

For a ride to be analysable here it must reach intervals.icu from Zwift,
Garmin or a file upload.

## The upload said "all clean" but the workout is wrong

Two cases the length check cannot catch:

**The duration is right but the intensities are not.** The check compares
durations, not targets. If Claude wrote 85 % where you wanted 105 %, the
workout is the right length and nothing warns.

**Nested repeats that happen to still fit.** Rare, but the check is a 10 %
tolerance on total duration, not a proof.

Read the workout in intervals.icu before a hard session. The check is a net
under the most dangerous failure, not a guarantee of correctness.

## Old workouts are still in the calendar after correcting a block

Re-uploading a block with fewer workouts than before leaves the extras in
place — upsert only touches what was in the request. `upload_block` warns
about this and names the leftovers; remove them with `delete_block` and upload
again, or delete them in intervals.icu.

## Workouts have Swedish (or other non-English) names

They were created by an older version of the server. Restart your Claude
client. Existing workouts keep their names — re-upload the block to rename
them, remembering that a *new block name* creates new workouts rather than
renaming the old ones.

## Something else

Open an issue: <https://github.com/staffanbergvall/intervals-mcp/issues>.
Include what you asked Claude to do and what the tool returned — but never
your API key, and remember that activity ids identify your account.
