from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import asdict, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


_TOKEN_RE = re.compile(r"[a-z0-9]+|[\u3400-\u9fff]+")


def normalize_text(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(_TOKEN_RE.findall(text.casefold()))


def strip_dblp_disambiguation_suffix(value: str | None) -> str:
    """Remove DBLP's trailing four-digit same-name label from a display name."""
    return re.sub(r"\s+\d{4}$", "", (value or "").strip()).strip()


def normalize_title(value: str | None) -> str:
    return normalize_text(value)


def normalize_doi(value: str | None) -> str | None:
    text = (value or "").strip().casefold()
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text)
    text = re.sub(r"^doi:\s*", "", text).strip().rstrip("./")
    return text or None


def normalize_openalex_id(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    return text.rsplit("/", 1)[-1].upper()


def normalize_orcid(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    text = text.rsplit("/", 1)[-1].upper()
    return text if re.fullmatch(r"\d{4}-\d{4}-\d{4}-[\dX]{4}", text) else None


def canonical_url(value: str | None) -> str | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            return None
        host = parts.netloc.casefold()
        path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
        tracking = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"}
        query = urlencode(
            [
                (key, item)
                for key, item in parse_qsl(parts.query, keep_blank_values=True)
                if not key.casefold().startswith("utm_") and key.casefold() not in tracking
            ]
        )
        return urlunsplit((parts.scheme.casefold(), host, path, query, ""))
    except ValueError:
        return None


def token_sequence(value: str | None) -> list[str]:
    output: list[str] = []
    for token in _TOKEN_RE.findall(normalize_text(value)):
        if re.fullmatch(r"[\u3400-\u9fff]+", token) and len(token) > 1:
            output.extend(token[index : index + 2] for index in range(len(token) - 1))
        else:
            output.append(token)
    return output


def tokens(value: str | None) -> set[str]:
    return set(token_sequence(value))


def stable_hash(value: Any) -> str:
    payload = json.dumps(to_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def content_id(prefix: str, *parts: str | None, length: int = 20) -> str:
    body = "\x1f".join(part or "" for part in parts)
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest()[:length]
    return f"{prefix}_{digest}"


def to_jsonable(value: Any) -> Any:
    if is_dataclass(value):
        return {key: to_jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    return value


def atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_json(path: Path, value: Any) -> None:
    atomic_write_text(path, json.dumps(to_jsonable(value), ensure_ascii=False, indent=2) + "\n")
