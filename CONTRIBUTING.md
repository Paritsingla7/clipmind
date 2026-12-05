# Contributing to clipmind

Thanks for helping. Bug reports, ideas and pull requests are all welcome.

## Reporting a bug

Open an [issue](https://github.com/Paritsingla7/clipmind/issues/new/choose) and pick **Bug report**. The most useful things to include:
- how you run clipmind (Windows package, Linux package, Docker, or from source);
- the stream link, if it's public;
- what the job card says;
- the end of the log:
  - Linux package: `~/.local/share/clipmind/data/serve.log`;
  - from source: `data/serve.log`;
  - Docker: `docker compose logs --tail 100`.

**Never paste your API keys.** They live in `.env` / `data/.env` and are never shown in logs.

## Setting up for development

You need Python 3.11–3.14, ffmpeg and Node.js.

```bash
git clone https://github.com/Paritsingla7/clipmind.git
cd clipmind
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
./start.sh                    # or: .venv/bin/python -m clipmind serve
```

`start.sh` runs your checkout directly when `.venv` exists. Your keys go in `.env` (copy `.env.example`) or on the Settings page.

## Before you open a pull request

Run the same checks CI runs:

```bash
.venv/bin/ruff check .
.venv/bin/mypy src
.venv/bin/python -m pytest -q
```

- Keep each pull request to one change, and say **why** in the description, not only what.
- Commit messages and PR titles follow the existing style: `feat: …`, `fix: …`, `chore: …`, `docs: …`.
- A new setting is one annotated field in `src/clipmind/config.py`; the Settings page picks it up automatically (`docs/settings.md`).
- Anything that changes how clips are scored or titled should come with a test in `tests/`.

## Where things are

| Path | What |
|---|---|
| `src/clipmind/signals/`, `detect.py` | Cheap signals (audio, chat, most-replayed) → candidate moments |
| `transcribe.py`, `stt_assemblyai.py`, `romanize.py` | Speech-to-text and Hinglish romanization |
| `llm.py`, `score.py`, `feedback.py` | AI judge, final score, learning from reviews |
| `titles.py` | YouTube titles |
| `render.py`, `facecam.py`, `captions.py` | The vertical video |
| `pipeline.py`, `live.py`, `dvr.py` | Finished-stream and live jobs |
| `app.py`, `web/` | The web app |
| `start.sh`, `start.bat`, `launcher/`, `packaging/` | Desktop launchers and release packages |

## Releases

Maintainers tag a version (`git tag v0.2.0 && git push origin v0.2.0`). `.github/workflows/release.yml` then builds the Docker image and both packages, tests them, and publishes the release.

By contributing you agree that your contributions are licensed under the [MIT License](LICENSE).
