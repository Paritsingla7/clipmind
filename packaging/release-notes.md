What's new: see [CHANGELOG.md](https://github.com/Paritsingla7/clipmind/blob/v{{VERSION}}/CHANGELOG.md).

## Download

| Your computer | Download | Then |
|---|---|---|
| **Windows** | `clipmind-{{VERSION}}-windows.zip` | Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) and start it once. Unzip, double-click **`start.bat`**. |
| **Linux** | `clipmind-{{VERSION}}-linux.tar.gz` | Needs Python 3.11–3.14, ffmpeg and Node.js. Unpack, run **`./install.sh`**, then open **clipmind** from your app launcher. |

clipmind opens in its own window and adds a **clipmind icon** (Windows: Desktop and Start menu; Linux: app launcher). Closing the window stops it.

First time: **Settings → Speech & AI**, then paste your two free API keys: [Mistral](https://console.mistral.ai/api-keys) and [AssemblyAI](https://www.assemblyai.com/dashboard/api-keys). Another AI provider works too (OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek, xAI, or Ollama with no key).

Optional: **Settings → Posting** posts approved clips to your own YouTube channel and Instagram account (one-time setup in the [README](https://github.com/Paritsingla7/clipmind#posting-to-youtube)).

**Updating:** on 0.5.0 or newer, press **Update now** when clipmind says a new version is out. From 0.4.0 or older, once by hand:
- **Linux:** run `./install.sh` from the new download. Your clips, settings and keys are kept.
- **Windows:** unzip the new version and copy your old `data` folder into it.

Docker image: `ghcr.io/paritsingla7/clipmind:{{VERSION}}`
