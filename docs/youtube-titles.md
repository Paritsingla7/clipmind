# YouTube titles (not reel hooks)

## Problem

The judge writes a short catchy phrase ("Bhai thappaad maar diya!") alongside its score. That works as an on-screen hook,
but it's a weak YouTube title: it doesn't say who or which game, so nobody searching "CarryMinati GTA 6" finds it, and
out of context it reads like spam.

## What a good title is here (working rules)

These come from the common guidance: [vidIQ](https://vidiq.com/blog/post/youtube-shorts-titles/),
[CMU web guidelines](https://www.cmu.edu/web/best-practices/youtube-content.html),
[AIR Media data study](https://air.io/en/audience-growth/how-to-write-a-youtube-title-that-gets-clicked-research-across-11-niches).
They are working targets, not YouTube rules:

- At most 100 characters (hard cap). Aim for **45–65**: that's what shows before truncation, and mobile cuts around 50.
- **Searchable subject first**: the streamer's well-known name and the game in the first few words.
- **Says what happens**, concretely, from the transcript and signals. Curiosity is fine; claims the clip doesn't show are not.
- Streamer's language: English, or Hinglish in Roman script for Indian streamers. Never Devanagari.
- Title case or sentence case. One ALL-CAPS word at most, no hashtags, at most one emoji, no quote marks.

## How it works

1. **Context per stream.** Streamer name: the channel name, or a configured alias (`CarryisLive` → `CarryMinati`).
   The LLM also extracts the game or topic from the stream title.
2. **Generate.** One extra LLM request per 6 kept clips (plus exploration clips; dropped ones are never titled, to save
   the 2 req/min budget). It returns 3 options per clip, each from a different angle:
   - searchable/descriptive ("CarryMinati Gets Slapped by an NPC in GTA 6");
   - curiosity;
   - built around the best quote.
3. **Check and rank locally.** Deterministic checks, no extra API cost:
   - length bands;
   - streamer name present, and placed early;
   - game present;
   - script matches the language;
   - caps, hashtag, emoji and quote limits;
   - not a near-duplicate of another title from the same stream.

   The best-scoring option becomes the title, and the others stay as alternatives. The judge's phrase is kept as the
   **hook**. If the request fails or every option breaks a hard rule, the clip keeps its previous title, so a job
   never fails because of titles.
4. **Review.** The card shows the title, the hook and the alternatives. One click swaps in an alternative. The approved JSON
   carries `title`, `hook` and `title_options`.
5. **Existing streams.** **Refine titles** on a job re-titles its rendered clips in the background. Only text is
   generated; nothing is downloaded or rendered.

## Fit

There are no new dependencies. Cost is about 1 request per 6 kept clips. A 20-clip stream adds 4 requests (about 2 minutes at the free
tier's 2 req/min).
