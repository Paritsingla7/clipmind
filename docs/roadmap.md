# Roadmap: clipmind × SheeshifyClipz

clipmind and [SheeshifyClipz](https://github.com/SheesshhOfficial/SheeshifyClipz) are two stream clippers built by
two friends. Each is strong where the other is weak. This roadmap lists what clipmind takes from SheeshifyClipz,
what SheeshifyClipz could take from clipmind, and new ideas for both, in the order they are built.

SheeshifyClipz has no licence yet, so no code is copied from it: clipmind rebuilds the *ideas* in its own code.

## Where each one stands

| | clipmind | SheeshifyClipz |
|---|---|---|
| Finding moments | loudness, chat spikes, YouTube "most replayed"; live streams and their DVR | loudness, on-screen motion, speech density, hype words |
| Clip edges | fixed: N s before the peak, M s after (can cut mid-sentence) | the AI picks the first and last sentence; the code checks the answer |
| Getting the video | audio first, then only the kept moments | the whole video (its downloader can fetch a section, unused so far) |
| Speech to text | AssemblyAI (cloud) or Whisper (local) | Whisper (local; GPU, or slower on CPU) |
| AI | Mistral only | 10 providers + any compatible server |
| Non-gameplay screens | not detected | detected (facecam overlay missing, or a big face = camera shot) |
| Captions | one style, fully adjustable | 8 named styles with bundled fonts |
| After clipping | approve / reject, and scoring learns from it | full editor: trim, fix words, layout, overlays |
| Output | mp4 + json | mp4, thumbnail, srt, description, hashtags, version history |
| Platforms | Linux (tested); Windows and Mac packaged, untested; releases with CI | Windows (Python backend mostly portable) |
| Web security | none (local only) | rejects requests from other sites |

## Plan (built in this order)

Each step is its own branch, stacked on the one before, with tests and docs. Status is kept up to date here.

| # | Step | Idea from | Why | Status |
|---|---|---|---|---|
| 1 | **Request guard**: refuse requests whose Host or Origin is not this app | SheeshifyClipz | any website open in your browser could otherwise call the app's API (start jobs, read keys status, delete streams) | done |
| 2 | **Any AI provider**: Mistral, OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek, xAI, Ollama (local, free) | SheeshifyClipz | users bring the key they have; Ollama needs none | done |
| 3 | **Sentence-exact edges**: the AI picks the first and last sentence of each clip; the app checks it still holds the peak and fits the length | SheeshifyClipz | clips no longer start or end mid-sentence | planned |
| 4 | **Gameplay-only filter**: moments on "starting soon", break or camera-only screens are dropped | SheeshifyClipz | fewer wasted renders and AI requests | planned |
| 5 | **Caption styles**: named presets (bold pop, clean, boxed, neon...) on top of the existing caption settings | SheeshifyClipz | one click to a known look | planned |
| 6 | **Publish kit**: every approved clip also gets an `.srt`, a description with hashtags, and a thumbnail | SheeshifyClipz | ready to upload by hand or by a script | planned |
| 7 | **Watch channels**: a list of channels; when one goes live, a live job starts by itself | new | hands-off clipping | planned |
| 8 | Version 0.3.0, packages built and tested locally | — | — | planned |

## Ideas for later

Written down so they are not lost; none are being built yet.

- **Learn from real views.** Read the public view counts of posted clips and teach the scorer what performs, not only what was approved.
- **Copyright music warning.** Flag, mute or duck in-game radio and background music that triggers Content ID.
- **Don't cut the punchline.** Extend the end until the laugh or reaction dies down.
- **Reaction zoom.** A short punch-in on the facecam at the peak.
- **Streamer profiles.** Remember each channel's facecam box, loudness and names, so the next stream is faster and more accurate.
- **Safety check.** Skip moments that would get a channel a strike (adult venues, explicit scenes).
- **Duplicate catcher.** The same moment clipped twice, in one stream or across streamers.
- **Multi-POV.** One event from two streamers, synced into a split screen (GTA RP).
- **Best-frame thumbnails.** The frame with the biggest reaction.
- **Bilingual captions.** Hinglish with a small English line under it.
- **Editor.** Trim, fix words and change the layout of one clip before approving it (SheeshifyClipz has a good one).

## What SheeshifyClipz could take from clipmind

- **Audio first, sections only.** Analyse from the audio track, then download only the kept moments: about 300 MB
  instead of roughly 5-12 GB for a 6-hour stream (estimate).
- **Chat and "most replayed".** The strongest free signals for finished streams.
- **Live clipping with DVR catch-up**, instead of recording the next N minutes and then processing.
- **Learning from reviews.** Approve / reject teaches the scorer.
- **Cloud speech to text** as an option, so it runs well without an NVIDIA GPU.
- **Linux and Mac**, and releases built and tested by CI.
- **A licence** (MIT, like clipmind), so the two can share code.
