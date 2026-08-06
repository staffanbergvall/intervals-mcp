# Reading a review

The read tools report numbers and never judgements. What the numbers *mean*
for your next block is decided in the conversation — that is Claude's job. But
the numbers have precise definitions, and this page gives them, so you can
tell when Claude is reading them right.

## review_period

```
Review 2026-07-31..2026-08-06: 1 of 2 planned workout(s) executed, 3 other activities in the window.

Block 'winter-block-2027':
  DONE    2026-08-05  VO2max 6x4min                  compliance 92%  load 81 (planned 88)  activity i172841975
  MISSED  2026-08-06  Endurance 90min                no paired activity

Other activities (they count toward load all the same):
  2026-08-02  Sunday club ride               Ride       2:41:07  load 121  unplanned  (i172830011)

(+ 6 activities the API returns no details for — source STRAVA. Strava-sourced
activities are hidden by Strava's API terms.)
```

The window is **asymmetric on purpose**. The plan side shows only workouts
this server created, grouped by block — a coach's plan or a workout you added
by hand is not this block's business. The outcome side shows **everything you
did**, planned or not, because a spontaneous three-hour ride loads your legs
exactly the same and a review that hid it would mislead.

### DONE and compliance

`compliance` is computed by intervals.icu, not here. It is your actual
training load as a percentage of the planned load — in the example, 81 ÷ 88 =
92 %. Where no load is available it falls back to comparing moving time
against planned duration.

Four values mean special things, and they are passed through untouched rather
than reinterpreted:

| Shown as | Meaning |
|---|---|
| `compliance 92%` | The ordinary case: 92 % of the planned load |
| `compliance 0%` | Nothing was paired to this workout in a week that had planned workouts for the sport |
| `compliance ignored` | intervals.icu was told to disregard it (a negative value) — e.g. a separately logged warm-up |
| `compliance not computed` | No planned workouts for that sport that week, so there was nothing to compare against |

If a workout was executed on a different day than planned, the review says so
underneath the line. If more than one activity is paired to the same workout —
a separately logged warm-up, say — the longest one leads the line and the rest
appear as `also paired`.

### MISSED

`MISSED` means no completed activity is paired to that planned workout.
intervals.icu does the pairing itself, automatically, when the sport and the
load or duration match well enough.

That pairing **is not guaranteed**. It can fail even when you did the workout
— it is less reliable for heart-rate-based sessions, and it can break when a
device connection is reset. So `MISSED` is a statement about the pairing, not
an accusation.

The review helps you tell the difference: if there is an unpaired activity on
the same day, it says so and suggests pairing them by hand in intervals.icu
(drag the activity onto the planned workout).

A workout ridden a day early or late is still shown as DONE — activities are
fetched three days either side of the window, so a Sunday session done Monday
morning does not read as missed. Only what falls inside the window itself is
*listed* on the outcome side.

### The other activities

Anything not paired to a workout in this block. Three labels:

- **unplanned** — no planned workout at all. A spontaneous ride.
- **executes a foreign plan** — paired to a planned workout this server did
  not create, e.g. one from a coach.
- **executes a planned workout outside this window** — paired to one of this
  server's own workouts that happens to sit outside the dates you asked about.

### The hidden activities

Activities that reached intervals.icu **from Strava** come back from the API as
stubs — an id, a date and a source, nothing else. Strava's API terms do not
allow intervals.icu to republish them. There is nothing to fix on this side;
the review collapses them into a count line rather than printing rows of
blanks.

If you want a ride to be analysable here, it needs to reach intervals.icu from
Zwift, Garmin or a file upload — not from Strava alone.

## get_fitness

```
  date          CTL     ATL    form    ramp  day load
  2026-08-02    36.6    42.9    -6.2    +2.0     121.0
```

- **CTL** — chronic training load, your rolling ~6-week fitness.
- **ATL** — acute training load, your rolling ~7-day fatigue.
- **form** — CTL minus ATL. Positive means fresh, negative means loaded.
  intervals.icu has **no form field**; this is computed here from the two
  numbers above, using the usual convention.
- **ramp** — how fast CTL is climbing. Sustained high values are how people
  dig themselves into a hole.
- **day load** — what that day's training contributed. `0.0` is a rest day.

The change over the window is printed at the end, which is usually the part
worth reacting to: a single day's form says little, a two-week trend says a
lot.

## get_power_curve

Your best average power for each duration over the period, in watts and watts
per kilogram:

```
      5 s    737 W  9.4 W/kg
    1 min    525 W  6.7 W/kg
   20 min    314 W  4.0 W/kg
```

The underlying curve has one point per second; this is downsampled to the
durations people actually talk about. **Durations longer than your longest
effort in the period are left out rather than padded** — if there is no 1-hour
row, you did not ride an hour in that period.

These are bests over the whole period, not from one ride, so they can come
from different days.

## get_activity

One completed activity with its detected intervals — the per-rep actuals:

```
Intervals (13):
   #  label            type      time     avg W  max W  avg HR  cadence
   2                   WORK         3:28    332    334     114       56
```

intervals.icu detects the intervals itself. `WORK` and `RECOVERY` come from
its analysis, not from the plan, which is why the count rarely matches your
planned reps exactly — warm-up and cool-down are counted too.

The `avg HR` column climbing across an interval set while the watts stay flat
is cardiac drift, and it is one of the more useful things visible here.
