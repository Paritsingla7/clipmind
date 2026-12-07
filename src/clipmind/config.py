"""Central settings: the single source of truth for every user-controllable knob.

Each field carries what the Settings page needs (label, help, group, limits, advanced / restart / secret flags), so the
page is generated from this file. Add a setting here and it appears on the page, validated, with no UI code.
Precedence: built-in default < environment / .env < saved on the Settings page (data/settings.json).
See docs/settings.md.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from .providers import MISTRAL_MODEL_PREFIXES

ROOT = Path(__file__).resolve().parents[2]  # .../clipmind
PARENT_ENV = ROOT.parent / ".env"  # older layout: a shared .env one level up, still read if it exists
# where API keys pasted on the Settings page are written: .env in this folder, or CLIPMIND_KEYS_FILE (Docker: /data/.env)
KEYS_FILE = Path(os.environ.get("CLIPMIND_KEYS_FILE") or ROOT / ".env").expanduser()
ENV_FILES = list(dict.fromkeys([PARENT_ENV, ROOT / ".env", KEYS_FILE]))  # later files win
IN_DOCKER = Path("/.dockerenv").exists() or os.environ.get("CLIPMIND_IN_DOCKER") == "1"

# reject reasons offered on a clip card ("" = no reason given)
REASONS = ["", "boring", "needs_context", "bad_cut", "bad_captions", "duplicate"]

# page groups, in display order
GROUPS: dict[str, str] = {
    "clips": "Clips & scoring",
    "captions": "Captions",
    "layout": "Layout & video",
    "titles": "YouTube titles",
    "detect": "Moment detection",
    "publish": "Publishing",
    "posting": "Posting",
    "learning": "Learning from reviews",
    "live": "Live streams",
    "ai": "Speech & AI",
    "downloads": "Downloads",
    "app": "App",
}
GROUP_HELP: dict[str, str] = {
    "clips": "Which moments become clips, how long they are, and how they're scored.",
    "captions": "How the burned-in, word-by-word captions look.",
    "layout": "The vertical frame: facecam below gameplay or a blurred background, and encoding quality.",
    "titles": "Searchable YouTube titles for kept clips.",
    "detect": "How loud reactions, chat spikes and 'most replayed' peaks are turned into candidate moments.",
    "publish": "What every approved clip comes with in the data/approved folder.",
    "posting": "Post approved clips to your own YouTube channel and Instagram account, and read how they do. "
               "Setup: README, 'Posting to YouTube' and 'Posting to Instagram'.",
    "learning": "How your Approve / Reject verdicts tune the scoring over time.",
    "live": "Recording live streams, and clipping the part that aired before you started.",
    "ai": "API keys, speech-to-text and the AI judge.",
    "downloads": "How video is fetched from YouTube.",
    "app": "The app itself. Changes here need a restart.",
}


def opt(default: Any, label: str, help: str, *, group: str | None = None, advanced: bool = False, unit: str = "",
        restart: bool = False, secret: bool = False, readonly: bool = False, kind: str | None = None,
        step: float | None = None, complement: str | None = None, choices: list | None = None,
        ge: float | None = None, le: float | None = None, **kw: Any) -> Any:
    """A setting with its page metadata.

    kind: override the input type (text = multi-line, color = colour picker).
    complement: path of a field that must add up to 1 with this one (the page keeps them paired).
    choices: allowed items for a list field (shown as checkboxes).
    """
    meta: dict[str, Any] = {"group": group, "advanced": advanced, "unit": unit, "restart": restart, "secret": secret,
                            "readonly": readonly, "kind": kind, "step": step, "complement": complement,
                            "choices": choices}
    extra: dict[str, Any] = {k: v for k, v in meta.items() if v not in (None, False, "")}
    return Field(default, title=label, description=help, ge=ge, le=le, json_schema_extra=extra, **kw)


# ---------------------------------------------------------------- prompts (editable guidance, fixed JSON contract)
JUDGE_GUIDANCE = """You judge moments cut from a gaming/entertainment live stream for YouTube Shorts.
Score each clip 0-10 on how likely a stranger would watch it to the end and share it:
 - 9-10: unmistakable viral moment (huge reaction, clear funny/shocking/skillful event, self-contained)
 - 7-8: strong, entertaining, easy to follow without context
 - 5-6: okay but needs context or has a slow start
 - 0-4: dead air, setup only, chatter, menu/loading, or cut mid-sentence
