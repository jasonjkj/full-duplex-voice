"""从模型回复里拆出微信同款 ``MEDIA:`` 图片/视频。

Gateway 推微信时，最终回复里单独的 ``MEDIA:<绝对路径>`` 会被从正文拿掉，
按后缀当图片或视频单独发出（``weixin.py`` 的 image_item / video_item）。
语音链路用同一条标签：路径不进字幕、不进 TTS，文件按下行二进制帧推给客户端。

这里只接图片和视频。别的后缀留在正文里，不当附件吞掉。
"""
from __future__ import annotations

import re
from pathlib import Path

MARK = "MEDIA:"
# 单帧载荷上限：网关 WebSocket 缺省 max_msg_bytes = 4MiB，头还要占一点。
MEDIA_CHUNK = 512 * 1024
IMAGE_LIMIT = 12 * 1024 * 1024
VIDEO_LIMIT = 80 * 1024 * 1024

IMAGE_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}
VIDEO_MIME = {
    ".mp4": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".3gp": "video/3gpp",
}

# 下划线只当作标签两侧的强调符，不能当路径里的停顿：``test_turn/shot.jpg`` 很常见。
_WRAP = set("`\"'*_")
_STOP = set("`\"'*")
# 空格不算硬边界：``周庄 双桥/0.jpg`` 这种路径要能收完。
_HARD = set("\r\n`\"'") | set("（）〈〉《》：，。；！？、【】“”‘’")
_TERMINATORS = _HARD | _WRAP | set(" \t,;:)\\]}>")
_DENY_PARTS = {".ssh", ".gnupg", ".aws", ".kube"}
_DENY_NAMES = {".env", ".env.local", "id_rsa", "id_ed25519"}
_NAME_SAFE = re.compile(r"[^\w.\-]+", re.UNICODE)


def kind_of(path: str) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_MIME:
        return "image"
    if ext in VIDEO_MIME:
        return "video"
    return None


def mime_of(path: str) -> str | None:
    ext = Path(path).suffix.lower()
    return IMAGE_MIME.get(ext) or VIDEO_MIME.get(ext)


def media_part_slices(data: bytes, chunk: int = MEDIA_CHUNK) -> list[bytes]:
    if not data:
        return []
    step = chunk if chunk > 0 else MEDIA_CHUNK
    return [data[i:i + step] for i in range(0, len(data), step)]


def load_image_or_video(path: str) -> tuple[dict | None, str]:
    """读一张可下发的图片或视频。失败时第二项是原因，不把路径回给客户端。"""
    raw = str(path or "").strip().strip("`\"'*_")
    if not raw or "\x00" in raw:
        return None, "empty"
    try:
        expanded = Path(raw).expanduser()
    except (OSError, RuntimeError, ValueError):
        return None, "bad-path"
    if not expanded.is_absolute():
        return None, "not-absolute"
    try:
        resolved = expanded.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return None, "missing"
    if not resolved.is_file():
        return None, "missing"
    ext = resolved.suffix.lower()
    if ext in IMAGE_MIME:
        kind, mime, limit = "image", IMAGE_MIME[ext], IMAGE_LIMIT
    elif ext in VIDEO_MIME:
        kind, mime, limit = "video", VIDEO_MIME[ext], VIDEO_LIMIT
    else:
        return None, "not-media"
    if _denied(resolved):
        return None, "denied"
    try:
        size = resolved.stat().st_size
    except OSError:
        return None, "missing"
    if size <= 0:
        return None, "empty"
    if size > limit:
        return None, "too-big"
    try:
        data = resolved.read_bytes()
    except OSError:
        return None, "missing"
    name = _NAME_SAFE.sub("_", resolved.name).strip("._")[:80] or kind
    return {"kind": kind, "mime": mime, "name": name, "data": data, "path": str(resolved)}, ""


def _denied(path: Path) -> bool:
    posix = path.as_posix()
    for prefix in ("/etc", "/private/etc", "/proc", "/sys", "/dev"):
        if posix == prefix or posix.startswith(prefix + "/"):
            return True
    parts = {p.lower() for p in path.parts}
    if parts & _DENY_PARTS:
        return True
    name = path.name.lower()
    if name in _DENY_NAMES or name.endswith(".pem"):
        return True
    return False


