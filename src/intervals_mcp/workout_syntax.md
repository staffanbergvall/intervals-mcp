# intervals.icu workout syntax

The workout structure is written as plain text in `description`. The server
parses the text and builds the workout. Zwift and Garmin receive the parsed
version.

**Write every workout in English** — the name, the block name and any free
text in the description — whatever language you are speaking with the user.
These workouts land in the calendar, in Zwift and on the Garmin head unit, and
they outlive the conversation that created them.

## Basic form

```
- [duration] [target] [cadence]
```

Every step starts with `- `. Example: `- 5m30s 60% 90rpm`

## Duration

| Form | Meaning |
|---|---|
| `1h`, `10m`, `30s` | hours, minutes, seconds |
| `1h2m30s`, `5m30s`, `4m20s` | combined |
| `5'`, `30"`, `1'30"` | short form |
| `500mtr`, `2km`, `1mi` | distance |

**`m` means minutes, not metres.** Metres are written `mtr`.

## Target

**Power**
- `75%` — percent of FTP
- `95-105%` — range
- `220w`, `200-240w` — absolute power
- `Z2`, `Z3-Z4` — power zones
- `60% MMP 5m` — percent of best 5-minute power

**Heart rate**
- `70% HR` — percent of max HR
- `95% LTHR`, `90-95% LTHR` — percent of threshold heart rate
- `Z2 HR`, `Z2-Z3 HR` — heart-rate zones

**Pace (running/swimming)**
- `60% Pace`, `Z2 Pace`
- `5:00/km Pace`, `3:00/100m-4:00/100m Pace`

## Cadence

Goes last: `- 10m 75% 90rpm` or `- 12m 85% 90-100rpm`

## Ramp

```
- 15m ramp 50-75% 90rpm
- 10m ramp 55-40%
```

Both `50-75%` and `50%-75%` work. A descending ramp is written backwards.

## Free ride

`- 20m freeride` turns off ERG and sets no power target.

## Repeats

Either on its own line, or last in a heading:

```
Main set
4x
- 4m 110% 95rpm
- 4m 50% 85rpm
```

```
Main set 4x
- 4m 110% 95rpm
- 4m 50% 85rpm
```

**Leave a blank line before and after the repeat block.** The steps to be
repeated are the ones directly following `Nx`, up to the next blank line.

## Nested repeats are NOT supported

This is the one trap that fails silently — the workout uploads without
objection but comes out shorter than intended.

```
3x
13x
- 30s 112% 100rpm
- 15s 55% 90rpm
- 3m 50% 85rpm
```

The outer `3x` swallows the inner `13x`. The result is **3 rounds, not 39** —
36 minutes instead of 63. The server does not warn.

Write each set out instead:

```
Set 1 13x
- 30s 112% 100rpm
- 15s 55% 90rpm

- 3m 50% 85rpm

Set 2 13x
- 30s 112% 100rpm
- 15s 55% 90rpm

- 3m 50% 85rpm

Set 3 13x
- 30s 112% 100rpm
- 15s 55% 90rpm
```

The rest between sets goes as its own step between the blocks, outside the
repeat.

## Headings and text

Text that does not start with `- ` becomes a heading or comment and does not
affect the workout:

```
Main set — heart rate should reach >162 towards the end
```

Text before the first duration in a step becomes a cue shown when the step
starts: `- Warmup 10m 60%`

Markdown (`**bold**`, `# heading`, tables) is rendered in the display but
ignored when the workout is parsed.

## Complete example

```
Warmup
- 15m ramp 50-75% 90rpm

Activation
3x
- 30s 112% 100rpm
- 30s 50% 85rpm

- 5m 55% 90rpm

Main set — heart rate should reach >162 towards the end
4x
- 4m 110% 95rpm
- 4m 50% 85rpm

Cooldown
- 10m ramp 55-40% 85rpm
```

Source: the intervals.icu Workout Builder Syntax Quick Guide, plus behaviour
verified against the live API on 2026-08-05.
