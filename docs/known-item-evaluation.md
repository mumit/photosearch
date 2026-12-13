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