def _is_mark_prefix(text: str) -> bool:
    """``text`` 是不是「最多 3 个强调符 + MEDIA:」的前缀。"""
    if len(text) > 3 + len(MARK):
        return False
    i = 0
    while i < len(text) and i < 3 and text[i] in _WRAP:
        i += 1
    if i == len(text):
        return True  # 纯强调符，可能是 ``**MEDIA:`` 的开头
    return MARK.startswith(text[i:])


def _hold_len(buf: str) -> int:
    n = min(len(buf), 3 + len(MARK))
    for k in range(n, 0, -1):
        if _is_mark_prefix(buf[-k:]):
            return k
    return 0


def _find_mark(buf: str) -> int:
    idx = buf.find(MARK)
    if idx < 0:
        return -1
    lead = idx
    n = 0
    while lead > 0 and n < 3 and buf[lead - 1] in _WRAP:
        lead -= 1
        n += 1
    return lead


def _parse_tag(rest: str, final: bool) -> tuple[str, str | None, int]:
    """从 ``rest``（以强调符或 MEDIA: 开头）拆一个标签。

    返回 ``(status, path, consumed)``。
    status = hold 时 consumed 无意义，调用方整段留下。
    """
    mark_at = None
    for k in range(0, min(3, len(rest)) + 1):
        if rest.startswith(MARK, k) and all(c in _WRAP for c in rest[:k]):
            mark_at = k
            break
    if mark_at is None:
        return "text", None, 1
    i = mark_at + len(MARK)
    while i < len(rest) and rest[i] in " \t":
        i += 1
    if i >= len(rest):
        return ("text", None, len(rest)) if final else ("hold", None, 0)
    start = i
    j = start
    chosen: int | None = None
    while j < len(rest):
        if j > start and rest.startswith(MARK, j):
            break
        ch = rest[j]
        if ch in _HARD or ch in _STOP:
            break
        j += 1
        if rest[j - 1] in " \t":
            continue
        cand = rest[start:j]
        if kind_of(cand) is None:
            continue
        boundary = j >= len(rest) or rest[j] in _TERMINATORS or rest.startswith(MARK, j)
        if not boundary:
            continue
        if j >= len(rest) and not final:
            return "hold", None, 0
        chosen = j
        break
    if chosen is not None:
        end = chosen
        emph = 0
        while end < len(rest) and emph < 3 and rest[end] in _WRAP:
            end += 1
            emph += 1
        if rest.startswith("\r\n", end):
            end += 2
        elif end < len(rest) and rest[end] in "\r\n":
            end += 1
        return "media", rest[start:chosen], end
    if j >= len(rest) and not final:
        return "hold", None, 0
    end = j
    if rest.startswith("\r\n", end):
        end += 2
    elif end < len(rest) and rest[end] in "\r\n":
        end += 1
    if end <= 0:
        end = 1
    return "text", None, end


class MediaTagStream:
    """流式拆标签。没写完的 ``MEDIA:`` 先扣住，避免路径被念出来。"""

    def __init__(self):
        self.buf = ""

    def feed(self, piece: str) -> tuple[str, list[str]]:
        self.buf += piece or ""
        return self._drain(final=False)

    def flush(self) -> tuple[str, list[str]]:
        return self._drain(final=True)

    def _drain(self, final: bool) -> tuple[str, list[str]]:
        out: list[str] = []
        paths: list[str] = []
        while self.buf:
            lead = _find_mark(self.buf)
            if lead < 0:
                if final:
                    out.append(self.buf)
                    self.buf = ""
                else:
                    k = _hold_len(self.buf)
                    out.append(self.buf[:-k] if k else self.buf)
                    self.buf = self.buf[-k:] if k else ""
                break
            status, path, n = _parse_tag(self.buf[lead:], final)
            if status == "hold":
                out.append(self.buf[:lead])
                self.buf = self.buf[lead:]
                break
            if status == "media" and path:
                out.append(self.buf[:lead])
                paths.append(path)
                self.buf = self.buf[lead + n:]
                continue
            out.append(self.buf[:lead + max(n, 1)])
            self.buf = self.buf[lead + max(n, 1):]
        return "".join(out), paths
