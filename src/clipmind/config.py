"""Central settings. Everything tunable lives here so nothing is hardcoded in the pipeline."""
from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]  # .../clipmind
PARENT_ENV = ROOT.parent / ".env"  # shared secrets file one level up (holds MISTRAL_API_KEY)


class DetectSettings(BaseModel):
    """Candidate-moment detection."""
    audio_window_s: float = 1.0
    audio_baseline_s: float = 180.0           # rolling baseline length
    audio_jump_db: float = 10.0               # excess over baseline that counts as a shout
    chat_bucket_s: float = 10.0
    chat_baseline_s: float = 180.0
    chat_spike_ratio: float = 2.5             # x the rolling median
    chat_min_messages: int = 5
    chat_delay_s: float = 6.0                 # chat reacts late; shift spikes back
    # relative weights when fusing signals into one excitement timeline
    w_audio: float = 1.0
    w_chat: float = 1.2
    w_heatmap: float = 0.8
    warmup_s: float = 120.0                   # ignore detections right after start
    pre_s: float = 28.0                       # seconds kept before the peak
    post_s: float = 14.0                      # seconds kept after the peak
    min_gap_s: float = 45.0                   # peaks closer than this are merged
    max_candidates: int = 40


class ScoreSettings(BaseModel):
    threshold: float = 6.0                    # 0-10; clips at/above go to the review list
    w_signal: float = 0.4                     # weight of detector strength
    w_llm: float = 0.6                        # weight of the LLM's judgement
    llm_model: str = "ministral-14b-latest"
    llm_batch_size: int = 8                   # candidates per LLM request (free tier = 2 req/min)
    llm_requests_per_minute: int = 2


class FeedbackSettings(BaseModel):
    """Learning from Approve/Reject (see docs/feedback-loop.md)."""
    enabled: bool = True
    min_labels: int = 20                      # learnable labels before a model may be activated
    min_per_class: int = 5                    # ...with at least this many approvals and rejections
    prior_scale: float = 1.0                  # k: logit units per score point; final = threshold + z / k
    prior_sd: float = 0.5                     # how far global weights may move from the rule (higher = learns faster)
    channel_sd: float = 0.3                   # per-channel offsets are shrunk harder
    cv_folds: int = 5
    cv_repeats: int = 4
    min_gain: float = 0.0                     # log-loss improvement required to activate a new model
    min_auc: float = 0.65                     # ...and real ranking skill (0 of 40 random-verdict trials activated)
    retrain_debounce_s: float = 20.0          # bursts of clicks produce one retrain
    explore_per_job: int = 2                  # borderline clips rendered per finished stream (0 = off)
    explore_live_prob: float = 0.15           # chance a borderline live moment is rendered
    explore_band: float = 1.5                 # "borderline" = within this many points below the threshold
    fewshot_examples: int = 6                 # past verdicts shown to the AI judge (0 = off)
    fewshot_min_labels: int = 6
    fewshot_transcript_chars: int = 220
    # reject reasons that say something about the moment itself; others (render problems) are not learned from
    learn_reasons: list[str] = ["", "boring", "needs_context"]


class TitleSettings(BaseModel):
    """YouTube titles for kept clips (see docs/youtube-titles.md)."""
    enabled: bool = True
    options: int = 3                          # alternatives generated per clip
    batch_size: int = 6                       # clips per LLM request
    hard_max: int = 100                       # YouTube's cap
    ideal_min: int = 45
    ideal_max: int = 65                       # roughly what shows before truncation
    name_within_words: int = 5                # streamer name should appear this early
    # well-known names for channels whose handle differs from how people search for them
    aliases: dict[str, str] = {"CarryisLive": "CarryMinati", "CarryMinati": "CarryMinati",
                               "IShowSpeed": "IShowSpeed", "Speed Does Stuff": "IShowSpeed",
                               "Techno Gamerz": "Techno Gamerz", "Ujjwal Gamer": "Techno Gamerz"}


class RenderSettings(BaseModel):
    width: int = 1080
    height: int = 1920
    gameplay_ratio: float = 0.58              # share of frame height for gameplay when facecam is shown
    fps: int = 30
    crf: int = 21
    preset: str = "veryfast"
    caption_font: str = "DejaVu Sans"
    caption_size: int = 74
    use_nvenc: bool = False                   # h264_nvenc on the RTX GPU if available


class WhisperSettings(BaseModel):
    model: str = "small"                      # fits a 4 GB GPU in int8_float16
    device: str = "auto"                      # auto|cuda|cpu
    compute_type: str = "auto"
    beam_size: int = 1


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLIPMIND_", env_file=(str(PARENT_ENV), str(ROOT / ".env")),
        env_nested_delimiter="__", extra="ignore",
    )

    data_dir: Path = ROOT / "data"
    max_workdir_gb: float = 20.0              # hard cap for scratch + clips
    keep_source_hours: float = 6.0            # raw recordings are deleted after this
    mistral_api_key: str = Field(default="", validation_alias="MISTRAL_API_KEY")
    mistral_base_url: str = "https://api.mistral.ai/v1"
    assemblyai_api_key: str = Field(default="", validation_alias="ASSEMBLYAI_API_KEY")
    ytdlp_cookies_from_browser: str = ""      # e.g. "chromium"; only if YouTube keeps bot-checking
    download_pause_s: float = 4.0             # pause between clip downloads (avoids YouTube's bot check)
    transcriber: str = "assemblyai"           # assemblyai | whisper (whisper is also the fallback)
    host: str = "127.0.0.1"
    port: int = 8765
    # live mode
    live_segment_s: int = 10                  # recording chunk length
    live_buffer_min: float = 20.0             # keep this much recorded video on disk
    live_poll_s: float = 15.0                 # how often to re-run detection
    live_min_signal: float = 5.0              # only spend API calls on peaks at least this strong
    live_max_hours: float = 12.0
    live_max_height: int = 1080
    live_stall_s: float = 90.0               # no new chunk this long while recording = hung, restart
    live_max_restarts: int = 20
    live_catchup: bool = True                 # also clip the part that aired before the job started (DVR)
    live_catchup_max_hours: float = 6.0       # how far back to go
    detect: DetectSettings = DetectSettings()
    score: ScoreSettings = ScoreSettings()
    feedback: FeedbackSettings = FeedbackSettings()
    titles: TitleSettings = TitleSettings()
    render: RenderSettings = RenderSettings()
    whisper: WhisperSettings = WhisperSettings()

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "clipmind.sqlite"


def get_settings() -> Settings:
    s = Settings()
    s.data_dir.mkdir(parents=True, exist_ok=True)
    s.jobs_dir.mkdir(parents=True, exist_ok=True)
    return s