Judge the TRANSCRIPT plus the detector signals. The clip starts ~{pre_s} s before the peak, so a good clip has a
quick setup and a payoff at the end. Penalise rambling, silence, and moments that only make sense with context.
Write the title in the SAME language/style as the streamer: English for English streams;
Hinglish in Roman script (e.g. "Bhai ye kya ho gaya") for Hindi/Hinglish streams. Max 70 characters, no quotes."""

TITLE_GUIDANCE = """You write YouTube video titles for short clips cut from a streamer's live stream.
A title is NOT a reel caption or a hook phrase. It must make sense to a stranger scrolling YouTube search or the feed:
 - Start with the streamer's well-known name (given), then what happens. Mention the game when it fits naturally.
 - Say concretely what happens in THIS clip, using the transcript and signals. Never claim something the clip does not show.
 - {ideal_min}-{ideal_max} characters is ideal; never more than {hard_max}.
 - Language: {language_rule}
 - The transcript comes from speech recognition over loud game audio and is often garbled. Quote a line ONLY if it
   is clearly real, sensible speech; otherwise describe what happens instead. Never build a title on a word that
   looks misheard.
 - Things that happen in the game are in the game: say "in GTA 6", never imply the streamer did it in real life.
   No sexual words, drug words or swearing in titles (they limit ads and reach), even if the stream has them.
 - Do not call a clip "viral" or "epic"; show why it is worth watching instead.
 - Vary the sentence structure across clips of the same stream; do not reuse one template for every title.
 - Title case or sentence case. At most one word in ALL CAPS. No hashtags, at most one emoji (prefer none).
 - Give {n} different options per clip: (1) searchable and descriptive, (2) curiosity without lying,
   (3) built around the most quotable line from the transcript."""

HINGLISH_PROMPT = "Yaar ye kya hai bhai, are bhai ye toh next level hai, chalo dekhte hain kya hota hai."


def fill(template: str, **values: Any) -> str:
    """Put known {placeholders} into user-editable text. Unlike str.format, stray braces can't break it."""
    for k, v in values.items():
        template = template.replace("{" + k + "}", str(v))
    return template


# ---------------------------------------------------------------- sections
class DetectSettings(BaseModel):
    """Candidate-moment detection."""
    audio_window_s: float = opt(1.0, "Loudness window", "Audio is measured in windows of this length.",
                                group="detect", advanced=True, unit="s", ge=0.25, le=5, step=0.25)
    audio_baseline_s: float = opt(180.0, "Loudness baseline", "How much past audio counts as 'normal' for the stream.",
                                  group="detect", advanced=True, unit="s", ge=30, le=900)
    audio_jump_db: float = opt(10.0, "Shout threshold", "How much louder than normal counts as a shout or big "
                               "reaction. Lower finds more (and weaker) moments.", group="detect", unit="dB",
                               ge=3, le=30, step=0.5)
    chat_bucket_s: float = opt(10.0, "Chat window", "Chat messages are counted in windows of this length.",
                               group="detect", advanced=True, unit="s", ge=2, le=60)
    chat_baseline_s: float = opt(180.0, "Chat baseline", "How much past chat counts as 'normal' activity.",
                                 group="detect", advanced=True, unit="s", ge=30, le=900)
    chat_spike_ratio: float = opt(2.5, "Chat spike", "Chat this many times busier than normal counts as a spike.",
                                  group="detect", unit="×", ge=1.2, le=10, step=0.1)
    chat_min_messages: int = opt(5, "Minimum chat burst", "A spike needs at least this many messages in a window.",
                                 group="detect", ge=1, le=100)
    chat_delay_s: float = opt(6.0, "Chat delay", "Chat reacts late; spikes are moved back by this much.",
                              group="detect", unit="s", ge=0, le=30, step=0.5)
    w_audio: float = opt(1.0, "Weight: loudness", "How much loud moments count when picking moments.",
                         group="detect", ge=0, le=5, step=0.1)
    w_chat: float = opt(1.2, "Weight: chat", "How much chat spikes count when picking moments.",
                        group="detect", ge=0, le=5, step=0.1)
    w_heatmap: float = opt(0.8, "Weight: most replayed", "How much YouTube's 'most replayed' graph counts "
                           "(finished streams only).", group="detect", ge=0, le=5, step=0.1)
    min_strength: float = opt(0.9, "Minimum moment strength", "Combined signal a peak needs before it becomes a "
                              "candidate. Lower finds more moments.", group="detect", advanced=True, ge=0.1, le=5,
                              step=0.05)
    warmup_s: float = opt(120.0, "Ignore the start", "Skip moments in the first part of a stream (intros, setup).",
                          group="detect", unit="s", ge=0, le=1800)
    pre_s: float = opt(28.0, "Seconds before the peak", "How much lead-up each clip keeps.", group="clips",
                       unit="s", ge=3, le=120)
    post_s: float = opt(14.0, "Seconds after the peak", "How much payoff each clip keeps after the peak.",
                        group="clips", unit="s", ge=2, le=90)
    smart_edges: bool = opt(True, "Start and end on whole sentences", "The AI picks the first and last sentence "
                            "of each clip inside the window above, so clips never start or end mid-sentence. Off = "
                            "the fixed window. Uses no extra AI requests.", group="clips")
    min_len_s: float = opt(12.0, "Shortest clip", "A sentence pick shorter than this is ignored (the window is "
                           "kept).", group="clips", unit="s", ge=5, le=120)
    max_len_s: float = opt(60.0, "Longest clip", "A sentence pick longer than this is ignored (the window is "
                           "kept).", group="clips", unit="s", ge=10, le=180)
    scene_filter: Literal["off", "screens", "gameplay"] = opt(
        "screens", "Skip non-gameplay screens", "Checked on each kept moment before rendering. screens = skip "
        "menus, maps and waiting screens (starting soon, BRB); just-chatting scenes are kept. gameplay = also skip "
        "just-chatting scenes and camera-only shots (gaming channels; not for IRL streams). off = render every kept "
        "moment.", group="clips")
    scene_max_share: float = opt(0.6, "Non-gameplay share", "A moment is skipped when at least this share of it "
                                 "is a non-gameplay screen.", group="clips", advanced=True, ge=0.2, le=1, step=0.05)
    min_gap_s: float = opt(45.0, "Minimum gap between moments", "Peaks closer together than this become one moment.",
                           group="clips", unit="s", ge=5, le=600)
    max_candidates: int = opt(40, "Moments per stream", "Most candidate moments looked at per stream. Each costs "
                              "AI requests.", group="clips", ge=1, le=200)


