<p align="center"><img src="src/clipmind/web/icon.svg" width="96" alt="clipmind icon"></p>

<h1 align="center">clipmind</h1>

<p align="center">
  <b>Paste a YouTube stream link. Get ready-to-post vertical Shorts of its best moments.</b><br>
  Live or finished streams · facecam layout · word-by-word captions · YouTube titles · English and Hinglish
</p>

<p align="center">
  <a href="https://github.com/Paritsingla7/clipmind/releases/latest"><img alt="Download" src="https://img.shields.io/github/v/release/Paritsingla7/clipmind?label=download"></a>
  <a href="https://github.com/Paritsingla7/clipmind/actions/workflows/checks.yml"><img alt="checks" src="https://github.com/Paritsingla7/clipmind/actions/workflows/checks.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-blue"></a>
</p>

<p align="center"><img src="docs/images/shorts.jpg" width="720" alt="Three Shorts made by clipmind from a CarryMinati stream: gameplay on top, the facecam below, Hinglish captions word by word"></p>

clipmind watches a stream for you:
1. It finds the moments worth clipping: shouts, chat spikes and the parts viewers replayed most.
2. An AI judge scores each moment 0–10.
3. The best ones become 1080×1920 Shorts: gameplay on top, the streamer's facecam below, and captions word by word.
4. Each gets a searchable YouTube title.
5. You approve or reject them in a review page. Approved clips land in a folder, ready to upload, or clipmind posts them to your YouTube channel and Instagram for you. Every verdict, and later every clip's real views, teaches the scorer what works.

It runs on your own computer. All you need are two free API keys.

<p align="center"><img src="docs/images/clips.jpg" width="900" alt="The clipmind review page: streams on the left, scored clips with titles on the right"></p>

## Quick start

