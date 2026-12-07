"""Settings saved from the Settings page, layered over environment / .env / defaults.

- data/settings.json holds only the values changed on the page (nested JSON, readable by hand). Writes are atomic,
  and the previous file is kept as settings.json.bak.
- A save is validated as a whole (field ranges + cross-field rules) before anything is written; invalid saves change
  nothing and say which field is wrong.
- A corrupt or partly invalid file never stops the app: bad entries are skipped and reported on the page.
- API keys are never stored here: they go to the .env file (mode 600) and are never returned by the API.
- Each save builds a new Settings object. Running jobs keep the one they started with; listeners update shared
  state (rate limiter, cookies, learner).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import types
import typing
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ValidationError
from pydantic.fields import FieldInfo

from .config import ENV_FILES, GROUP_HELP, GROUPS, IN_DOCKER, KEYS_FILE, Settings

log = logging.getLogger(__name__)

SECRETS = {"mistral_api_key": "MISTRAL_API_KEY", "llm_api_key": "LLM_API_KEY",
           "assemblyai_api_key": "ASSEMBLYAI_API_KEY", "youtube_client_secret": "YOUTUBE_CLIENT_SECRET",
           "instagram_access_token": "INSTAGRAM_ACCESS_TOKEN"}
FILE_VERSION = 1


# ---------------------------------------------------------------- field walking
def iter_fields(model: type[BaseModel] = Settings, prefix: str = "") -> Iterator[tuple[str, FieldInfo]]:
    """Every leaf setting as (dotted path, field info), in declaration order."""
    for name, f in model.model_fields.items():
        ann = f.annotation
        if isinstance(ann, type) and issubclass(ann, BaseModel):
            yield from iter_fields(ann, f"{prefix}{name}.")
        else:
            yield f"{prefix}{name}", f


FIELDS: dict[str, FieldInfo] = dict(iter_fields())


def meta(f: FieldInfo) -> dict[str, Any]:
    return dict(f.json_schema_extra) if isinstance(f.json_schema_extra, dict) else {}


def editable(path: str) -> bool:
    f = FIELDS.get(path)
    return f is not None and not meta(f).get("readonly") and not meta(f).get("secret")


def get_path(obj: Any, path: str) -> Any:
    for part in path.split("."):
        obj = obj[part] if isinstance(obj, dict) else getattr(obj, part)
    return obj


def flatten(nested: dict, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in nested.items():
        p = f"{prefix}{k}"
        if p in FIELDS:
            out[p] = v
        elif isinstance(v, dict):
            out.update(flatten(v, p + "."))
        else:
            out[p] = v  # unknown key: kept so the caller can report and drop it
    return out


def unflatten(flat: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p, v in flat.items():
        *parents, leaf = p.split(".")
        d = out
        for part in parents:
            d = d.setdefault(part, {})
        d[leaf] = v
    return out


def _dump(s: BaseModel) -> dict[str, Any]:
    return flatten(s.model_dump(mode="json"))


def _type_of(f: FieldInfo) -> tuple[str, list | None]:
    ann = f.annotation
    if typing.get_origin(ann) is Literal:
        return "choice", list(typing.get_args(ann))
    if typing.get_origin(ann) in (types.UnionType, typing.Union):
        ann = next(a for a in typing.get_args(ann) if a is not type(None))
    origin = typing.get_origin(ann) or ann
    kind = {bool: "bool", int: "int", float: "float", dict: "map", list: "list"}.get(origin, "str")  # type: ignore
    return kind, None


def _limits(f: FieldInfo) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for m in f.metadata:
        for attr, key in (("ge", "min"), ("le", "max"), ("min_length", "min_length"), ("max_length", "max_length"),
                          ("multiple_of", "multiple_of"), ("pattern", "pattern")):
            v = getattr(m, attr, None)
            if v is not None:
                out[key] = v
    return out


# settings that behave differently inside the Docker container
DOCKER_NOTES = {
    "downloads.cookies_from_browser": "Running in Docker: the container cannot see your browser, so this does "
                                      "nothing here. Run the app without Docker if you need it.",
}


# ---------------------------------------------------------------- .env secrets
def _env_files() -> list[Path]:
    return list(ENV_FILES)


def _keys_file() -> Path:
    return KEYS_FILE


def env_file_for(var: str) -> Path:
    """The .env file that defines `var` (the later file wins, as in pydantic-settings), else the keys file."""
    for p in reversed(_env_files()):
        if p.exists() and any(_is_var_line(line, var) for line in p.read_text(encoding="utf-8").splitlines()):
            return p
    return _keys_file()


def _is_var_line(line: str, var: str) -> bool:
    s = line.strip()
    s = s[len("export "):].lstrip() if s.startswith("export ") else s
    return s.split("=", 1)[0].strip() == var


def write_env_var(path: Path, var: str, value: str) -> None:
    """Set (or with value "" remove) VAR in a .env file atomically, keeping every other line, mode 600."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    kept = [ln for ln in lines if not _is_var_line(ln, var)]
    if value:
        kept.append(f"{var}={value}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(kept) + ("\n" if kept else ""))
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def test_key(field: str, key: str, s: Settings) -> dict[str, Any]:
    """One cheap authenticated request. The key itself is never logged or returned."""
    if not key and not (field == "llm_api_key" and s.llm_provider == "ollama"):
        return {"ok": False, "message": "no key set"}
    if field == "youtube_client_secret":  # only a full sign-in can check it
        return {"ok": True, "message": "saved: Connect YouTube checks it"}
    if field == "instagram_access_token":
        from .instagram import Instagram
        from .post_errors import PostError
        if not s.instagram_user_id:
            return {"ok": False, "message": "add the Instagram account ID first"}
        try:
            name = Instagram(lambda: s.model_copy(update={"instagram_access_token": key})).check()
        except PostError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True, "message": f"works: @{name}"}
    try:
        if field in ("mistral_api_key", "llm_api_key"):
            from .providers import PROVIDERS, resolve
            # the Mistral key is tested against Mistral even while another provider is chosen
            p = resolve(s.model_copy(update={"llm_provider": "mistral", "llm_base_url": ""})) if field == "mistral_api_key" else resolve(s)
            if p.name == "ollama" and field == "llm_api_key":
                return {"ok": True, "message": "Ollama needs no key"}
            h = ({"x-api-key": key, "anthropic-version": "2023-06-01"} if PROVIDERS[p.name].style == "anthropic"
                 else {"Authorization": f"Bearer {key}"})
            r = httpx.get(f"{p.base_url}/models", headers=h, timeout=15)
        else:
            r = httpx.get("https://api.assemblyai.com/v2/transcript", params={"limit": 1},
                          headers={"authorization": key}, timeout=15)
    except httpx.HTTPError as e:
        return {"ok": False, "message": f"could not reach the service ({type(e).__name__})"}
    if r.status_code == 200:
        return {"ok": True, "message": "key works"}
    if r.status_code in (401, 403):
        return {"ok": False, "message": "the service rejected this key"}
    return {"ok": False, "message": f"unexpected answer from the service (HTTP {r.status_code})"}


