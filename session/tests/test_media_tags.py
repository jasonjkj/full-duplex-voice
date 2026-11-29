"""MEDIA: 图片/视频：和微信同一条标签，路径不进字幕。"""
from pathlib import Path

import pytest

from session.core.media_tags import (
    MediaTagStream, load_image_or_video, media_part_slices,
)


def _feed_chars(text: str) -> tuple[str, list[str]]:
    filt = MediaTagStream()
    out: list[str] = []
    paths: list[str] = []
    for ch in text:
        piece, found = filt.feed(ch)
        out.append(piece)
        paths.extend(found)
    piece, found = filt.flush()
    out.append(piece)
    paths.extend(found)
    return "".join(out), paths


def test_plain_text_passes_through():
    text, paths = _feed_chars("给你看。今天天气不错。")
    assert text == "给你看。今天天气不错。"
    assert paths == []


def test_underscore_in_path_is_not_a_break():
    text, paths = _feed_chars("MEDIA:/tmp/test_turn/shot.jpg\n好")
    assert paths == ["/tmp/test_turn/shot.jpg"]
    assert "MEDIA:" not in text
    assert text == "好"


def test_image_tag_stripped_and_path_kept():
    text, paths = _feed_chars("给你看。\nMEDIA:/tmp/周庄 双桥/0.jpg\n好看。")
    assert paths == ["/tmp/周庄 双桥/0.jpg"]
    assert "MEDIA:" not in text
    assert "/tmp/" not in text
    assert "给你看。" in text and "好看。" in text


def test_emphasis_and_glued_tags():
    text, paths = _feed_chars("**MEDIA:/a.jpg**MEDIA:/b.mp4 结束")
    assert paths == ["/a.jpg", "/b.mp4"]
    assert "MEDIA:" not in text
    assert text.endswith("结束")


def test_non_image_tag_stays_in_text():
    text, paths = _feed_chars("说明\nMEDIA:/tmp/a.pdf\n下一句")
    assert paths == []
    assert "MEDIA:/tmp/a.pdf" in text
    assert "下一句" in text


def test_incomplete_tag_is_held_until_flush():
    filt = MediaTagStream()
    piece, paths = filt.feed("看 MEDIA:/tmp/a.jp")
    assert paths == []
    assert "MEDIA:" not in piece
    assert "/tmp/" not in piece
    piece2, paths2 = filt.flush()
    assert paths2 == []  # 后缀还不是图片
    assert "MEDIA:/tmp/a.jp" in piece + piece2


def test_load_image_and_reject_secret(tmp_path: Path):
    img = tmp_path / "0.jpg"
    img.write_bytes(b"\xff\xd8\xff\xd9")
    info, reason = load_image_or_video(str(img))
    assert reason == ""
    assert info["kind"] == "image"
    assert info["mime"] == "image/jpeg"
    assert info["data"] == b"\xff\xd8\xff\xd9"

    secret = tmp_path / ".ssh" / "id.jpg"
    secret.parent.mkdir()
    secret.write_bytes(b"\xff\xd8\xff\xd9")
    info, reason = load_image_or_video(str(secret))
    assert info is None and reason == "denied"

    # 平台无关：用 tmp_path 造一个**绝对但不存在**的路径。
    # 以前写死 /tmp/... 在 Windows 上 Path.is_absolute() 为 False，会先撞 "not-absolute"，
    # 断言 "missing" 必红。
    missing, reason = load_image_or_video(str(tmp_path / "no-such-file.jpg"))
    assert missing is None and reason == "missing"


def test_video_kind_and_chunking(tmp_path: Path):
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"0123456789")
    info, reason = load_image_or_video(str(vid))
    assert reason == "" and info["kind"] == "video"
    assert info["mime"] == "video/mp4"
    parts = media_part_slices(info["data"], 4)
    assert parts == [b"0123", b"4567", b"89"]


@pytest.mark.asyncio
async def test_turn_delivers_image_without_speaking_the_path(tmp_path, monkeypatch):
    img = tmp_path / "shot.jpg"
    img.write_bytes(b"\xff\xd8\xffJPEG")
    # 家目录展开也能发（微信侧同样收绝对路径和 ~/）。
    # 平台无关：POSIX 的 expanduser 认 HOME，Windows 认 USERPROFILE —— 两个都指到 tmp_path。
    # 只设 HOME 时，Windows 上 ~ 仍展开到真实用户目录，home.jpg 找不到 → 少一张图、必红。
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / "home.jpg").write_bytes(b"\xff\xd8\xffHOME")

    from session.tests.test_session import make_session

    reply = f"给你看。\nMEDIA:{img}\nMEDIA:~/home.jpg\n好看。"
    sess = make_session(llm_reply=reply)
    await sess.services.asr.warmup()
    await sess.start_turn(b"", text="发张图")
    await sess.turn

    deltas = "".join(e.get("text") or "" for e in sess.ws.events if e.get("type") == "response.text.delta")
    done = next(e for e in sess.ws.events if e.get("type") == "response.text.done")
    assert "MEDIA:" not in deltas
    assert str(img) not in deltas
    assert "给你看" in deltas and "好看" in deltas
    assert "MEDIA:" not in done["text"]
    assert "给你看" in done["text"]

    images = [(h, p) for h, p in sess.ws.audio if h.get("type") == "image"]
    assert [h["mime"] for h, _ in images] == ["image/jpeg", "image/jpeg"]
    assert images[0][1] == b"\xff\xd8\xffJPEG"
    assert images[1][1] == b"\xff\xd8\xffHOME"
    assert all(h["last"] is True and h["part"] == 0 for h, _ in images)

    assistant = [m for m in sess.history if m["role"] == "assistant"][-1]["content"]
    assert f"MEDIA:{img}" in assistant
    assert "MEDIA:~/home.jpg" in assistant


@pytest.mark.asyncio
async def test_turn_missing_image_does_not_leak_path():
    from session.tests.test_session import make_session

    missing = "/tmp/zhiqiu-missing-shot.jpg"
    sess = make_session(llm_reply=f"MEDIA:{missing}")
    await sess.services.asr.warmup()
    await sess.start_turn(b"", text="图呢")
    await sess.turn
    deltas = "".join(e.get("text") or "" for e in sess.ws.events if e.get("type") == "response.text.delta")
    done = next(e for e in sess.ws.events if e.get("type") == "response.text.done")
    assert missing not in deltas and missing not in done["text"]
    assert "图片发不出去" in deltas and "图片发不出去" in done["text"]
    assert not [h for h, _ in sess.ws.audio if h.get("type") == "image"]
    assistant = [m for m in sess.history if m["role"] == "assistant"][-1]["content"]
    # P1-3：没送达就不写 MEDIA:，否则下一轮模型会以为自己发过这张图
    assert f"MEDIA:{missing}" not in assistant
