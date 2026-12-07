# Changelog

## 0.3.2

**Fixed**
- **Windows: another app on clipmind's port.** The same fix as 0.3.1, now in the Windows launcher: `start.bat`
  checks it is really clipmind answering, moves to the next free port when another app has 8765 (remembered in
  `data\.port`), and refuses a port you chose yourself if it is taken. Tested on a real Windows machine in CI.

## 0.3.1

**Fixed**
- **Another app on clipmind's port.** The launcher used to treat *anything* answering on port 8765 as clipmind, so
  with another app there it opened that app's page instead. It now checks it is really clipmind, moves to the next
  free port when another app has 8765 (and remembers it), and tells you. A port you choose yourself
  (`CLIPMIND_HOST_PORT`) is never swapped: you get a clear message instead. Linux and Mac launcher; the Windows
  launcher is unchanged in this release.
- **Stop really stops.** `stop.sh` now waits until clipmind has exited (and freed its port) before returning, so
  starting it again right away works.

## 0.3.0

The best ideas from [SheeshifyClipz](https://github.com/SheesshhOfficial/SheeshifyClipz), rebuilt in clipmind, plus
watching channels. See [docs/roadmap.md](docs/roadmap.md) for the plan behind it.

**New**
- **Whole sentences.** The AI judge picks each clip's first and last sentence, in the request it already makes (no
  extra AI cost). The pick is used only if it still holds the peak and lasts 12-60 s. *Settings → Clips & scoring.*
- **Gameplay only.** Moments on a menu, map, "starting soon" or BRB screen (even animated) are skipped before
  rendering. Just-chatting scenes are kept unless you choose the strict mode. *Settings → Clips & scoring.*
- **Any AI provider.** Mistral stays the default; OpenAI, Anthropic, Gemini, Groq, OpenRouter, DeepSeek, xAI, or
  Ollama on your own computer with no key. *Settings → Speech & AI.*
- **Caption styles.** bold-pop, headline, clean, boxed, neon and minimal, with their fonts included (open licence),
  so clips look the same on every computer. *Settings → Captions.*
- **Ready to post.** Every approved clip comes with a description that credits the streamer and links the moment
  in the original stream, hashtags, an `.srt` and a thumbnail. *Settings → Publishing.*
- **Watch channels.** List channels; when one goes live, a live job starts by itself. *Settings → Live streams.*

**Safer**
- Requests another website makes through your browser are refused, and the app answers only at this computer's
  address unless you open it to your network. *Settings → App → Other addresses.*

**Fixed**
- Captions no longer show punctuation stuck to the front of a word (".wrench").

**Upgrading:** nothing to do. Existing settings, keys and clips keep working; Mistral users see no change.