class ScoreSettings(BaseModel):
    threshold: float = opt(6.0, "Keep threshold", "Clips scoring at least this (0-10) are rendered and go to review.",
                           group="clips", ge=0, le=10, step=0.1)
    w_signal: float = opt(0.4, "Weight: detector signal", "Share of the score from loudness/chat/replay signals. "
                          "Adds up to 1 with the AI weight.", group="clips", ge=0, le=1, step=0.05,
                          complement="score.w_llm")
    w_llm: float = opt(0.6, "Weight: AI judge", "Share of the score from the AI's verdict. Adds up to 1 with the "
                       "signal weight.", group="clips", ge=0, le=1, step=0.05, complement="score.w_signal")
    llm_model: str = opt("", "AI model", "Model that judges moments and writes titles. Empty = the provider's "
                         "recommended model (Mistral: ministral-14b-latest, a free-tier model).", group="ai",
                         max_length=200)
    llm_batch_size: int = opt(8, "Moments per AI request", "Bigger batches use fewer requests but fail more often.",
                              group="ai", advanced=True, ge=1, le=20)
    llm_requests_per_minute: int = opt(0, "AI requests per minute", "Your AI plan's rate limit, shared by every "
                                       "job. 0 = the provider's usual free-tier rate (Mistral: 2).", group="ai",
                                       ge=0, le=600)
    judge_guidance: str = opt(JUDGE_GUIDANCE, "AI judging guidelines", "What the AI judge is told about a good "
                              "clip. {pre_s} is filled in. The reply format is fixed by the app.", group="ai",
                              advanced=True, kind="text", min_length=20, max_length=6000)


class CaptionSettings(BaseModel):
    enabled: bool = opt(True, "Burn in captions", "Word-by-word captions on every clip.", group="captions")
    style: Literal["custom", "bold-pop", "headline", "clean", "boxed", "neon", "minimal"] = opt(
        "custom", "Caption style", "A ready-made look with its own font, colours and size. custom = the font, "
        "colour and size settings below. Height, timing and on/off always come from the settings below.",
        group="captions")
    font: str = opt("DejaVu Sans", "Font", "Any font installed on this computer.", group="captions", min_length=1)
    size: int = opt(74, "Font size", "Size on the 1080-wide frame.", group="captions", unit="px", ge=24, le=200)
    max_words: int = opt(3, "Words per line", "Most words shown at once.", group="captions", ge=1, le=8)
    max_chars: int = opt(16, "Characters per line", "A line breaks before getting longer than this.",
                         group="captions", ge=6, le=40)
    max_gap_s: float = opt(0.7, "Pause that starts a new line", "A silence this long starts a new line.",
                           group="captions", advanced=True, unit="s", ge=0.1, le=3, step=0.1)
    uppercase: bool = opt(True, "ALL CAPS", "Show captions in capital letters.", group="captions")
    color: str = opt("#FFFFFF", "Text colour", "Colour of the words.", group="captions", kind="color",
                     pattern=r"^#[0-9A-Fa-f]{6}$")
    highlight_color: str = opt("#FFD700", "Highlight colour", "Colour of the word being spoken.", group="captions",
                               kind="color", pattern=r"^#[0-9A-Fa-f]{6}$")
    highlight_scale: int = opt(112, "Highlight size", "The spoken word is enlarged to this percentage.",
                               group="captions", advanced=True, unit="%", ge=100, le=150)
    outline: float = opt(6.0, "Outline", "Black outline thickness, for reading over busy video.", group="captions",
                         unit="px", ge=0, le=15, step=0.5)
    position_cam: float = opt(0.36, "Height with facecam", "How far up from the bottom captions sit when the "
                              "facecam layout is used (0 = bottom, 1 = top).", group="captions", ge=0.02, le=0.9,
                              step=0.01)
    position_full: float = opt(0.2, "Height without facecam", "How far up from the bottom captions sit in the "
                               "blurred layout.", group="captions", ge=0.02, le=0.9, step=0.01)