**1. Get two free API keys:**
- **Mistral** judges clips and writes titles: [console.mistral.ai/api-keys](https://console.mistral.ai/api-keys).
  Already have another AI key? OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek and xAI work too, and
  [Ollama](https://ollama.com) runs on your own computer with no key (Settings → Speech & AI → *AI provider*).
- **AssemblyAI** turns speech into text: [assemblyai.com/dashboard/api-keys](https://www.assemblyai.com/dashboard/api-keys).

**2. Install and open clipmind.** Pick one:

| | How | Needs |
|---|---|---|
| **Windows** | Download `clipmind-<version>-windows.zip` from **[Releases](https://github.com/Paritsingla7/clipmind/releases/latest)**, unzip, double-click **`start.bat`** | [Docker Desktop](https://www.docker.com/products/docker-desktop/) |
| **Linux** | Download `clipmind-<version>-linux.tar.gz` from **[Releases](https://github.com/Paritsingla7/clipmind/releases/latest)**, unpack, run **`./install.sh`**, open **clipmind** from your app launcher | Python 3.11–3.14, ffmpeg, Node.js |
| **From source** (Linux / Mac) | `git clone https://github.com/Paritsingla7/clipmind.git && cd clipmind && ./start.sh` | Docker, or Python + ffmpeg + Node.js ([below](#run-from-source)) |

clipmind opens in its own window and adds a **clipmind icon**: on Windows, to the Desktop and the Start menu; on Linux, to the app launcher. **Closing the window stops it.**

**3. Paste the keys:** go to **Settings → Speech & AI**, then press **Test** on each.

**4. Start clipping:** paste a stream link on the Clips page and press **Clip it**. Clips appear as they're ready. Approve the good ones: each goes to `data/approved/` as an `.mp4` plus a `.json` file with its title, tags and transcript.

**Updating.** clipmind checks for a new version once a day (nothing about you is sent) and says so at the top
of the Clips page. From 0.5.0 on, **Update now** does the rest: it downloads the new version, checks it, keeps
your clips, settings and keys, and opens clipmind again; if the new version won't start, the old one comes back.
It waits while a job is running. Turn the check off under **Settings → App**. Coming from 0.4.0 or older, update
by hand once: Linux, run `./install.sh` from the new download; Windows, unzip the new version and copy your old
`data` folder into it.

## Features

- **Live and finished streams.** A live job also clips the part that aired before you started it, up to 6 hours back.
- **Watch channels.** List your favourite streamers; when one goes live, clipping starts by itself.
- **Whole sentences.** Each clip starts at its setup and ends right after the payoff, never mid-sentence.
- **Gameplay only.** Moments on a menu, map, "starting soon" or BRB screen are skipped before rendering.
- **Cheap first, AI second.** It scans audio loudness, chat speed and the *most replayed* graph for free. Only the shortlisted moments go to the AI.
- **Facecam layout.** It finds the webcam overlay by itself and puts it under the gameplay. Without a webcam it uses a blurred background instead.
- **Captions word by word**, in English or Hinglish written in Roman script (`kya baat hai`), in ready-made styles (bold pop, headline, clean, boxed, neon, minimal) with their fonts included, or your own font and colours.
- **YouTube titles:** the streamer's searchable name first, then the game and what happens, with 2 alternatives you can switch to with one click.
- **Ready to post.** Every approved clip comes with a description that credits the streamer, hashtags, subtitles and a thumbnail.
- **Posts for you (optional).** To your own YouTube channel and Instagram account, one at a time with a daily limit, then shows each clip's views, likes and comments.
- **Any AI.** Mistral by default; OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek, xAI, or Ollama on your own computer with no key.
- **Learns from you and from views.** Approve and reject verdicts, and how posted clips actually do, train a personal scorer. It switches on only once it beats the default rule.
- **Everything adjustable** on a Settings page: threshold, clip length, caption style, layout, title rules, detection and the AI's guidelines.
- **Free-tier friendly**: requests are batched and rate-limited. Finding clips uses no YouTube API quota; only posting does, from your own project.

<p align="center"><img src="docs/images/settings.png" width="760" alt="The Settings page: caption style"></p>

## Run from source

**With Docker** (any OS):

```bash
git clone https://github.com/Paritsingla7/clipmind.git
cd clipmind
./start.sh          # Windows: start.bat
```

The first start builds the image, which takes a few minutes. Your clips, settings and keys live in `data/` and survive rebuilds.

**Without Docker** (Linux / Mac): needs Python 3.11–3.14, ffmpeg and Node.js. YouTube downloads use Node.

```bash
# Arch: sudo pacman -S ffmpeg nodejs   Ubuntu/Debian: sudo apt install ffmpeg nodejs python3-venv   Mac: brew install ffmpeg node
git clone https://github.com/Paritsingla7/clipmind.git
cd clipmind
python3 -m venv .venv
.venv/bin/pip install -e .                  # NVIDIA GPU for local Whisper: -e '.[gpu]'
./start.sh                                  # runs this checkout directly because .venv exists
.venv/bin/python -m clipmind run <url>      # or: one stream, no UI, prints the scored clips
```

**Launcher details:**
- `start.sh` runs the app directly when `.venv` exists, and Docker otherwise. Force one with `CLIPMIND_LAUNCH=native` or `=docker`.
- Clicking the icon while clipmind is open just shows the window.
- Closing the window stops the app and every download, recording or render it started. A job cut off this way shows as *interrupted*. To keep clipmind running in the background, set `CLIPMIND_KEEP_RUNNING=1`.
- To use another port, set `CLIPMIND_HOST_PORT`.

**Keys and Docker details:**
- Keys pasted on the Settings page are saved to `.env` (`data/.env` in Docker), mode 600, and never committed. You can also copy `.env.example` to `.env`.
- Docker on Linux runs as your user, so the files in `data/` belong to you.
- The image runs on the CPU. Speech-to-text runs on AssemblyAI, and rendering is ffmpeg on the CPU.

## How it decides

1. **Cheap signals over the whole stream** (no AI cost):
   - **Audio:** loudness compared with the streamer's own rolling 3-minute baseline. A jump of +10 dB or more counts as a shout.
   - **Chat:** messages per 10 s against the rolling median. Anything 2.5× or more counts as a spike. Hype words ("clip it", "LOL", "bhai", 😂) count extra, and the spike is shifted 6 s earlier because chat reacts late.
   - **"Most replayed"** heatmap, for finished videos only.
2. **Candidates:** the strongest peaks, at least 45 s apart. Each clip runs from 28 s before the peak to 14 s after it.
3. **Understanding** (candidates only, never the whole stream):
   - **AssemblyAI** transcribes every candidate in **one** upload. Local faster-whisper is the fallback.
   - Hindi is romanized to Hinglish (`क्या बात है` → `kya baat hai`).
   - **The AI judge** (Mistral `ministral-14b` by default, or any provider you choose) scores each clip 0–10, writes a title in the streamer's language and gives a one-line reason.
   - **Sentence-exact edges:** in the same request, the AI picks the clip's first and last sentence, so it starts at the setup and ends right after the payoff. The pick is used only if it still holds the peak and lasts 12–60 s; otherwise the clip keeps its window. No extra AI requests.
4. **Final score** = 0.4 × signal strength + 0.6 × AI score. A score of **6.0 or more** means the clip is kept and rendered. Everything else is listed under "All candidates" without being rendered.
5. **Non-gameplay check:** before a kept moment is rendered, a few small frames of it are checked. Moments on a menu, map or waiting screen (starting soon, BRB; even animated ones) are skipped: less than a fifth of the picture ever changes, while gameplay changes nearly all of it. A low-motion scene with the streamer's face (just chatting) is kept. For gaming channels, *Skip non-gameplay screens → gameplay* also skips camera-only shots.
6. **Render:** 1080×1920.
   - If a facecam is found, gameplay goes on top and the facecam is enlarged below it. The webcam is found by locating a face that stays in the same corner across 12 sampled frames. Its exact rectangle comes from the overlay's borders, which stay sharp over time while the gameplay moves.
   - If there's no facecam, the gameplay is centred over a blurred copy of itself.
   - Captions are burned in word by word.

For finished streams, only the audio and chat are downloaded for analysis. Full-quality video is fetched **only for the kept moments**.

Live mode records the stream in 10-second chunks and keeps only the last 20 minutes on disk. It reads live chat and runs detection every 15 s, so clips appear while the stream is still going.
If the recording hangs (no new chunk for 90 s) or exits while the stream is still live, the recorder restarts itself and the session keeps one timeline.

**Catch-up for live streams.** If the stream was already running when you started the job, the part that already aired is clipped too: up to 6 hours back (**Settings → Live streams → How far back**). It reads YouTube's DVR fragment by fragment (`dvr.py`), runs alongside the live recording, and stops where the recording begins, so nothing is clipped twice. Those clips are marked "aired before recording (DVR)". All live clip times are stream time.

## YouTube titles

The judge's short phrase becomes the clip's **on-screen hook**. Each kept clip also gets a proper YouTube title, plus 2 alternatives:

- the streamer's searchable name and the game come first;
- it says what actually happens;
- it is 45–65 characters;
- it is in English, or Hinglish in Roman script.

Every option is checked locally before the best one is picked: length, name position, game, script, risky words, self-labelled "viral", unbalanced quotes, near-duplicates within a stream. You can switch to an alternative with one click. **Refine titles** on a job re-titles an existing stream (text only). Channel handles are mapped to the names people search for in `titles.aliases` (`CarryisLive` → `CarryMinati`). Details: `docs/youtube-titles.md`.

## Learning from your reviews

Every Approve or Reject teaches the scorer. When rejecting, you can pick a reason. *Boring* and *needs context* teach it. *Bad cut*, *bad captions* and *duplicate* are about the render, so they are logged without teaching the score.

- **Starting point:** the scorer begins as the rule above. With no reviews it scores exactly the same.
- **Activation:** a learned model is switched on only once it beats the rule on reviews it hasn't seen. That needs at least 20 verdicts, including at least 5 approvals and 5 rejections.
- **Control:** the **Learning** panel shows each model version. You can activate any version, or go back to the plain rule.
- **Exploration:** each stream also renders 2 clips just under the threshold, marked *borderline · exploration*. Without them the scorer would only ever see clips it already liked.
- **Re-score:** applies the current model to an older stream.

Details: `docs/feedback-loop.md`.

**Re-render clips** (job menu): rebuilds a finished stream's kept clips from the saved transcripts using the current layout and caption code. Nothing is downloaded again except the video sections.

## Review → hand-off

Clicking **Approve** puts everything an upload needs into `data/approved/`:

| File | What it is |
|---|---|
| `.mp4` | the clip |
| `.txt` | a ready-to-paste description: the title, a link to the moment in the original stream (credit to the streamer), and hashtags |
| `.srt` | subtitles, for platforms that take a caption file |
| `.jpg` | a thumbnail from the peak of the clip |
| `.json` | everything else: hook, alternative titles, tags, score, transcript, source |

If you later switch the title, the files are updated too; un-approving removes them. Each extra file can be turned off under **Settings → Publishing**. That folder is also the hand-off if you upload by hand or with another tool.

## Posting to YouTube

clipmind can post approved clips to your own channel: press **Post to YouTube** on a clip, or turn on
**Post when I approve**. Posts go out one at a time, at most *Posts per day* in 24 hours and *Minutes between posts*
apart; the rest wait in the queue. They start as **private** unless you choose unlisted or public. A clip is never
posted twice, and un-approving a queued clip takes it out of the queue (a posted video stays up).

**One-time setup (about 5 minutes, free).** Uploading needs your own Google project, so the uploads count against
your own daily limit (100 a day) and nobody else's.

1. Open [console.cloud.google.com](https://console.cloud.google.com/), create a project (any name).
2. **APIs & Services → Library**: enable **YouTube Data API v3**.
3. **APIs & Services → OAuth consent screen** (Google Auth Platform): app name *clipmind*, your email, audience
   **External**, and add yourself as a test user. Then set the publishing status to **In production**. Otherwise
   Google ends the sign-in after 7 days. Google warns that the app is unverified when you sign in: that is your
   own app, so choose *Advanced → Go to clipmind*.
4. **Credentials → Create credentials → OAuth client ID**, type **Desktop app**. Copy the client ID and secret.
5. In clipmind: **Settings → Posting**, paste both, save, then press **Connect YouTube**, pick your channel and allow
   it. Your sign-in is kept in `data/.youtube.json`, readable only by you. **Disconnect** removes it and revokes it.

Then turn on **Post to YouTube**. Each clip shows where it went, with its views, likes and comments.

## Posting to Instagram

The same queue posts approved clips as **Reels**: press **Post to Instagram** on a clip, or turn on **Post to
Instagram when I approve**. The caption is the clip's description (title, credit to the streamer, hashtags).
Instagram allows 50 posts through the API in 24 hours; *Posts per day* counts per platform.

Instagram only allows this for a **Business or Creator** account linked to a **Facebook Page**, through your own
Meta app. One-time setup:

1. In the Instagram app, switch to a professional account (Business or Creator) and link it to a Facebook Page
   you manage.
2. At [developers.facebook.com](https://developers.facebook.com/apps/), create an app (type *Business*) and add
   **Instagram** with **Facebook Login for Business**. While the app is in development mode it works for accounts
   that have a role on the app, which includes you.
3. In the [Graph API Explorer](https://developers.facebook.com/tools/explorer/), pick your app and add the
   permissions `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`, `pages_show_list` and
   `pages_read_engagement`, then **Generate Access Token** and allow it.
4. Make it long-lived: open the token in the
   [Access Token Debugger](https://developers.facebook.com/tools/debug/accesstoken/) and press **Extend Access
   Token**. It lasts about 60 days; clipmind tells you on the clip and in Settings when it needs a new one.
5. Find your account ID: in the Explorer, run `me/accounts?fields=instagram_business_account` and copy the
   `instagram_business_account` `id`.
6. In clipmind: **Settings → Posting**, paste the account ID and the token, press **Test key** (it shows your
   @name), then turn on **Post to Instagram**.

Clipmind uploads the video straight from your computer (no public web address needed); Instagram processes it for
up to a few minutes before it is published. Views come from Instagram's insights, which can lag up to 48 hours.

## Learning from views

Once enough posted clips are a few days old (Settings → *Learning from reviews*: 8 clips at 3 days, by default),
their views teach the scorer too. Each clip is ranked against your other posted clips of the same age on the same
platform: the bottom third counts as a miss, the rest as a win. On those clips this wins over your Approve, because
the score is meant to predict what strangers watch. The Learning panel shows how many labels came from views.
Details: [docs/feedback-loop.md](docs/feedback-loop.md).

## Settings

Everything a user would change is on the **Settings** page (link in the header, or `/settings`):
- clip length and threshold;
- caption style;
- facecam layout and quality;
- title rules and streamer names;
- detection sensitivity;
- learning from reviews;
- live recording;
- API keys, with a **Test** button;
- the AI's judging and title guidelines.

Basic settings are shown by default; tick **Show advanced settings** for the rest, or search.

- **Saving** checks the whole set first (ranges, weights that must add up to 1, title lengths, Shorts length). A bad value is marked in red and nothing is saved.
- **When changes apply:** new jobs use the saved settings, and jobs already running keep the ones they started with. Only the listen address and port need a restart; the page says so.
- **Where things are stored:** saved values go to `data/settings.json`, holding only what you changed; the previous version is kept as `settings.json.bak`. API keys go to `.env` in the app folder (`data/.env` in Docker), mode 600, and are never shown again. If the file is broken, the app still starts on defaults and says which values it skipped.
- **Environment:** every setting can also be set through the environment, using `__` for nested settings, for example `CLIPMIND_SCORE__THRESHOLD=7` or `CLIPMIND_LIVE__CATCHUP=false`. The page marks those values **env**, and a value saved on the page wins.
- **Adding a setting:** add one annotated field to `src/clipmind/config.py` and it appears on the page, validated. A test fails if it has no label, help text or group. Design: `docs/settings.md`.

## If YouTube says "confirm you're not a bot"

Many clip downloads in a row can trigger YouTube's bot check. The app pauses between clips and waits it out (1, 3, then 7 minutes). Any clips still missing can be fixed with the **Render missing** button. If the check keeps happening, set **Settings → Downloads → Use browser cookies** to download with your logged-in browser session. This is off by default because it uses your Google account, and it does not work in Docker, which cannot see your browser.

## Free-tier limits this is built around

- **Mistral:** free keys allow about 2 requests a minute on the small `ministral-*` models. Candidates are batched 8 per request, and one rate limiter is shared by all jobs. Other providers start at their usual free-tier rate (*AI requests per minute* = 0); set your plan's real limit to go faster.
- **AssemblyAI:** new accounts get free credit. A typical stream sends about 30 minutes of candidate audio, which costs a few cents.
- **YouTube:** live chat and downloads go through yt-dlp and the web chat endpoint, so no API quota is used.

## FAQ

**Is it free?** clipmind is free and open source. The two APIs have free tiers; a typical stream costs a few cents of AssemblyAI credit.

**Whose streams can I clip?** Any public YouTube stream, live or finished. You're responsible for having the right to post what you clip. Many streamers welcome clippers, but check their rules.

**Does it upload to YouTube?** Yes, if you want: connect your channel under **Settings → Posting** ([setup](#posting-to-youtube)). Instagram Reels too ([setup](#posting-to-instagram)). Without that, approved clips land in `data/approved/` with a description, hashtags, subtitles and a thumbnail, ready for you or any upload tool.

**Can other websites reach it?** No. clipmind has no login, so it refuses any request another website tries to make through your browser, and only answers at this computer's own address. To open it from your phone on the same network, set *Listen address* to `0.0.0.0` (Settings → App), or add the address under *Other addresses*.

**It says "confirm you're not a bot".** See [the section above](#if-youtube-says-confirm-youre-not-a-bot).

**Something broke.** [Open an issue](https://github.com/Paritsingla7/clipmind/issues/new/choose) with the log. [CONTRIBUTING.md](CONTRIBUTING.md) says where to find it.

## Contributing

Pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) covers the dev setup, the checks and the code layout.

## License

[MIT](LICENSE) © 2026 Parit Singla
