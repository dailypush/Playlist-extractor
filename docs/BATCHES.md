# Long recording batches

For unattended native operation, use
`python -m playlist_extractor.unattended SOURCE --output RESULTS`.
It runs sequential 500-request batches with 15-minute breaks until completion.
Service/network failures retry after 1, 2, 4, then at most 6 hours; successful
batches reset the backoff. Invalid media remain skipped and logged. Storage
failures and media timeouts pause the current recording and use the same backoff. Completion,
including completion with failed files, stops the runner. SIGTERM/Ctrl+C stops
it and its current batch gracefully. The dashboard shows scheduled resumes.
The Raspberry Pi systemd service uses this mode; ordinary CLI and Docker batch
commands retain their single-run behavior.

The Pi additionally uses `--required-mount /mnt/playlist-videos`: an absent SMB
mount waits one minute without escalating the recognition-service backoff.
A separate NAS timer restores failed mounts when the NAS returns, including
when the Pi boots first after a power outage. See
[NAS recovery](RASPBERRY_PI_RECOVERY.md#nas-startup-after-a-power-outage).

Use a persistent batch for a large folder instead of launching parallel scans.
It runs one recording and one Shazam request at a time, retaining the shared
cache and each recording's original checkpoint/JSON/CSV outputs.
Recordings run newest to oldest by file modification time, with path order used
for ties. Each invocation refreshes this order, including resumed batches and
dry runs; completed recordings are still skipped and partial progress is reused.

```sh
# Inventory total hours and maximum sampling work; no requests or queue writes.
.venv/bin/python -m playlist_extractor batch twitch-pyka --dry-run

# Process/resume, with a cap across the entire invocation (not per recording).
.venv/bin/python -m playlist_extractor batch twitch-pyka --max-requests 500

# Optional time budget, checked between processing steps.
.venv/bin/python -m playlist_extractor batch twitch-pyka --max-requests 500 --max-minutes 60

# Optional background audio preparation; Shazam requests stay sequential.
.venv/bin/python -m playlist_extractor batch twitch-pyka --threaded --max-requests 500
```

The default global cap is 500 new requests per run. Use `--max-requests 0` to
remove it deliberately. Default pacing is three seconds, with no automatic retries
or increase in concurrency. There is no guaranteed safe quota for unofficial
Shazam access. Requests already in flight may finish after a time limit; time
limits are cooperative, not hard process deadlines.
Media probing times out after 120 seconds and each audio extraction after 120
seconds. Timeouts pause the queue and retain saved samples; unattended mode
automatically retries after its error backoff. Repeated timeouts keep the queue
paused for investigation rather than declaring the recording corrupt.

The terminal menu's **8 — Run / resume batch** uses the configured source/output
paths, sample interval, pacing and refinement preference, and asks for the global
request cap. File numbers and queue summaries appear above live per-file progress.

## Optional threaded preparation

`--threaded` uses one background worker to extract and hash the next audio sample
while the main thread checks the cache, waits between requests, recognizes the
current sample and saves results. It keeps at most one sample ahead and processes
one recording at a time. Cache access, requests, progress events and checkpoint
writes remain on the main thread. The three-second request pause and shared
request/time budgets still apply; threading adds no concurrent Shazam requests.

Sequential preparation remains the default, including in Compose, for the
Raspberry Pi Zero 2 target. Enable threading in terminal Settings or launch with
`ui --threaded`. For Docker batches, append `--threaded` to the batch service's
command in compose.yaml. FFmpeg may use its own internal threads; this option
limits preparation jobs, not total OS threads. Performance on the Pi is unverified.

Changing this option reuses the same queue, checkpoints and recognition cache.
Dry runs, export-only and cache seeding do not start preparation workers. On pause
or error, pending preparation is discarded and background FFmpeg is stopped;
only completed recognitions are checkpointed. Some local extraction may therefore
be repeated on resume, without submitting unused prefetched samples to Shazam.
Prefetch errors are raised when that offset is reached, retaining earlier results.

## Queue and recovery

Monitor a background batch with `python -m playlist_extractor watch --output scan_results`.
This read-only TUI can run alongside the scanner. It shows the current activity,
sample progress, request budget, and upcoming queue. Use `f` for failed files,
arrows to scroll, Tab for other batch queues, and `q` to quit the monitor only.
Use `--once` for a plain snapshot or `--once --failed` for skipped-file details.
Optionally filter queues with `--source /path/to/recordings`.

In the monitor, press `p` to browse saved recordings and playlists, including
the current recording's live checkpoint. Enter opens a recording, then opens
song details with timestamps, artist/title, detection counts, review status,
ISRC and versions. `/` searches recordings or songs; `c` clears the search.
Press `d` for the read-only SQLite recognition cache: sample counts, matched
and unmatched results, and paged listings. `/` searches cached result text;
`n`/`p` changes database pages. Enter opens full details; `b`/`q` returns.
These views do not pause scanning, rebuild exports, or make recognition calls.
The cache is shared across recordings and its counts are samples, not songs.

Each batch keeps an append-only `skipped.jsonl` next to its queue with media
failure details, including FFmpeg/ffprobe stderr, timeout/exit code, source path,
timestamp and last sample progress. Previously saved failures are migrated with
the details available from their queue. Service/network failures pause the
batch and are not logged as skipped media. Storage errors reported by FFmpeg or
ffprobe (such as `Host is down`, I/O errors, or inaccessible files), and media
timeouts, go into a separate `retryable.jsonl` log with the same diagnostic fields.
The current recording stays paused and later recordings remain untouched.
Dry runs remain read-only.

`scan_results/batches/<batch-id>/queue.json` stores recording paths, file metadata,
status, recent sample progress, output folders, and the last run's request/cache
counts. Files transition through pending, running, complete, paused or failed.
The queue uses a stable source-folder/settings identity. Request/time budgets
can change between invocations without creating another queue.

- Run the same command again to resume paused files and skip completed files.
- New files are discovered on each invocation. Changed file size/modification
  time resets that file's queue entry and selects its new scanner checkpoint.
- Invalid media are marked failed and skipped. After fixing them,
  use `--retry-failed` to retry unchanged failed entries.
- Old failed entries whose saved diagnostics identify storage errors or timeouts
  are automatically requeued on the next run. Original failure logs, completed
  recordings, cached recognitions and checkpoints are retained.
- Directory enumeration errors abort inventory rather than treating an incomplete
  NAS listing as the complete queue.
- Service, network or storage errors pause the batch immediately. Inspect the
  error and rerun later; it does not hammer the next file or retry automatically.
- Ctrl+C and SIGTERM pause gracefully. A hard kill/power loss can leave an entry
  marked running; it is treated as pending on the next invocation. Per-sample
  checkpoints and the shared cache limit repeated recognition after interruption.
- Completed entries are checked against the scan state embedded in playlist.json
  (or a remaining legacy checkpoint). A valid completed JSON replaces the working
  checkpoint. Older completed checkpoints are migrated when revisited. If a
  checkpoint remains, missing/invalid exports can be rebuilt from it. If the only
  saved JSON is damaged, restore a backup before resuming; it is not silently
  replaced by fresh recognition. The shared batch queue remains for file statuses
  and request budgets; it does not need to hold the individual detection results.

Each invocation reports completed/failed files, new requests and cache hits. A
normal request/time-budget pause exits 0 with queue status `paused`; errors exit 1,
and interruptions exit 130. Inspect queue status to distinguish completion from a
budget pause. Failed files require review before treating the batch as complete.

Batch also accepts `--retry-unmatched --unmatched-min-age-days 7`, with the same
semantics as [single-recording retries](SCANNING.md#revisit-unmatched-samples).
Eligible completed recordings are reopened without changing their identities.
The age cutoff is retained across capped invocations until that retry pass
finishes, including when the minimum age is zero. The global request/time caps
still apply. Unattended service operation does not enable retrospective retries
by default, so deploying this feature continues the existing queue normally.

Queue writes retain immediate phase, extraction-start, saved-sample and lifecycle
updates. Intermediate pacing/recognition activity updates are coalesced within a
five-second window; long operations do not emit a background heartbeat. All
per-sample checkpoints remain immediate. The latest per-recording timing metrics
are attached to the queue on scan exit and shown in the dashboard. Metrics refer
to that invocation, not the cumulative recording history; see the scanning guide
for overlapping timing stages and process-memory limitations.

An OS file lock prevents scans, exports, cache seeding and batches from writing
to the same output simultaneously. Dry runs do not need the lock.
Do not run multiple output folders against Shazam to multiply throughput. Locking
is supported on macOS/Linux, including Docker. Reports can be rebuilt afterward
with `python -m playlist_extractor report`.

## Docker for unattended work

The Compose batch service has no automatic restart policy: a capped or failing
batch should stop instead of immediately beginning another request allowance.

```sh
docker compose --profile batch up --build -d batch
docker compose logs -f batch

# Gracefully pause; queued results persist on the host.
docker compose stop batch

# Resume the same command and saved queue.
docker compose start batch
```

Edit the batch service command in compose.yaml to change budgets. Both input and
results use the same mounts as the terminal service. Avoid running both services
on the same recordings simultaneously. Host paths and container paths select
different checkpoint/queue identities; choose one environment for ongoing work.