class RenderSettings(BaseModel):
    width: int = opt(1080, "Output width", "Width of rendered clips.", group="layout", advanced=True, unit="px",
                     ge=360, le=2160, multiple_of=2)
    height: int = opt(1920, "Output height", "Height of rendered clips (9:16 for Shorts).", group="layout",
                      advanced=True, unit="px", ge=640, le=3840, multiple_of=2)
    gameplay_ratio: float = opt(0.58, "Gameplay share", "With a facecam, how much of the frame height the gameplay "
                                "gets; the facecam gets the rest.", group="layout", ge=0.3, le=0.85, step=0.01)
    fps: int = opt(30, "Frame rate", "Frames per second of rendered clips.", group="layout", unit="fps",
                   ge=15, le=60)
    crf: int = opt(21, "Quality", "Lower = better quality and bigger files (18-23 is typical).", group="layout",
                   ge=14, le=35)
    preset: Literal["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow"] = opt(
        "veryfast", "Encoding speed", "Slower presets make smaller files at the same quality but take longer.",
        group="layout")
    use_nvenc: bool = opt(False, "Use the NVIDIA GPU", "Encode with h264_nvenc. Needs an NVIDIA GPU and an ffmpeg "
                          "built with NVENC.", group="layout")
    audio_kbps: int = opt(160, "Audio bitrate", "AAC audio bitrate of rendered clips.", group="layout",
                          advanced=True, unit="kbps", ge=64, le=320)


class FacecamSettings(BaseModel):
    enabled: bool = opt(True, "Use the facecam layout", "Put the streamer's webcam below the gameplay when one is "
                        "found. Off = always the blurred layout.", group="layout")
    tries: int = opt(3, "Clips to look in", "How many clips to check for a webcam before settling on the blurred "
                     "layout (the streamer may be off-cam in one).", group="layout", ge=1, le=10)
    min_hits_ratio: float = opt(0.5, "Face consistency", "Share of sampled frames that must show a face in the same "
                                "place.", group="layout", advanced=True, ge=0.2, le=1, step=0.05)
    max_face_frac: float = opt(0.15, "Largest face", "Faces wider than this share of the frame are taken as artwork "
                               "or cutscenes, not a webcam.", group="layout", advanced=True, ge=0.05, le=0.6,
                               step=0.01)


class TitleSettings(BaseModel):
    """YouTube titles for kept clips (see docs/youtube-titles.md)."""
    enabled: bool = opt(True, "Write YouTube titles", "Generate searchable titles for kept clips (1 AI request per "
                        "6 clips).", group="titles")
    options: int = opt(3, "Options per clip", "Alternatives generated; the best one is used.", group="titles",
                       ge=1, le=5)
    batch_size: int = opt(6, "Clips per AI request", "Clips titled in one request.", group="titles", advanced=True,
                          ge=1, le=12)
    hard_max: int = opt(100, "Maximum length", "Titles never exceed this (YouTube's cap is 100).", group="titles",
                        advanced=True, unit="chars", ge=30, le=100)
    ideal_min: int = opt(45, "Ideal length from", "Shortest length that scores best.", group="titles", unit="chars",
                         ge=10, le=100)
    ideal_max: int = opt(65, "Ideal length to", "Longest length that scores best (about what shows before "
                         "YouTube cuts it off).", group="titles", unit="chars", ge=10, le=100)
    name_within_words: int = opt(5, "Name within first words", "The streamer's name should appear this early.",
                                 group="titles", advanced=True, ge=1, le=15)
    aliases: dict[str, str] = opt({"CarryisLive": "CarryMinati", "CarryMinati": "CarryMinati",
                                   "IShowSpeed": "IShowSpeed", "Speed Does Stuff": "IShowSpeed",
                                   "Techno Gamerz": "Techno Gamerz", "Ujjwal Gamer": "Techno Gamerz"},
                                  "Streamer names", "Channel name → the name people search for, used in titles "
                                  "(e.g. CarryisLive → CarryMinati).", group="titles")
    guidance: str = opt(TITLE_GUIDANCE, "Title writing guidelines", "What the AI is told about a good title. "
                        "{ideal_min} {ideal_max} {hard_max} {language_rule} {n} are filled in. The reply format is "
                        "fixed by the app.", group="titles", advanced=True, kind="text", min_length=20,
                        max_length=6000)