# ---------------------------------------------------------------- the store
class SettingsStore:
    def __init__(self, **init: Any):
        """`init` = fixed values that beat everything (tests pass data_dir)."""
        self._init = init
        self._lock = threading.RLock()
        self._listeners: list[Callable[[Settings], None]] = []
        self.saved: dict[str, Any] = {}
        self.problem = ""
        self.current = self._load()

    # ---- reading
    def get(self) -> Settings:
        return self.current

    def subscribe(self, fn: Callable[[Settings], None]) -> None:
        self._listeners.append(fn)

    def _base(self) -> Settings:
        return Settings(**self._init)

    def _build(self, flat: dict[str, Any]) -> tuple[Settings | None, dict[str, str]]:
        """Settings with `flat` saved values applied, or the problems found (field path -> message)."""
        errors: dict[str, str] = {p: "unknown setting" for p in flat if p not in FIELDS}
        errors.update({p: "can't be changed here" for p in flat if p in FIELDS and not editable(p)})
        if errors:
            return None, errors
        try:
            s = Settings(**{**unflatten(flat), **self._init})
        except ValidationError as e:
            for err in e.errors():
                loc = [str(x) for x in err["loc"]]
                path = next((".".join(loc[:i]) for i in range(len(loc), 0, -1) if ".".join(loc[:i]) in FIELDS),
                            ".".join(loc))
                errors.setdefault(path, err["msg"])
            return None, errors
        return (None, p) if (p := s.problems()) else (s, {})

    def _load(self) -> Settings:
        base = self._base()
        base.data_dir.mkdir(parents=True, exist_ok=True)
        base.jobs_dir.mkdir(parents=True, exist_ok=True)
        self.path = base.data_dir / "settings.json"
        flat: dict[str, Any] = {}
        if self.path.exists():
            try:
                doc = json.loads(self.path.read_text(encoding="utf-8"))
                flat = flatten(doc.get("settings", {}) if isinstance(doc, dict) else {})
            except Exception as e:
                self.problem = f"settings.json could not be read ({e}); using defaults. The file was left as it is."
                log.warning(self.problem)
                return base
        s, errors = self._build(flat)
        skipped: dict[str, str] = {}
        while s is None and errors:  # drop what's wrong, keep the rest
            skipped.update(errors)
            for p in [p for p in errors if p in flat] or list(flat)[:1]:
                flat.pop(p, None)
            if not flat:
                s = base
                break
            s, errors = self._build(flat)
        if skipped:
            self.problem = "Some saved settings were invalid and are ignored: " + "; ".join(
                f"{p}: {m}" for p, m in skipped.items())
            log.warning(self.problem)
        self.saved = flat
        return s or base

    # ---- page schema
    def schema(self) -> dict[str, Any]:
        cur, base = _dump(self.current), _dump(self._base())
        defaults = _dump(Settings.model_construct())
        fields = []
        for path, f in FIELDS.items():
            m = meta(f)
            kind, choices = _type_of(f)
            flags: dict[str, Any] = {k: m[k] for k in ("advanced", "unit", "restart", "readonly", "step",
                                                       "complement") if k in m}
            item: dict[str, Any] = {"path": path, "label": f.title or path, "help": f.description or "",
                                    "type": m.get("kind") or kind, "group": m.get("group", "app"), **flags,
                                    "choices": m.get("choices") or choices, **_limits(f)}
            if m.get("secret"):
                var = SECRETS[path]
                item.update(secret=True, set=bool(cur.get(path)), locked=var in os.environ,
                            where=("environment variable" if var in os.environ else str(env_file_for(var))))
            else:
                item.update(value=cur.get(path), default=defaults.get(path), env=base.get(path),
                            source="saved" if path in self.saved else
                            ("env" if base.get(path) != defaults.get(path) else "default"))
            if IN_DOCKER and path in DOCKER_NOTES:
                item["note"] = DOCKER_NOTES[path]
            fields.append(item)
        return {"groups": GROUPS, "group_help": GROUP_HELP, "fields": fields, "problem": self.problem, "file": str(self.path)}

    # ---- writing
    def save(self, changes: dict[str, Any], reset: list[str] | None = None) -> dict[str, Any]:
        """Apply page changes atomically. Values equal to the environment/default value are not stored."""
        with self._lock:
            flat = {p: v for p, v in self.saved.items() if p not in (reset or [])}
            flat.update(changes)
            s, errors = self._build(flat)
            if s is None:
                return {"ok": False, "errors": errors}
            base = _dump(self._base())
            now = _dump(s)
            flat = {p: now[p] for p in flat if now[p] != base.get(p)}
            before = _dump(self.current)
            changed = [p for p in FIELDS if before.get(p) != now.get(p)]
            self._write(flat)
            self.saved, self.current, self.problem = flat, s, ""
        self._notify(s)
        restart = [p for p in changed if meta(FIELDS[p]).get("restart")]
        return {"ok": True, "changed": changed, "restart": restart}

    def _write(self, flat: dict[str, Any]) -> None:
        doc = {"version": FILE_VERSION, "settings": unflatten(flat)}
        tmp = self.path.with_name("settings.json.tmp")
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if self.path.exists():
            os.replace(self.path, self.path.with_name("settings.json.bak"))
        os.replace(tmp, self.path)

    def set_secret(self, field: str, value: str) -> dict[str, Any]:
        if field not in SECRETS:
            return {"ok": False, "message": "not a key"}
        var, value = SECRETS[field], value.strip()
        if var in os.environ:
            return {"ok": False, "message": f"{var} is set as an environment variable, which wins over the .env file;"
                                            " change it where that variable is set"}
        if any(ch.isspace() for ch in value) or len(value) > 400:
            return {"ok": False, "message": "that doesn't look like an API key"}
        with self._lock:
            write_env_var(env_file_for(var), var, value)
            s = self.current = self._build(self.saved)[0] or self._base()
        self._notify(s)
        return {"ok": True, "message": "saved" if value else "removed"}

    def test_secret(self, field: str, value: str = "") -> dict[str, Any]:
        if field not in SECRETS:
            return {"ok": False, "message": "not a key"}
        return test_key(field, value.strip() or getattr(self.current, field), self.current)

    def _notify(self, s: Settings) -> None:
        for fn in self._listeners:
            try:
                fn(s)
            except Exception as e:
                log.warning("applying new settings failed in %s: %s", getattr(fn, "__name__", fn), e)
