# Writing workouts

You do not write workouts yourself — you describe what you want to train and
Claude writes them. This page is for when you want to check its work, or when
a workout came out different from what you asked for.

## What a workout is

Four things: a **date**, a **name**, a **description** holding the structure,
and a **stated duration** in minutes. The description uses intervals.icu's own
plain-text syntax, which the *intervals.icu server* parses — this MCP server
never interprets it.

```
- 15m 55-65%
- 6x
- 4m 105-115% 90rpm
- 3m 50%
- 10m 50%
```

That is 15 minutes of warm-up, six intervals of 4 minutes at 105–115 % of FTP
at 90 rpm with 3 minutes easy between, and a 10-minute cool-down.

Every step starts with `- `. Percentages are of your FTP, which the server
reads from your account via `check_connection` — so "threshold" means *your*
threshold, not a guess.

The full syntax is served to Claude as the `icu://workout-syntax` resource,
taken from intervals.icu's own guide. It covers durations (`1h2m30s`, `5'`,
`30"`, `2km`), power, heart rate, pace, cadence, ramps and free text.

One trap worth knowing: **`m` means minutes, not metres.** Metres are `mtr`.

## The nesting trap

intervals.icu does **not** support nested repeats. A `3x` directly followed by
a `13x` gives you three rounds, not thirty-nine — and intervals.icu accepts it
without complaint. That is the single most dangerous mistake in the syntax,
because nothing tells you it happened.

Write the sets out one at a time instead:

```
- 13x
- 30s 120%
- 15s 50%
- 5m 50%
- 13x
- 30s 120%
- 15s 50%
```

## The length check

Because a misread workout is silent, `upload_block` checks every upload. It
reads intervals.icu's own parsed duration back out of the response and
compares it with the duration Claude stated. More than 10 % apart and you get
a warning with both numbers:

```
!!  2027-01-14  30/15 3x13
      3 steps, 36 min (stated: 63 min)
      WARNING: Line 6: '13x' directly follows '3x'. Nested repeats are not
      supported — the outer one swallows the inner. Write the sets out one by
      one instead.
      WARNING: Duration mismatch: you stated 63 min, the server parsed 36.0 min
      (43% off). Something in the description was not read the way you meant.
```

The check also fires when intervals.icu returns no event at all for a
workout, and when it parses the steps but reports no total duration — in that
case it says the check could not run, rather than passing silently. A module
whose whole purpose is catching silent failures must not have one of its own.

**Read the warnings.** A workout can upload without any error and still be
wrong; that is exactly the case this exists for.

## Blocks

Workouts are uploaded in named groups called **blocks** — `winter-block-2027`,
`vo2max-january`. The block is the unit of everything: upload, list, delete,
export.

Each workout is stamped with an `external_id` of the form
`mcp:<block>:<number>`. Two consequences you can rely on:

**Re-uploading the same block name updates rather than duplicates.** Correct a
block by simply running it again with the same name. If the corrected version
has *fewer* workouts than before, the leftovers from the earlier version are
reported so you can remove them — they do not silently stay in your calendar.

**The server cannot touch workouts it did not create.** Anything you added by
hand, imported, or got from a coach has no stamp, so `list_block` does not
show it and `delete_block` cannot delete it.

## Workouts are always in English

Block names, workout names and descriptions go into the calendar in English,
whatever language you and Claude are speaking. They end up in Zwift and on the
Garmin head unit, and they outlive the conversation that created them.

If a workout appears with a name in your own language, the server that created
it was running an older version — restart your Claude client so it picks up
the current one.

## Getting them into Zwift

Uploaded workouts appear under **Workouts → Custom → Intervals.icu**. Restart
Zwift if they are not there yet.

If Zwift runs where the intervals.icu integration is unavailable,
`export_block` writes the block as `.zwo` files. Put them in
`Documents/Zwift/Workouts/<your-zwift-id>/` and they show up under Custom.
`.erg`, `.mrc` and `.fit` come out of the same tool for other trainer apps and
for Garmin.