class PublishSettings(BaseModel):
    """The hand-off folder for approved clips (see publish.py)."""
    description: bool = opt(True, "Description", "A ready-to-paste description (.txt): title, a link to the moment "
                            "in the original stream, hashtags.", group="publish")
    credit: bool = opt(True, "Credit the streamer", "Name the streamer and link the moment in the original stream "
                       "in the description. Most streamers ask clippers for this.", group="publish")
    hashtags: str = opt("#shorts", "Extra hashtags", "Added after the AI's hashtags (8 at most in all).",
                        group="publish", max_length=200)
    srt: bool = opt(True, "Subtitle file", "An .srt file, for platforms that take one.", group="publish")
    thumbnail: bool = opt(True, "Thumbnail", "A .jpg from the peak of the clip.", group="publish")


class PostingSettings(BaseModel):
    """Posting approved clips and reading their stats (see posting.py)."""
    youtube: bool = opt(False, "Post to YouTube", "Lets clipmind post approved clips to the channel you connect "
                        "below. Nothing is posted until you press Post on a clip, or turn on posting on Approve.",
                        group="posting")
    youtube_auto: bool = opt(False, "Post when I approve", "Every clip you approve joins the YouTube queue by "
                             "itself.", group="posting")
    privacy: Literal["private", "unlisted", "public"] = opt(
        "private", "Visibility", "How posted clips start out on YouTube. Private first is a safe way to check a few; "
        "you can change each one on YouTube later.", group="posting")
    per_day: int = opt(6, "Posts per day", "At most this many per platform in any 24 hours; the rest wait in the "
                       "queue. YouTube allows 100 uploads a day per Google project, Instagram 50 posts.",
                       group="posting", ge=1, le=50)
    gap_min: int = opt(60, "Minutes between posts", "Spreads posts out: a burst of Shorts at once reaches fewer "
                       "people.", group="posting", unit="min", ge=0, le=1440)
    instagram: bool = opt(False, "Post to Instagram", "Lets clipmind post approved clips as Reels to the Instagram "
                          "account below.", group="posting")
    instagram_auto: bool = opt(False, "Post to Instagram when I approve", "Every clip you approve joins the "
                               "Instagram queue by itself.", group="posting")
    graph_version: str = opt("v27.0", "Meta Graph API version", "Instagram's API version. Change it only when Meta "
                             "retires this one.", group="posting", advanced=True, pattern=r"^v\d{2,3}\.\d$")
    category: str = opt("20", "YouTube category", "Category number (20 = Gaming, 24 = Entertainment, 23 = Comedy).",
                        group="posting", advanced=True, pattern=r"^\d{1,3}$")
    stats_every_h: int = opt(6, "Check stats every", "How often the views, likes and comments of clips posted in "
                             "the last 30 days are read back.", group="posting", unit="h", ge=1, le=48)
    thumbnail: bool = opt(True, "Set the thumbnail", "Upload the clip's thumbnail too (needs a verified channel; "
                          "skipped quietly if YouTube refuses).", group="posting", advanced=True)


