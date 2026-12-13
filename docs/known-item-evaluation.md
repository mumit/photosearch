# Known-item search evaluation

Use `photosearch eval known-items` to measure finding a specific photo or a particular moment in a video. Define each
target before searching. Keep the task and trial files in your private data folder if they identify personal media.

```bash
uv run photosearch eval known-items data/known-items.json
uv run photosearch eval known-items data/known-items.json --trials data/known-item-trials.json
```

The tasks file is a JSON array. Each task needs a unique `id`, a fixed first `query`, and the target's indexed `uuid`.
For a video moment, add `moment` with the inclusive start and end in seconds. For example:

```json
[
  {"id": "picnic", "query": "picnic under the big tree", "uuid": "PHOTO-UUID"},
  {"id": "singing", "query": "kids singing after the cake", "uuid": "VIDEO-UUID", "moment": [10, 15]}
]
```

The report runs the fixed queries through plain PhotoSearch and returns one-based hit ranks and success@10 (the fraction
of tasks with a correct hit in the first ten). A result for the right video counts only when the suggested playback
time is in range. A video result that opens at its poster counts as second zero. `item_rank` and `result_seconds` show
what the ranking found even if it missed the moment. A null rank means the target did not qualify within `--depth`
(default 24). This automated ranking does not measure how a person uses the tools.

## Timed comparison protocol

- Agree on the library, accessible photos and videos, tools and versions, devices, and a single per-task time limit.
  Verify every target is present in every tool before inviting participants. Use a mix of photos and video moments,
  and tasks with similar-looking alternatives. Set aside separate tasks for practice.
- Prepare the same brief and initial query per task for every tool. Give the participant enough detail to recognize
  the target and keep its ID and time range with the observer. Start each task from the same blank search state.
- Have each participant do each matched task once in each tool. Assign roughly half of the participants to each tool
  order for two tools, and balance the order across participants for more tools. Shuffle task order and schedule the
  second pass separately to reduce recall. Keep trial order with your study notes and examine order effects before
  interpreting the pooled results.
- Start the timer when the participant sees the brief. Use the fixed query for the first ranked results, then let the
  participant use the tool normally. Record the target's one-based rank on the initial result list, in reading
  order, up to the same depth in every tool. Use null when it misses, including when a video result points outside
  the agreed moment. A result without a suggested timestamp starts at zero for ranking purposes.
- Stop the timer once the participant opens the correct photo or locates the agreed moment in the opened video.
  Count changes to the submitted query or search filters after the first search. Record unsuccessful attempts at the
  time limit. An observer can use these same rules in any tool, including Apple Photos or Finder.
- Use the same anonymous participant and task IDs in each tool. Enter one record per participant, task, and tool.
  The report counts misses in success@10 and reformulation summaries and uses successful opens for median time to
  open. Matched summaries include only participant/task pairs present in both tools. The paired time difference
  uses pairs that opened the target in both and subtracts tool A's time from tool B's.

Example trial file format with illustrative values:

```json
[
  {"participant": "p1", "task": "picnic", "tool": "PhotoSearch", "rank": 2, "opened": true, "elapsed_seconds": 14, "reformulations": 0},
  {"participant": "p1", "task": "picnic", "tool": "Other tool", "rank": null, "opened": false, "elapsed_seconds": 90, "reformulations": 3}
]
```

## A first 40-task comparison

Use this as a study plan. The numbers below are targets for a future comparison. The
[small demo pilot](../FINDINGS.md#known-item-search-pilot) used visible thumbnails to write queries.

Prepare 40 distinct targets across consenting libraries. Choose a primary category for each, even when
categories overlap. Ask the owner for a natural description from memory before showing any candidate.
Have the observer confirm the target privately. Replace targets missing from one index before the first
timed session and report how many were missing, by tool and reason.

| Tasks | What to ask for | Include |
|---:|---|---|
| 8 | A particular everyday scene | Repeated events, similar shots and near misses |
| 6 | A person at a place | Accents, multiple names and different writing systems where available |
| 6 | An exact phrase | Signs, invitations, a date printed on a document, a word like “Videos” |
| 6 | A date or season | Year boundaries, a corrected scan date and a known day |
| 6 | A description in another language the participant speaks | Keep the same initial language across tools |
| 4 | A visible moment in a video | A later frame unrelated to the poster |
| 4 | A sound in a video | An agreed interval that does not include the poster |

Use the same Mac and comparable media access. Include Apple Photos and an open-source tool that can
index the same items. Record Mac model, memory, macOS and tool versions, model settings, available
originals, cold start, index duration, disk growth and whether each index was complete. Keep setup time
separate from retrieval. Use a 60-second limit in this study and record each timeout as an unsuccessful
attempt at 60 seconds. Split long sessions into short blocks. No participant needs to share their library,
queries, target IDs or trial file outside their Mac.

### Reading the results

Use the matched rows in the trial report. Also calculate the following from the private trial file, using
the same participant/task intersection for both tools.

- Report the fraction opened within 60 seconds, including failures in the denominator. Keep this separate
  from success@10, which measures initial ranking.
- For pairs where both tools succeeded, show each tool's median and 90th percentile time to open. For the
  90th percentile use the sorted value at one-based position `ceil(0.9 × count)`. Report the number of pairs.
  Calculate relative time saved as `1 − median(Photosearch) / median(comparison tool)`. Leave it undefined
  for a zero denominator or no paired successes.
- Show results per participant, by language, and by tool order. Identify any task types too sparse for a
  conclusion. Keep examples anonymous. Document missing pairs and include reformulations on failed attempts.

The initial goal is at least 20% lower median time on paired successes with no drop in the fraction opened
by the deadline. Treat a small study as a way to choose the next improvement. Replicate it on other libraries
before making a general claim.

### Was rediscovery welcome?

After the timed tasks, offer an optional browsing session without a time target. Let the participant stop
at any point. Ask “Did you find something you were glad to see?” and “Was there anything you'd rather not
see again?” Record each answer separately, including skips. Ask whether it was clear how to mute a reminder,
undo the change and tell what a guest would see. Do not record the screen or collect photo content.
A participant who simply enjoyed a memory and closed the page had a successful session.
