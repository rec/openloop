# 🌀 `openloop`: A simple bilingual static website builder 🌀

An HTML website with a looping video introduction. Click the video to reveal
French text when the browser's preferred language is French, or English otherwise.

Run `uv run build.py` to generate the site in `build/`, then open
`build/index.html` in a browser. The build directory is ignored by Git.

## Content

- Edit `en/index.md` and `fr/index.md` for the introduction text.
- All Markdown files are embedded in `build/index.html`. Matching filenames
  such as `en/rouen.md` and `fr/rouen.md` are allowed.
- Link to `[History](history.md)` within the same language, or
  `[Français](../fr/rouen.md)` across languages. JavaScript switches the visible
  page without changing the URL or adding browser history. Refreshing starts
  at the video again. External links work normally.
- Markdown supports paragraphs, `#` through `######` headings, `* item` bullet
  lists, `1. item` numbered lists, and `[label](URL)` links. Put each list item
  on its own line. Relative links to `.md` files become internal navigation.
- Embed a published recording with `!player[size-probe-arch]` on its own line.
  Use the last part of the player's URL inside the brackets. The player
  loads when its section opens and stops when the visitor leaves that section.
- Put fixed assets in `assets/`. They are copied into `build/` with the same
  relative paths when missing or when their source timestamp is newer.
  The template is excluded from copying.
- Edit `assets/index.tmpl.html` to change the shared layout. It uses Python
  the Python `str.format` placeholder `{pages}`. Literal CSS and JavaScript
  braces must be doubled.
- The introduction plays `assets/open-loop.mp4` automatically, muted and looping.

Run `uv run build.py --sync` to build and then upload the generated site over SSH
to `root@server.swirly.com:~ax/public_html/loop/`, with owner and group `ax:ax`.

To publish a recorded session, install FFmpeg with `libmp3lame` and use:

```sh
uv run scripts/mp3.py /path/to/recs/session --bitrate 160
```

The command names the show from the session's UTC start time using nmr,
encodes the master audio locally with silence between recordings, and uploads
the MP3 to the public `axto` Hetzner bucket using your existing AWS credentials.
It publishes the player separately at `https://ax.to/loop/<show-name>`.
The bitrate defaults to 160 kbps. Only the MP3 and player files are uploaded.
Converted MP3s are kept under `.mp3-cache/<show-name>/` and reused when the
source recordings, sample spans, and bitrate match. Add `--no-upload` to build
the MP3 locally and print its path without publishing audio or HTML.
To refresh an already published player's HTML without re-encoding or uploading
its MP3, run the same command with `--player-only`.
To share a specific playback position, append `?t=1:23:45` (hours, minutes,
seconds) to the player URL. Visitors can press Play to begin at that position.

Run `uv run scripts/player_stats.py` for Size Probe Arch's page loads, play
starts, and recorded listening times. Pass a different player's URL slug
to report on that show. The command uses the existing SSH access to
`server.swirly.com`. It counts retained Apache logs and anonymous play and
stop events. Repeat visits and plays count separately. Total listening time
includes checkpoints and stops that reached the server. Per-stop statistics
use the full duration recorded by each stop.
Publishing also generates a waveform from the MP3 and uploads it with the
player. To try the waveform locally, run the session command with `--preview`
and open the printed file URL. The generated player, waveform, and MP3 are
saved in `previews/<show-name>/`. This mode makes no uploads or feedback requests.

The input is a recs session directory containing `session-record.jsonl` and its
master audio files. The command uses a named master/main track if available,
or the highest stereo channel pair on an unnamed mixer. It requires one
unambiguous master stream using one sample clock. It joins master recordings in
sample order, trims repeated overlap, and starts at the first master sample.
See [public player setup](plan/auth.md#public-player-feedback-on-axto) for the
one-time Apache setup needed for feedback.