class FeedbackSettings(BaseModel):
    """Learning from Approve/Reject (see docs/feedback-loop.md)."""
    enabled: bool = opt(True, "Learn from my reviews", "Tune scoring from your Approve/Reject verdicts once enough "
                        "are in. Off = always the plain rule.", group="learning")
    min_labels: int = opt(20, "Reviews needed", "Learnable verdicts needed before a learned scorer may be used.",
                          group="learning", ge=10, le=1000)
    min_per_class: int = opt(5, "Of each kind", "...with at least this many approvals and this many rejections.",
                             group="learning", ge=3, le=500)
    prior_scale: float = opt(1.0, "Score scale", "Logit units per score point.", group="learning", advanced=True,
                             ge=0.2, le=5, step=0.1)
    prior_sd: float = opt(0.5, "Learning freedom", "How far the learned scorer may move from the rule. Higher learns "
                          "faster and overfits more easily.", group="learning", advanced=True, ge=0.05, le=5,
                          step=0.05)
    channel_sd: float = opt(0.3, "Per-streamer freedom", "How far a single streamer's scores may be shifted.",
                            group="learning", advanced=True, ge=0, le=3, step=0.05)
    cv_folds: int = opt(5, "Validation folds", "Cross-validation folds when checking a new scorer.",
                        group="learning", advanced=True, ge=3, le=10)
    cv_repeats: int = opt(4, "Validation repeats", "Repeats of cross-validation.", group="learning", advanced=True,
                          ge=1, le=20)
    min_gain: float = opt(0.0, "Required improvement", "Log-loss improvement over the rule needed to switch.",
                          group="learning", advanced=True, ge=0, le=0.5, step=0.005)
    min_auc: float = opt(0.65, "Required ranking skill", "AUC a learned scorer needs (0.5 = guessing).",
                         group="learning", advanced=True, ge=0.5, le=0.95, step=0.01)
    retrain_debounce_s: float = opt(20.0, "Retrain delay", "Wait this long after the last click before retraining.",
                                    group="learning", advanced=True, unit="s", ge=1, le=86400)
    explore_per_job: int = opt(2, "Borderline clips per stream", "Clips just under the threshold rendered anyway, so "
                               "your verdicts teach the scorer where the line is. 0 = off.", group="learning",
                               ge=0, le=10)
    explore_live_prob: float = opt(0.15, "Borderline chance (live)", "Chance a borderline live moment is rendered.",
                                   group="learning", ge=0, le=1, step=0.05)
    explore_band: float = opt(1.5, "Borderline range", "'Borderline' = this many points below the threshold.",
                              group="learning", unit="pts", ge=0.1, le=5, step=0.1)
    fewshot_examples: int = opt(6, "Examples shown to the AI", "Past verdicts shown to the AI judge so it learns your "
                                "taste. 0 = off.", group="learning", ge=0, le=20)
    fewshot_min_labels: int = opt(6, "Examples needed", "Verdicts needed before examples are shown.",
                                  group="learning", advanced=True, ge=2, le=100)
    fewshot_transcript_chars: int = opt(220, "Example length", "Transcript characters per example.",
                                        group="learning", advanced=True, unit="chars", ge=50, le=1000)
    learn_reasons: list[str] = opt(["", "boring", "needs_context"], "Reject reasons to learn from",
                                   "Rejections with these reasons teach the scorer. Render problems (bad cut, bad "
                                   "captions) say nothing about the moment.", group="learning", choices=REASONS)
    learn_from_views: bool = opt(True, "Learn from views", "Once enough posted clips are old enough, how they did "
                                 "teaches the scorer, and wins over your own verdict on those clips. Each clip is "
                                 "compared with your other posted clips at the same age.", group="learning")
    views_age_days: Literal[1, 3, 7] = opt(3, "Judge views at", "Views are compared at this age. Later is surer, "
                                           "earlier learns sooner.", group="learning", unit="days")
    views_min_posts: int = opt(8, "Posted clips needed", "Clips of that age needed on a platform before its views "
                               "count.", group="learning", advanced=True, ge=3, le=200)
    views_miss_pct: int = opt(33, "Counts as a miss below", "A posted clip with fewer views than this share of your "
                              "other posted clips teaches 'not worth it'; the rest teach 'worth it'.",
                              group="learning", advanced=True, unit="%", ge=10, le=90)


class LiveSettings(BaseModel):
    watch_channels: str = opt("", "Watch channels", "One YouTube channel per line (@handle or the channel's URL). When "
                              "one goes live, a live job starts by itself. A stream is started once: stopping its job "
                              "doesn't restart it.", group="live", kind="text", max_length=4000)
    watch_every_min: float = opt(10.0, "Check channels every", "How often the watched channels are looked up. Often "
                                 "is quicker to catch a stream, but too often can trigger YouTube's bot check.",
                                 group="live", unit="min", ge=2, le=120, step=1)
    catchup: bool = opt(True, "Clip what already aired", "When a live job starts, also clip the part of the stream "
                        "that aired before (from YouTube's DVR).", group="live")
    catchup_max_hours: float = opt(6.0, "How far back", "Most hours of aired stream to catch up on.", group="live",
                                   unit="h", ge=0.25, le=12, step=0.25)
    dvr_workers: int = opt(8, "Parallel downloads (catch-up)", "Pieces fetched at once from the DVR.", group="live",
                           advanced=True, ge=1, le=32)
    min_signal: float = opt(5.0, "Minimum moment strength (live)", "Only peaks at least this strong (0-10) are sent "
                            "to the AI during a live stream.", group="live", ge=0, le=10, step=0.5)
    max_hours: float = opt(12.0, "Stop after", "Live jobs stop after this many hours.", group="live", unit="h",
                           ge=0.5, le=48, step=0.5)
    stall_s: float = opt(90.0, "Restart recorder after", "Restart the recorder if no new video arrives for this "
                         "long.", group="live", unit="s", ge=30, le=600)
    max_restarts: int = opt(20, "Recorder restarts", "Most recorder restarts per job.", group="live", advanced=True,
                            ge=0, le=200)
    segment_s: int = opt(10, "Chunk length", "Recording chunk length.", group="live", advanced=True, unit="s",
                         ge=2, le=60)
    buffer_min: float = opt(20.0, "Video kept on disk", "Minutes of recent live video kept for rendering.",
                            group="live", advanced=True, unit="min", ge=5, le=240)
    poll_s: float = opt(15.0, "Check every", "How often new live audio is scanned for moments.", group="live",
                        advanced=True, unit="s", ge=5, le=300)


