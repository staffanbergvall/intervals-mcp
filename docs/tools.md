# Tool reference

Nine tools and one resource. Claude picks them; you rarely call them yourself.
This page is the precise contract — parameters, defaults, and what comes back.

Dates are always `YYYY-MM-DD`, and always the athlete's local dates, the way
intervals.icu stores them.

---

## check_connection

No parameters. Run first: it fetches the numbers everything else is computed
against.

Returns your name and athlete id, FTP, indoor FTP if set, threshold heart
rate, max heart rate, and the power zones with both percentage and watt
boundaries. If the account has no cycling profile it says so, so Claude knows
to ask you for an FTP rather than guess.

---

## upload_block

Puts a block of planned workouts in the calendar.

| Parameter | Required | Meaning |
|---|---|---|
| `block_name` | yes | The block's name, e.g. `winter-block-2027`. In English. Becomes part of every stamp and the key for listing, deleting and exporting later |
| `workouts` | yes | The workouts (below) |

Each workout:

| Field | Default | Meaning |
|---|---|---|
| `date` | — | `YYYY-MM-DD` |
| `name` | — | e.g. `VO2max 6x4min`. In English |
| `description` | — | The structure in intervals.icu syntax, one step per line prefixed `- ` |
| `duration_minutes` | — | The intended length. This is what the length check compares against |
| `sport` | `Ride` | intervals.icu activity type |
| `indoor` | `true` | True for Zwift workouts |
| `start_time` | `18:00:00` | Time of day |
| `tags` | none | Labels, e.g. `["vo2max"]` |

Returns a per-workout report: step count, parsed duration versus stated
duration, and any warnings. Also warns about workouts left over from an
earlier, larger version of the same block.

Re-running with the same `block_name` **updates** rather than duplicates.

---

## list_block

Shows workouts this server put in the calendar during a period.

| Parameter | Required | Meaning |
|---|---|---|
| `start_date` | yes | From this date |
| `end_date` | yes | Up to and including |
| `block_name` | no | Limit to one block; omit for all |

Counts other events separately and honestly: workouts of *yours* in other
blocks are reported as such (`delete_block` can reach them, given the name),
while events without a stamp are reported as foreign and untouchable.

---

## delete_block

Removes a block. Only workouts carrying `mcp:<block>:*` are affected — nothing
you added by hand or got from a coach can be hit.

| Parameter | Required | Meaning |
|---|---|---|
| `block_name` | yes | The block to remove |
| `start_date` | yes | Search from |
| `end_date` | yes | Search to |

Lists what it deleted, and says so if the server's count differs from what was
expected.

---

## export_block

Downloads an uploaded block as workout files. The workouts must be in the
calendar already.

| Parameter | Default | Meaning |
|---|---|---|
| `block_name` | — | The block to export |
| `start_date` | — | From |
| `end_date` | — | To |
| `output_dir` | — | Directory to write to; created if missing |
| `file_format` | `zwo` | `zwo` (Zwift), `erg`/`mrc` (trainer apps), `fit` (Garmin) |

Files are named `01-2027-01-14-vo2max-6x4min.zwo` and so on. Per-file failures
are reported individually rather than aborting the export.

---

## review_period

Planned versus actual. See [Reading a review](reading-a-review.md) for what the
output means.

| Parameter | Default | Meaning |
|---|---|---|
| `start_date` | 7 days before the end | From |
| `end_date` | today, in your intervals.icu timezone | Up to and including |

Supplying only `end_date` gives the seven days ending *there*, not the last
seven days from now. An inverted window is reported rather than silently
returning nothing.

Events and activities are fetched three days either side of the window, so a
workout executed a little early or late is still seen as paired.

---

## get_activity

One completed activity with its detected intervals.

| Parameter | Required | Meaning |
|---|---|---|
| `activity_id` | yes | e.g. `i172841975`. `review_period` lists the ids |

Strava-sourced activities return an explanation rather than an empty shell —
their details are not available through the API at all.

---

## get_fitness

CTL, ATL, form and ramp rate per day.

| Parameter | Default | Meaning |
|---|---|---|
| `start_date` | 28 days before the end | From |
| `end_date` | today, in your intervals.icu timezone | Up to and including |

Form is computed here as CTL − ATL; intervals.icu exposes no form field.

---

## get_power_curve

Best average power per duration over a period.

| Parameter | Default | Meaning |
|---|---|---|
| `period` | `90d` | `42d`, `90d`, `1y` and `all` are all accepted |
| `sport` | `Ride` | intervals.icu activity type |

Downsampled to 5 s, 15 s, 30 s, 1, 2, 5, 10, 20, 30 min and 1 h. Durations
beyond your longest effort in the period are omitted, never padded.

---

## Resource: icu://workout-syntax

Not a tool — reference material. The complete intervals.icu workout syntax,
which Claude reads before writing any workout. Reference material is not an
action, so it is a resource rather than a tool: every extra tool competes for
the model's attention.
