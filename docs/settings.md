# Settings page

## Problem

Every knob lived in `config.py` and environment variables: fine for a developer, unusable for the person using the
app. Some things a user would reasonably change were not settings at all:
- caption style (words per line, highlight colour, all caps, position);
- facecam behaviour (how many clips to try, forcing the blurred layout).

Two settings (`max_workdir_gb`, `keep_source_hours`) were never read by anything.

## Principles

1. **One source of truth, and it drives the page.** The pydantic settings model carries everything the page needs
   for each field: label, help text, group, *advanced* flag, unit, allowed range/choices, *needs restart*, *secret*.
   The page is generated from that schema. Adding a setting means adding one annotated field, and it appears on the page,
   validated, with no UI code. A test fails if a field lacks a label, help text or group, so nothing slips in undocumented.
2. **Validated as a whole before anything is saved.** Ranges are enforced on every field, and so are cross-field rules:
   - the scoring weights sum to 1;
   - title ideal min ≤ ideal max ≤ hard max;
   - clip length within the YouTube Shorts limit;
   - enough labels for both classes.

   An invalid save is rejected with a message on the exact field. Nothing half-applies.
3. **Clear precedence, shown per field.** Built-in default → environment / `.env` → **saved in the app** (highest).
   Every field shows where its value comes from and can be reset, which removes the saved value.
4. **Safe to change while running.** New jobs use the settings as they are when the job starts. A running job keeps
   the settings it started with, so one stream is never processed half-old, half-new. The shared parts are updated on save:
   - the AI rate limiter;
   - YouTube cookies;
   - the learned scorer, whose starting point depends on the scoring weights.

   Only host, port and data folder need a restart, and the page says so.
5. **Resilient storage.** Saved values go to `data/settings.json`, holding *only* what differs from the defaults. Writes
   are atomic and keep the previous file as `settings.json.bak`. If the file is unreadable or invalid, the app still
   starts on defaults and the page shows the problem.
6. **Secrets stay secret.** API keys are write-only on the page: it shows *set / not set* and offers a **Test** button
   that makes a cheap authenticated call. A key is written to the `.env` that already defines it, else to
   the keys file: `.env` in the app folder, or `CLIPMIND_KEYS_FILE` (Docker sets `/data/.env`, so keys survive
   rebuilds). Mode 600, never into `settings.json`, never returned by the API. `.env` files read, later wins: the
   older shared `../.env`, `./.env`, the keys file.
7. **Docker-aware.** Settings that cannot work in a container (browser cookies) carry a warning on the page there.

## Structure (groups on the page)

| Group | Contains |
|---|---|
| Clips & scoring | threshold, clip length before/after the peak, max moments per stream, spacing, signal vs AI weight |
| Moment detection | loudness jump, chat spike, chat delay, warm-up, signal weights *(baselines and windows are advanced)* |
| Captions | font, size, words per line, characters per line, all caps, text/highlight colours, outline, position |
| Layout & facecam | use facecam, gameplay share, clips to try, max face size *(advanced)*, output size *(advanced)*, encoder, quality, fps |
| YouTube titles | on/off, options per clip, ideal length, name early, streamer name aliases |
| Learning from reviews | on/off, labels needed, exploration clips, judge examples *(statistics are advanced)* |
| Live streams | catch-up and how far back, chunk/buffer/poll *(advanced)*, max hours, stall restart |
| Speech & AI | API keys, transcriber, Whisper model/device, Mistral model, requests per minute, batch size |
| Downloads | pause between clips, browser cookies, max video height |
| App | host, port *(restart)*, data folder *(read-only, set by environment)* |

Live settings move into their own group (`CLIPMIND_LIVE__…` in the environment). So do captions and facecam/layout.

## Market check

- **Basic / Advanced toggle:** Sonarr/Radarr and OBS. Rarely needed knobs stay out of the way.
- **Unsaved-changes bar, per-field reset, "restart required" notice:** Sonarr, Home Assistant, VS Code settings.
- **Schema-driven forms:** react-jsonschema-form, VS Code's `contributes.configuration`. The UI comes from the
  settings definition, so the two can't drift apart.
- **Write-only secrets with a test button:** most integrations pages (Home Assistant, Grafana data sources).

## The AI guidelines are editable too

The judge's guidelines and the title-writing rules are advanced text settings, so they can be changed without
touching code. Only the guidance is editable. The **reply format** (the JSON the parser and the local title checks
depend on) stays in code and is always appended, so an edit can change *what* the AI looks for but can't break parsing.
Placeholders such as `{pre_s}` or `{ideal_max}` are filled by plain replacement, not `str.format`, so stray braces in
an edit are harmless. **Restore built-in default** brings back the shipped text.

## What used to be hardcoded and is now a setting

- **Captions:** words and characters per line, line-break pause, all caps, text and highlight colours, highlight size,
  outline, and height with and without a facecam.
- **Facecam:** on/off, how many clips to look in, face consistency, and the largest face that still counts as a webcam.
- **Video:** audio bitrate.
- **Detection:** minimum moment strength.
- **Live catch-up:** parallel downloads.
- **Whisper:** Hinglish hint.
- **AI:** judging guidelines and title guidelines.

Two settings were removed because nothing read them: `max_workdir_gb` and `keep_source_hours`.

The live and download settings moved into their own sections (`live.*`, `downloads.*`), so in the environment they
are now `CLIPMIND_LIVE__…` and `CLIPMIND_DOWNLOADS__…`.

## Out of scope (for now)

- **Per-streamer profiles** (a different threshold or caption style per channel). Streamer names (aliases) are the only per-channel setting.
- **Moving the data folder from the page.** That would need a data migration; it stays an environment setting.
- **Accounts or authentication.** The app listens on 127.0.0.1 only.