class DownloadSettings(BaseModel):
    pause_s: float = opt(4.0, "Pause between clips", "Pause between clip downloads, to avoid YouTube's bot check.",
                         group="downloads", unit="s", ge=0, le=60, step=0.5)
    max_height: Literal[480, 720, 1080, 1440, 2160] = opt(1080, "Video quality", "Highest source resolution "
                                                          "downloaded.", group="downloads", unit="p")
    cookies_from_browser: Literal["", "chromium", "chrome", "firefox", "brave", "edge", "opera", "vivaldi"] = opt(
        "", "Use browser cookies", "Only if YouTube keeps asking to confirm you're not a bot: yt-dlp borrows this "
        "browser's YouTube login.", group="downloads")


class WhisperSettings(BaseModel):
    model: Literal["tiny", "base", "small", "medium", "large-v3"] = opt(
        "small", "Whisper model", "Local speech-to-text model. Bigger is more accurate and slower; 'small' fits a "
        "4 GB GPU.", group="ai")
    device: Literal["auto", "cuda", "cpu"] = opt("auto", "Whisper device", "Where local speech-to-text runs.",
                                                 group="ai")
    compute_type: Literal["auto", "int8", "int8_float16", "float16", "float32"] = opt(
        "auto", "Whisper precision", "Numeric precision for local speech-to-text.", group="ai", advanced=True)
    beam_size: int = opt(1, "Whisper beam size", "Higher is slightly more accurate and slower.", group="ai",
                         advanced=True, ge=1, le=10)
    hinglish_prompt: str = opt(HINGLISH_PROMPT, "Hinglish hint", "Sample text that nudges Whisper towards Hinglish "
                               "in Roman script.", group="ai", advanced=True, kind="text", max_length=500)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLIPMIND_", env_file=tuple(str(p) for p in ENV_FILES),
        env_nested_delimiter="__", extra="ignore",
    )

    data_dir: Path = opt(ROOT / "data", "Data folder", "Where jobs, clips and the database live. Set with "
                         "CLIPMIND_DATA_DIR.", group="app", readonly=True)
    host: str = opt("127.0.0.1", "Listen address", "127.0.0.1 = only this computer. 0.0.0.0 = your whole network "
                    "(there is no login).", group="app", restart=True, min_length=1)
    port: int = opt(8765, "Port", "Port the app listens on.", group="app", restart=True, ge=1024, le=65535)
    allowed_hosts: str = opt("", "Other addresses", "Comma-separated names or IPs this app may be opened at, "
                             "besides this computer (e.g. 192.168.1.20). * allows any. Requests from other "
                             "websites are always refused.", group="app", advanced=True, max_length=500)
    check_updates: bool = opt(True, "Check for updates", "Once a day, ask GitHub whether a newer clipmind is out, and "
                              "offer it at the top of the page. Sends nothing about you.", group="app")
    llm_provider: Literal["mistral", "openai", "anthropic", "gemini", "groq", "openrouter", "deepseek", "xai",
                          "ollama"] = opt("mistral", "AI provider", "Who judges moments and writes titles. Mistral "
                                          "uses the Mistral key below; every other provider uses the AI API key. "
                                          "Ollama runs on this computer and needs no key.", group="ai")
    llm_api_key: str = opt("", "AI API key", "Key for the AI provider when it is not Mistral (OpenAI, Anthropic, "
                           "Gemini, Groq, OpenRouter, DeepSeek or xAI).", group="ai", secret=True,
                           validation_alias="LLM_API_KEY")
    llm_base_url: str = opt("", "AI API address", "Empty = the provider's own address. Set it for a proxy, a "
                            "compatible server, or Ollama on another computer.", group="ai", advanced=True,
                            pattern=r"^(https?://.*)?$")
    mistral_api_key: str = opt("", "Mistral API key", "Judges moments and writes titles. Free key: "
                               "https://console.mistral.ai/api-keys", group="ai", secret=True,
                               validation_alias="MISTRAL_API_KEY")
    assemblyai_api_key: str = opt("", "AssemblyAI API key", "Cloud speech-to-text (the default transcriber). Free credit "
                                  "on sign-up: https://www.assemblyai.com/dashboard/api-keys",
                                  group="ai", secret=True, validation_alias="ASSEMBLYAI_API_KEY")
    youtube_client_id: str = opt("", "Google client ID", "From your own Google Cloud project: an OAuth client of type "
                                 "'Desktop app' with the YouTube Data API enabled. README, 'Posting to YouTube'.",
                                 group="posting", max_length=200)
    youtube_client_secret: str = opt("", "Google client secret", "The secret of that same OAuth client.",
                                     group="posting", secret=True, validation_alias="YOUTUBE_CLIENT_SECRET")
    instagram_user_id: str = opt("", "Instagram account ID", "The numeric ID of your Instagram Business or Creator "
                                 "account. README, 'Posting to Instagram'.", group="posting",
                                 pattern=r"^\d*$", max_length=40)
    instagram_access_token: str = opt("", "Instagram access token", "A long-lived access token from your Meta app "
                                      "(Facebook Login). It lasts about 60 days; paste a new one when it expires.",
                                      group="posting", secret=True, validation_alias="INSTAGRAM_ACCESS_TOKEN")
    mistral_base_url: str = opt("https://api.mistral.ai/v1", "Mistral API address", "Change only for a proxy or "
                                "a compatible endpoint.", group="ai", advanced=True, pattern=r"^https?://")
    transcriber: Literal["assemblyai", "whisper"] = opt(
        "assemblyai", "Transcriber", "AssemblyAI (cloud, more accurate on loud audio) or Whisper (local). Whisper "
        "is also the fallback when AssemblyAI fails.", group="ai")
    score: ScoreSettings = ScoreSettings()
    detect: DetectSettings = DetectSettings()
    captions: CaptionSettings = CaptionSettings()
    render: RenderSettings = RenderSettings()
    facecam: FacecamSettings = FacecamSettings()
    titles: TitleSettings = TitleSettings()
    publish: PublishSettings = PublishSettings()
    posting: PostingSettings = PostingSettings()
    feedback: FeedbackSettings = FeedbackSettings()
    live: LiveSettings = LiveSettings()
    downloads: DownloadSettings = DownloadSettings()
    whisper: WhisperSettings = WhisperSettings()

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "clipmind.sqlite"

    def problems(self) -> dict[str, str]:
        """Rules that span several fields: {field path: message}. Empty = consistent."""
        p: dict[str, str] = {}
        sc, t, d, fb = self.score, self.titles, self.detect, self.feedback
        if abs(sc.w_signal + sc.w_llm - 1) > 1e-6:
            p["score.w_llm"] = f"signal and AI weights must add up to 1 (now {sc.w_signal + sc.w_llm:g})"
        if not t.ideal_min <= t.ideal_max:
            p["titles.ideal_max"] = "must be at least the 'ideal length from' value"
        if t.ideal_max > t.hard_max:
            p["titles.ideal_max"] = f"can't exceed the maximum length ({t.hard_max})"
        if d.pre_s + d.post_s > 180:
            p["detect.post_s"] = f"clips would be {d.pre_s + d.post_s:g} s; YouTube Shorts allow at most 180 s"
        if d.min_len_s >= d.max_len_s:
            p["detect.max_len_s"] = "must be longer than the shortest clip"
        if fb.min_labels < 2 * fb.min_per_class:
            p["feedback.min_labels"] = f"needs at least {2 * fb.min_per_class} (approvals + rejections required)"
        if fb.cv_folds > fb.min_per_class:
            p["feedback.cv_folds"] = "can't exceed 'of each kind' (each fold needs one of each)"
        if not set(fb.learn_reasons) <= set(REASONS):
            p["feedback.learn_reasons"] = "unknown reason"
        model = self.score.llm_model.strip().lower()
        if self.llm_provider not in ("mistral", "openrouter") and model.startswith(MISTRAL_MODEL_PREFIXES):
            p["score.llm_model"] = (f"{self.score.llm_model} is a Mistral model; clear it to use "
                                    f"{self.llm_provider}'s recommended one")
        if self.render.height <= self.render.width:
            p["render.height"] = "a vertical clip must be taller than it is wide"
        return p


def get_settings() -> Settings:
    """Environment + .env + saved page settings. The app itself uses settings_store.SettingsStore."""
    from .settings_store import SettingsStore
    return SettingsStore().get()
