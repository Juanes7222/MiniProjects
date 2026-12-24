# ytdl-core

Batch audio downloader with composite scoring, AcoustID fingerprint verification, and MusicBrainz enrichment.

## Features

* Batch audio downloading capabilities.
* Composite scoring mechanism to ensure high accuracy when selecting tracks.
* AcoustID fingerprint verification for robust audio identification.
* MusicBrainz integration for metadata enrichment and curation.
* Extensible and user-friendly Command Line Interface.

## Requirements

* Python 3.11 or higher.
* FFmpeg (required by yt-dlp and pydub for audio processing).

## Project layout

- [ytdl_core/](ytdl_core/) contains the application and terminal interface.
- [tools/](tools/) contains development utilities and bundled Windows executables.
- [docs/](docs/) contains user guides. [docs/evaluaciones/](docs/evaluaciones/) contains evaluation reports, results and experimental rankers.
- [song.json](song.json) is the main playlist. [playlists/](playlists/) contains additional playlists and their archived revisions.
- [auditoria_song/](auditoria_song/) contains the main playlist audit and pending requests.

## Installation

You can install the package locally using `pip`:

```bash
# Basic installation
pip install .

# Installation with CLI and Developer dependencies
pip install ".[cli,dev]"
```

## Usage

Run `ytdl` or `python -m ytdl_core` to open the interactive launcher. It starts
in review mode. Use `ytdl help` to list commands, `ytdl download --help` for
an example or `ytdl --help` for the full set of options.

## Terminal dashboard

The terminal dashboard is the default for supported commands when both input
and output are terminals. The standard installation includes Rich and Textual.
Use `pip install -e ".[tui]"` to include NVIDIA telemetry.

A command opens its operation directly. Existing flags such as `--file` and
`--dry-run` still work. Use `C` to compare recordings, listen or search for
alternatives.

```bash
ytdl search song.json
ytdl review song.json --active-review
ytdl verify song.json --report json
ytdl audit --output ./downloads
ytdl compare candidate.mp3 reference.flac
ytdl performance --output ./downloads
```

The offline audit writes `selection_audit.json` next to the download state.
See [selection evidence and local evaluation](docs/evaluaciones/FASE6.md) for version checks,
adaptive queries and the limits of the benchmark.

Press `H` in the A/B panel to compare audio fingerprints. See
[audio matching and performance](docs/evaluaciones/FASE7.md) for reference recordings,
resource limits, Kev's low-memory mode and historical metrics.

With Decider or Kev, add `--compare-finalists` to compare two closely matched
publications using local Chromaprint fingerprints. This option is off by
default because it can fetch two temporary YouTube clips. See the
[phase 10 evaluation](auditoria_song/fase10/INFORME.md) for results and limits.

