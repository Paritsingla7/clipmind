# clipmind

Give it a YouTube stream link, live or finished. It finds the moments worth clipping, scores each one 0–10, renders the ones above the threshold as vertical Shorts with captions, and shows them on a review page where you approve or reject them.

## Run it

```bash
cd clipmind
.venv/bin/python -m clipmind serve          # web app on http://127.0.0.1:8765
.venv/bin/python -m clipmind run <url>      # one stream, no UI, prints the scored clips
```

You can also run it in Docker: `docker compose up -d --build`. The image is CPU-only, with Python, ffmpeg and node, and stores its data in `./data`.

The API keys are read from `../.env`, the file that sits next to this folder:

```
MISTRAL_API_KEY=...       # judge + titles + Hinglish romanization
ASSEMBLYAI_API_KEY=...    # speech-to-text with word timings
```

## How it decides

1. **Cheap signals over the whole stream** (no AI cost):
   - **Audio:** loudness compared with the streamer's own rolling 3-minute baseline. A jump of +10 dB or more counts as a shout.
   - **Chat:** messages per 10 s against the rolling median. Anything 2.5× or more counts as a spike. Hype words ("clip it", "LOL", "bhai", 😂) count extra, and the spike is shifted 6 s earlier because chat reacts late.
   - **"Most replayed"** heatmap, for finished videos only.
2. **Candidates:** the strongest peaks, at least 45 s apart. Each clip runs from 28 s before the peak to 14 s after it.
3. **Understanding** (candidates only, never the whole stream):
   - **AssemblyAI** transcribes every candidate in **one** upload. Local faster-whisper is the fallback.
   - Hindi is romanized to Hinglish (`क्या बात है` → `kya baat hai`).
   - **Mistral** (`ministral-14b`) scores each clip 0–10, writes a title in the streamer's language and gives a one-line reason.
4. **Final score** = 0.4 × signal strength + 0.6 × AI score. A score of **6.0 or more** means the clip is kept and rendered. Everything else is listed under "All candidates" without being rendered.
5. **Render:** 1080×1920.
   - If a facecam is found, gameplay goes on top and the facecam is enlarged below it. The webcam is found by locating a face that stays in the same corner across 12 sampled frames. Its exact rectangle comes from the overlay's borders, which stay sharp over time while the gameplay moves.
   - If there's no facecam, the gameplay is centred over a blurred copy of itself.
   - Captions are burned in word by word.

For finished streams, only the audio and chat are downloaded for analysis. Full-quality video is fetched **only for the kept moments**.

Live mode records the stream in 10-second chunks and keeps only the last 20 minutes on disk. It reads live chat and runs detection every 15 s, so clips appear while the stream is still going.

**Re-render clips** (job menu): rebuilds a finished stream's kept clips from the saved transcripts using the current layout and caption code. Nothing is downloaded again except the video sections.

## Review → hand-off

Clicking **Approve** copies the clip and a JSON file into `data/approved/`. The JSON holds the title, tags, score, transcript and source link. Uploading is out of scope here: that folder is the hand-off to the upload side.

## Tuning

Every number above is a setting in `src/clipmind/config.py`. You can override any of them through the environment, using `__` for nested settings. For example:
- `CLIPMIND_SCORE__THRESHOLD=7`
- `CLIPMIND_DETECT__PRE_S=35`
- `CLIPMIND_TRANSCRIBER=whisper`

## If YouTube says "confirm you're not a bot"

Many clip downloads in a row can trigger YouTube's bot check. The app pauses between clips and waits it out (1, 3, then 7 minutes). Any clips still missing can be fixed with the **Render missing** button. If the check keeps happening, set `CLIPMIND_YTDLP_COOKIES_FROM_BROWSER=chromium` to download with your logged-in browser session. This is off by default because it uses your Google account.

## Free-tier limits this is built around

- **Mistral:** this key allows 2 requests/min on `ministral-*`. Candidates are batched 8 per request, and one rate limiter is shared by all jobs.
- **AssemblyAI:** the account has $50 of free credit. A typical stream sends about 30 minutes of candidate audio, which costs a few cents.
- **YouTube:** live chat and downloads go through yt-dlp and the web chat endpoint, so no API quota is used.
