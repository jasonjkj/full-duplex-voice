"""出站发送：WS 文本帧 / 音频帧 / 媒体分片帧。

S1 搬家（2026-11-04）：三个方法从 `session.py` **逐字搬出**（零语义变化），
`Session` 通过继承直接复用同一批函数对象（`Session.send_json is OutboundMixin.send_json`），
调用点（含 `turn.py`）与导入路径一律不变。

`seq` 仍是 `Session` 的**实例级状态**，不随本模块搬走：`turn.py` 直接 `s.seq += 1`、
`session.py` 的 `interrupt` / `notify_turn_final` 也读写它 —— 它不属于发送函数独占。

纪律：本模块只做报文下发，不含判断/计时/状态迁移语义；任何行为改动必须另开一笔提交并附回归用例。

返回契约（2026-11-05 显式写清，复核意见 B2）：
- `send_json` / `send_audio` 是「尽力而为」：失败只可能是连接已断，整轮本就要作废，
  调用方没有可执行的补救动作，所以不返回 bool（返回了也没人处理）；
- `send_media` 必须返回 bool：中途失败要触发「图片发不出去」旁白，
  否则用户看到的是「图没了且没提示」。
新增出站方法时按「调用方是否需要补救动作」决定要不要返回值，别为了整齐统一签名。
"""
from __future__ import annotations

import json

from .media_tags import MEDIA_CHUNK, media_part_slices


def _audio_seconds(data: bytes, mime: str | None) -> float:
    """一段下行音频的**保守下限时长**（秒）。

    只服务于 playback 兜底：cap 必须 ≥ 真实播放时长，否则长回答会被从中间掐断。
    pcm 可精确算（16k/mono/16bit）；压缩格式拿不到真实时长，按 16kbps 下限估
    （估长是安全的：兜底只会晚触发，不会提前收尾）。
    """
    if not data:
        return 0.0
    if mime and "pcm" in mime:
        return len(data) / (16000 * 2)
    return len(data) / 2000.0


class OutboundMixin:
    def take_seq(self) -> int:
        """取一个下行序号并返回**真实号**（一次调用只 +1）。

        媒体分片必须由调用方在进入任何 await 之前取号并持有：中途失败/被取消时
        `media_abort` 才能用真实取到的号作废，而不是靠 `before + 1` 外部推导
        （2026-11-05 口径：推导会在「取号前插 await」时悄悄复活旧 bug）。
        音频仍按既有约定：调用方 `seq += 1`，`send_audio` 只取当前值。
        """
        self.seq += 1
        return self.seq

    # ---------------------------------------------------------------- 下行
    async def send_json(self, obj: dict):
        if getattr(self.ws, "closed", False):
            return
        try:
            await self.ws.send_str(json.dumps(obj, ensure_ascii=False))
        except (ConnectionResetError, RuntimeError):
            pass

    async def send_audio(self, gen: int, sentence: int, data: bytes, last: bool | None = None,
                         mime: str | None = None):
        """下行一段音频。

        mime = **这段音频的真实格式**，由产出它的 provider 声明、经 pipeline 透传过来
        （兜底链各环格式可以不同，落到哪环就报哪环）。不传则沿用 audio 域缺省 mp3。

        2026-11-02 免费档根治：若 services 开了服务器侧 mp3→pcm 直通（`pcm_transcode`），
        且这段是 mp3，则在此转成 pcm 并改写 mime —— 客户端现有 pcm 直通路径零改动接管，
        消除逐句独立解码的 encoder delay/padding 卡顿。解码失败自动回退 mp3（不丢句）。
        """
        if getattr(self.ws, "closed", False):
            return
        # 入口同步取号：转码 await 期间 send_media 可能自增 seq，取晚了会与媒体重号。
        seq = self.seq
        a = self.services.audio
        transcode = getattr(self.services, "pcm_transcode", None)
        if transcode is not None and mime:
            mime, data = await transcode(mime, data)
        # 隐式契约：seq 的自增责任在调用方（turn.py 每段音频前 `seq += 1`），本函数只取当前值。
        # 累计本轮音频时长：playback 兜底要等「真的播完」才触发（见 playback._playback_cap）。
        self._turn_audio_s += _audio_seconds(data, mime)
        kw = {"gen": gen, "seq": seq, "sentence": sentence, "last": last}
        if mime:
            kw["mime"] = mime
        frame = a.pack_audio(a.audio_header(**kw), data)
        try:
            await self.ws.send_bytes(frame)
        except (ConnectionResetError, RuntimeError):
            pass

    async def send_media(self, gen: int, info: dict, seq: int) -> bool:
        """下发一张图片或一段视频。帧壳与音频相同，``type`` 为 image / video。

        大文件按片切开，避免顶破 WebSocket 的单帧上限。同一份媒体共用一个 seq，
        ``part`` 从 0 起，最后一片 ``last: true``。

        **seq 由调用方经 `take_seq()` 显式取得后传入**，本函数不再自增：这样取消窗口
        （`CancelledError` 从分片 await 里抛出）中调用方手里仍有真实号，可补 `media_abort`。
        返回是否**全部**分片发完：中途失败即 `False`（剩余片不再发，seq 按约定不回收），
        由调用方补一句旁白——否则客户端永远拼不齐，用户看到的是「图没了且没提示」。
        """
        if getattr(self.ws, "closed", False):
            return False
        data = info.get("data") or b""
        parts = media_part_slices(data, MEDIA_CHUNK)
        if not parts:
            return False
        kind = info.get("kind") or "image"
        for i, part in enumerate(parts):
            header = {
                "type": kind,
                "gen": gen,
                "seq": seq,
                "mime": info.get("mime") or "application/octet-stream",
                "name": info.get("name") or kind,
                "part": i,
                "last": i == len(parts) - 1,
            }
            frame = self.services.audio.pack_audio(header, part)
            try:
                await self.ws.send_bytes(frame)
            except (ConnectionResetError, RuntimeError):
                return False
        return True