Use `ytdl download song.json --skip-existing` to start a download batch.
Press `W` to cycle through active jobs, waits, failures and the full queue.
Press Enter to follow the selected song while other workers advance. The
[worker dashboard](docs/TERMINAL.md#trabajos-en-paralelo) shows pool limits,
queue lengths, retries and resource pressure.
Press `?` for shortcuts or `Ctrl+P` for commands. Use `ytdl resume` to resume
a stopped dashboard download or `ytdl retry` for failed requests.

Use `--cli` (alias `--no-tui`) for linear output or `--quiet` for unattended runs.
Redirection selects linear output automatically. Explicit `--tui` requires
a terminal. Direct URLs, repair, interactive selection and offline utilities
use linear output. Resume requires the dashboard.

[Guía del panel en español](docs/TERMINAL.md) · [Inicio](docs/inicio.png) · [Comparación A/B](docs/comparacion.png)

## Profiles

Copy `profiles.example.toml` to `profiles.toml` and run:

```bash
ytdl --profile high-quality --file songs.json
```

Explicit command-line options always override profile values.

## Retry queue

Failed songs are saved to `retry_queue.json` inside the output directory. Retry
only those songs with:

```bash
ytdl --output ./downloads --retry
```

Successful retries are removed from the queue automatically. The final summary
shows pending retries, unverified files, and the exact command for the next
recommended action.

## How a batch runs

A batch is a **stage pipeline**. Each stage gets its own pool of threads, sized
against the resource it actually contends for, and hands work on through bounded
queues:

| Stage | Work | Sized against |
| --- | --- | --- |
| search | multi-source search, ranking, decision model | network |
| verify | 90-second partial download + AcoustID lookup | the AcoustID request budget |
| download | full download with candidate fallback | network |
| post | duration/silence checks, tagging, checksums | CPU |

Because the queues are bounded, a slow stage pushes back on the stage feeding it
instead of letting the whole batch queue up behind it. Results are reported as
they finish but returned in the order the songs were requested, so a report for
a large batch is reproducible.

```bash
ytdl --file songs.json --musicbrainz --workers 8
ytdl --file songs.json --stage-workers 12 8 12 6   # search verify download post
ytdl --file songs.json --no-pipeline                # one worker, song at a time
```

## Rate limiting

Remote services publish per-process budgets, and they are enforced by token
buckets that block **only when a request would actually exceed the budget** —
not with a fixed sleep charged to every song. Backoff uses full jitter, so
workers that fail together do not retry together, and `Retry-After` is honoured.

| Service | Budget |
| --- | --- |
| AcoustID | 3 requests/second (published limit) |
| MusicBrainz | 1 request/second |
| YouTube / other search | configurable |

If a service throttles us repeatedly, a circuit breaker opens and widens its
cooldown, letting exactly one probe through once it expires.

`--delay MIN MAX` still adds an extra pause per song if you want it; it is off
by default.

## Decision model

Three decision models, one at a time. They are mutually exclusive, and they are
interchangeable: all three answer the same questions through the same scoring, so
swapping one for another changes which model answers, not what it is asked.

| flag | model | where it runs |
| --- | --- | --- |
| `--kev` | [Kev](https://github.com/jaredpalmer/kev) (`jaredpalmer/kev-4b`) | local server, CUDA |
| `--decider` | [Decider](https://github.com/Mapika/decider) (`Mapika/decider-4b`) | local server, CUDA / Apple Silicon / CPU |
| `--jev` | Jev / TypeSafe | hosted, through Vercel AI Gateway |

```bash
ytdl --file songs.json --kev                     # auto-start a local Kev server
ytdl --file songs.json --decider                 # auto-start a local Decider server
ytdl --file songs.json --kev --decision-questions 20   # faster, fewer questions
ytdl --file songs.json --kev --decision-in-flight 8    # let the server batch more
```

Kev and Decider speak the same endpoint (`POST /v1/systemone`), so switching is a
flag and nothing else. Decider also runs without an NVIDIA card, which Kev does
not; that is the case to reach for it on.

The CLI uses the heuristic unless a provider flag is set. The scored search path
uses recording contract v6. It asks about the main title and the artist’s role,
then checks language, vocals, release and length when the metadata warrants it.
A close comparison presents the two finalists in both orders in one extra
request. Inconsistent or inconclusive votes leave the decision for review.
Four fully evaluated candidates use 8–26 questions per run, including any
comparison. `--decision-questions` sets the budget per run (default 32, minimum
4). Historical v3 payloads remain replayable through the library.

The decision score is a bounded ranking signal. The JSON field
`decision_probability` keeps its historical name for compatibility.
`calibrated_probability` is only populated by a separately trained ranker.
An explicit veto remains in force across automatic fallback attempts.
Release conflicts trigger review when the available evidence cannot resolve them.
The selector keeps Unicode aliases and guest credits, distinguishes reissues
from incompatible releases and checks strong AcoustID conflicts across hits.
Use `--decision-calibration-log` to link selection, outcome and manual feedback
events by `decision_id`. Review events use the log configured for the review session.

`--decision-threshold` and `--decision-runs` apply to whichever model is in use.

`--kev-fused` / `--no-kev-fused` override Kev's fused-kernel probe. By default the
fused Qwen3.5 kernels are installed if missing and then *proven* by running a real
evaluation under a timeout, because some Triton/platform combinations import
cleanly and then never return.

`--jev-runs`, `--kev-runs`, `--jev-threshold`, `--kev-threshold` and `--kev-timeout`
are the former per-provider names. They still work and now say
`--decision-runs`, `--decision-threshold` and `--decision-timeout`; the old ones
warn once and will go away.

The [v6 evaluation](docs/evaluaciones/PREGUNTAS_V6.md) compares adaptive questions with v5
using local Kev and Decider. The [v5 evaluation](docs/evaluaciones/SELECCION_V5.md) includes
the album retrieval experiment, known limitations and replay commands.

The [phase 3 evaluation](docs/evaluaciones/APRENDIZAJE_FASE3.md) covers global rank fusion,
local catalogue recovery, artist-disjoint training, and acceptance calibration.
The CLI uses `artist-index.local.json` when present. Use `--artist-index PATH`
to supply a different catalogue or `--no-artist-index` to skip it. The index
provides title frequencies and album tracks for unresolved searches.

The [phase 4 evaluation](docs/evaluaciones/FASE4.md) includes a portable LambdaMART ranker,
local HDemucs and Whisper checks, and an optional active review queue.
Use `--selection-ranker docs/evaluaciones/modelos/ranker.lambdamart.experimental.json` to try grouped
ranking. Use `--review --active-review` to prioritize uncertain cases and
spread the listening budget across artists. Each feature is opt-in.

## Recording preferences and review

Run a metadata-only heuristic preview with the same multi-source search and
filters used by the downloader. This command never starts a decision server.

```powershell
ytdl --file song.json --dry-run --sources youtube
ytdl --file song.json --decider --decision-calibration-log decisions.jsonl
```

The CLI reads `selection-rules.json` in the working directory when present.
Use `--selection-rules PATH` to select another file. In `--review`, press
`x` to exclude that upload for this artist and song while keeping the file.
Use `a` to record a human confirmation independently of fingerprint verification.
Review also lists unresolved requests without a local file for retry or skip.
Channel feedback remains scoped to the artist and upload after a replacement.
The rules file retains the history of manual decisions and available feature
snapshots. Training uses the latest explicit label per request and recording.
Keep a copy of this file when moving the library. A compatible human calibration
loaded with `--acceptance-calibration PATH` reports `acceptance_probability`
without changing any decision gates.
A rule can look like this.

```json
{
  "Marcos Witt::De Gloria En Gloria": {
    "reject": ["youtube:0O2XfbxNIPc"],
    "album": "Tú y Yo (En Vivo)"
  }
}
```

Optional fields include an exact `youtube_id`, a validated `channel_id`,
YouTube Music `artist_id`, MusicBrainz `recording_id`,
an `accept` list of confirmed recordings and a `language` code such as
`es`. A pin or confirmation overrides automatic metadata filters, including
the album preference. A rejection wins over a pin. Without an exact album
match an album rule leaves the request for review. Preferences are scoped to
the artist and song. A rule never replaces an existing file on its own.

For language checks install `pip install ".[language]"` and supply
`--language-model PATH` pointing to a local multilingual faster-whisper
directory. If the requested language is missing from metadata, the downloader
checks two separate voiced intervals in a partial clip before downloading the
whole file. Both must agree with the request at 0.75 or higher. Without a
usable model or enough voice evidence the candidate remains unconfirmed.
This feature can abstain frequently on music.

For a stricter check, `--audio-models DIR` separates vocals and estimates
language on up to 90 seconds of audio. The folder must contain
`hdemucs_high_trained.pt` and a complete local `whisper-small` model.
`--audio-python PATH` runs inference with a separate interpreter.
`--audio-language es` sets a default for vocal tracks. Per-song language rules
take precedence. An optional `reference_audio` rule points to a trusted local
recording for a Chromaprint comparison and requires `--audio-models`.
Missing or inconclusive required evidence sends the candidate to review.
Use `--skip-fingerprint` to disable the separate AcoustID lookup when using
local audio only. A metadata dry run never inspects audio.

See [the evaluation notes](docs/evaluaciones/PRUEBAS_SELECCION.md) for the replay tool, training
format and measured limitations.

### Unresolved titles and possible playlist errors

Use `--deep-search` with YouTube to browse an artist's releases when a
regular search lacks a confident match. This is optional because the first
scan can make one request per release (up to 40) plus artist lookups.
The downloader caches complete scans for 30 days. A track must match the
lead artist's name and ID. An album name or part of a medley can explain
a missing title without authorizing a substitution.

```powershell
ytdl --file tests/pending_songs.json --dry-run --sources youtube --deep-search
python -m tools.review_titles tests/pending_songs.json --playlist song.json --hint "musica cristiana"
```

The second command also searches by title and reports other credited artists
from your playlist, including possible duplicates. These suggestions never
enter the download queue. See the [seven-song review](docs/evaluaciones/REVISION_PENDIENTES.md).

## Downloads

```bash
ytdl --file songs.json --fragment-concurrency 8
ytdl --file songs.json --use-aria2c
```

Both were measured on this project and **neither is a speed-up as configured**:

- `--fragment-concurrency` is **inert**. With the configured YouTube player
  clients, yt-dlp is offered audio as a single progressive HTTPS file (measured:
  format 251, webm/opus, no fragments), so there is nothing to fetch
  concurrently. It applies if a format ever arrives segmented.
- `--use-aria2c` was **75% slower** on a ~450 KB/s link (22.3 s vs 12.7 s for the
  same file, consistent across repeats). Splitting one connection's worth of
  bandwidth across eight costs more in connection setup than it recovers. It is
  the right tool where a single connection is throttled or latency is high, and
  the wrong one on a slow pipe — so it is off by default.

The knobs exist because they cost nothing when unused and are the first thing to
reach for when the situation changes. Neither is presented here as a win.

## Caching

Candidate lists, MusicBrainz/iTunes metadata, cover art and AcoustID verdicts are
cached under `~/.cache/ytdl`, each with its own TTL. Re-running a batch, retrying
failures, and re-verifying a library all reuse them. `--no-cache` bypasses this,
and `YTDL_NO_CACHE=1` disables it permanently.

Set `YTDL_CACHE_DIR` to move the cache elsewhere.

## Albums

An artist's songs are usually one album. Once any of them resolves to a MusicBrainz
release, the rest are answered from that release's tracklist — two throttled
calls for a whole album instead of one per song, and an exact tracklist rather
than a search-ranked guess.

## License

This project is licensed under the MIT License.
