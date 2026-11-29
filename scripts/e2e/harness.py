"""E2E 公共 harness（spec §8.2 配套）。

- make_config：临时 fake 化配置生成（asr/llm/tts 全 fake、随机空闲端口、token
  场景化、运行态 home 隔离进 tmp，不碰仓内 config.yaml 与 ~/.doubao/voice）。
- Server：后台子进程起 `python -m gateway.bff serve --config <tmp> --port <p>`，
  轮询 /api/health 待就绪，stdout 后台回收（失败时带日志）；`ws_url` 走
  `/api/ws-ticket` 换一次性票（现行口径），`ws_url_query_token` 是 legacy `?token=` 入口。
- WsClient：WS 客户端封装（后台读协程收事件/音频帧进队列 + 全量留痕；发 PCM /
  发控制消息；wait/wait_event/事件标记位）。
- 音频 fixture：numpy 合成正弦语音段 / 静音 / 白噪，PCM16 LE 16k mono bytes。
"""
from __future__ import annotations

import asyncio
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import numpy as np
import websockets
import yaml
from websockets.exceptions import ConnectionClosed

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 320
FRAME_BYTES = FRAME_SAMPLES * 2                  # 640

DEFAULT_REPLY = "收到，这是第一句测试回复。这里是第二句，用来验证按句下发。"
MP3_PREFIX = b"\xff\xfb"  # fake tts 产物帧头（合法 mp3 帧头）


class E2EFailure(AssertionError):
    """断言失败：场景 main 捕获后 exit 1。"""


def check(cond, msg: str):
    if not cond:
        raise E2EFailure(msg)


# ------------------------------------------------------------------ 音频 fixture
def _to_pcm16(x: np.ndarray) -> bytes:
    return (np.clip(x, -1.0, 1.0) * 32767).astype("<i2").tobytes()


def sine_pcm(seconds: float, freq: float = 220.0, amp: float = 0.3) -> bytes:
    """正弦「语音段」：rms≈amp/√2，远高于 thr_barge_guard=0.010。"""
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    return _to_pcm16(amp * np.sin(2 * np.pi * freq * t))


def silence_pcm(seconds: float) -> bytes:
    return b"\x00" * int(SAMPLE_RATE * seconds) * 2


def noise_pcm(seconds: float, amp: float = 0.002, seed: int = 7) -> bytes:
    """低幅白噪：rms≈amp/√3 < thr_idle=0.007，不应触发 VAD。"""
    rng = np.random.default_rng(seed)
    return _to_pcm16(rng.uniform(-amp, amp, int(SAMPLE_RATE * seconds)))


def utterance_pcm(speech_s: float = 1.0, tail_silence_s: float = 0.8) -> bytes:
    """一段能被 energy VAD 判 start→end 的整句（正弦 + 尾静音 > silence_ms=600）。"""
    return sine_pcm(speech_s) + silence_pcm(tail_silence_s)


# ------------------------------------------------------------------ 临时配置
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_config(workdir: Path, *, port: int, token: str = "",
                asr_text: str = "测试识别", asr_extra: dict | None = None,
                llm_reply: str = DEFAULT_REPLY,
                tts_provider: str = "fake",
                tts_providers: dict | None = None,
                barge: dict | None = None) -> Path:
    """生成 fake 化临时 config（结构对齐仓内 config.yaml，provider 全 fake）。"""
    cfg = {
        "service": {"name": "doubao-voice-e2e", "bind": "127.0.0.1", "port": port,
                    "token": token, "home": str(workdir / "home")},
        "gateway": {"static_dir": "app/static", "heartbeat_s": 25,
                    "max_msg_bytes": 4194304, "protocol_version": 1},
        "audio": {"in": {"format": "pcm16", "sample_rate": 16000, "channels": 1,
                         "frame_ms": 20},
                  "out": {"format": "mp3"}},
        "vad": {"provider": "energy", "providers": {"energy": {
            "frame_ms": 20, "preroll_ms": 300, "min_speech_ms": 240,
            "guard_min_speech_ms": 500,
            "silence_ms": 450, "max_utterance_s": 12,
            "thr_idle": 0.007, "thr_barge_guard": 0.010,
            "noise_ema": {"up": 0.02, "down": 0.98, "cap": 0.05}}}},
        "asr": {"provider": "fake", "warmup_on_boot": True,
                "providers": {"fake": {"text": asr_text, **(asr_extra or {})}}},
        "llm": {"provider": "fake", "history_turns": 20,
                "persona": {"inject": "client", "system_prompt": "e2e 测试"},
                "providers": {"fake": {"reply": llm_reply}}},
        "tts": {"provider": tts_provider, "concurrency": 1, "lookahead": 1,
                "sentence": {"delimiters": "。！？!?；;…\n", "min_chars": 3,
                             "hard_wrap_chars": 26, "comma": "，,"},
                "providers": tts_providers or {"fake": {"type": "fake"}}},
        "session": {"idle_close_minutes": 0, "append_partial_on_interrupt": False},
        "barge": barge or {"mode": "keyword",
                           "keywords": ["打断", "停下"], "min_audio_s": 0.3},
    }
    path = workdir / "config.yaml"
    path.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return path


# ------------------------------------------------------------------ 服务进程
class Server:
    """后台起服务；with 语义保证退出。

    连 WS 有两种口径（gateway 已封禁 query token）：

    - `ws_url`（默认，现行口径）：先 `POST /api/ws-ticket`（`Authorization: Bearer`）
      换一张一次性票，再连 `ws://.../ws?ticket=<票>`；换票失败直接抛 E2EFailure，
      **不会**静默回退到 `?token=`。
    - `ws_url_query_token`（legacy）：`ws://.../ws?token=<长期 token>`，仅给
      `scenario_auth_fail_closed` 这类「故意验证 query token 会被拒（4401）」的场景用。
    """

    def __init__(self, *, token: str = "", asr_text: str = "测试识别",
                 asr_extra: dict | None = None, llm_reply: str = DEFAULT_REPLY,
                 tts_provider: str = "fake", tts_providers: dict | None = None,
                 barge: dict | None = None):
        self.token = token
        self.workdir = Path(tempfile.mkdtemp(prefix="doubao-e2e-"))
        self.port = free_port()
        self.cfg_path = make_config(
            self.workdir, port=self.port, token=token, asr_text=asr_text,
            asr_extra=asr_extra, llm_reply=llm_reply,
            tts_provider=tts_provider, tts_providers=tts_providers, barge=barge)
        self.proc: subprocess.Popen | None = None
        self.log_lines: list[str] = []
        self.health: dict = {}
        # 换票用的 HTTP 会话（keep-alive 复用；进程内同一场景共用一条连接）
        self._http: http.client.HTTPConnection | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    # ---------------- HTTP 会话（换票）
    def _close_http(self):
        if self._http is not None:
            self._http.close()
            self._http = None

    def _post(self, path: str, headers: dict,
              timeout: float = 5) -> tuple[int, str]:
        """用 Server 持有的 keep-alive 连接发一次 POST，返回 (状态码, 响应体)。"""
        err: Exception | None = None
        for attempt in (0, 1):
            if self._http is None:
                self._http = http.client.HTTPConnection(
                    "127.0.0.1", self.port, timeout=timeout)
            try:
                self._http.request("POST", path, body=b"", headers=headers)
                resp = self._http.getresponse()
                return resp.status, resp.read().decode("utf-8", "replace")
            except (http.client.HTTPException, OSError) as e:
                # 复用的 keep-alive 连接可能已被服务端回收：重建后重试一次
                self._close_http()
                err = e
        raise E2EFailure(
            f"POST {path} 失败: {type(err).__name__}: {err}") from None

    def fetch_ws_ticket(self, timeout: float = 5) -> str:
        """`POST /api/ws-ticket` 换一次性 WS 票（Bearer 可空）。

        失败一律抛 E2EFailure（含状态码/响应体），绝不回退到 `?token=`。
        """
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        status, body = self._post("/api/ws-ticket", headers, timeout)
        if status != 200:
            raise E2EFailure(f"/api/ws-ticket 返回 {status}: {body[:200]}")
        try:
            data = json.loads(body)
        except ValueError:
            raise E2EFailure(
                f"/api/ws-ticket 非 JSON 响应: {body[:200]}") from None
        ticket = data.get("ticket")
        if not ticket:
            raise E2EFailure(f"/api/ws-ticket 未返回 ticket: {data}")
        return ticket

    @property
    def ws_url(self) -> str:
        """现行连法：每次都换一张新票（一次性、30s）再连 `?ticket=`。"""
        return f"ws://127.0.0.1:{self.port}/ws?ticket={self.fetch_ws_ticket()}"

    @property
    def ws_url_query_token(self) -> str:
        """legacy 连法：`?token=<长期 token>`（gateway 已封禁）。

        只给「故意验证会被拒（4401）」的场景用，业务场景请用 `ws_url`。
        """
        url = f"ws://127.0.0.1:{self.port}/ws"
        return f"{url}?token={self.token}" if self.token else url

    def _drain(self):
        for line in self.proc.stdout:
            self.log_lines.append(line)

    def _tail(self, n: int = 40) -> str:
        return "".join(self.log_lines[-n:])

    def __enter__(self) -> "Server":
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "gateway.bff", "serve",
             "--config", str(self.cfg_path), "--port", str(self.port)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True)
        threading.Thread(target=self._drain, daemon=True).start()
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise E2EFailure(
                    f"服务进程提前退出 rc={self.proc.returncode}:\n{self._tail()}")
            try:
                with urllib.request.urlopen(self.base_url + "/api/health",
                                            timeout=0.5) as r:
                    health = json.loads(r.read())
                if health.get("ok") and (health.get("asr") or {}).get("state") == "ready":
                    self.health = health
                    return self
            except Exception:
                pass
            time.sleep(0.2)
        self.__exit__()
        raise E2EFailure(f"服务 20s 内未就绪:\n{self._tail()}")

    def __exit__(self, *exc) -> bool:
        self._close_http()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        # 退出即清理临时工作目录；排查失败现场时设 E2E_KEEP_TMP=1 保留
        if self.workdir and not os.environ.get("E2E_KEEP_TMP"):
            shutil.rmtree(self.workdir, ignore_errors=True)
        return False


# ------------------------------------------------------------------ WS 客户端
class WsClient:
    """后台读协程：文本帧 → ("event", obj)；二进制帧 → ("audio", header, payload)。
    全量留痕 self.events（负断言用索引标记位切片）。"""

    def __init__(self, ws):
        self._ws = ws
        self.q: asyncio.Queue = asyncio.Queue()
        self.events: list[tuple] = []
        self._reader = asyncio.create_task(self._read_loop())

    @classmethod
    async def connect(cls, url: str) -> "WsClient":
        ws = await websockets.connect(url, max_size=8 * 1024 * 1024)
        return cls(ws)

    async def _read_loop(self):
        try:
            async for msg in self._ws:
                if isinstance(msg, bytes):
                    try:
                        (hlen,) = struct.unpack(">I", msg[:4])
                        header = json.loads(msg[4:4 + hlen].decode("utf-8"))
                        item = ("audio", header, msg[4 + hlen:])
                    except Exception:
                        item = ("raw", msg)
                else:
                    item = ("event", json.loads(msg))
                self.events.append(item)
                await self.q.put(item)
                # 模拟真实客户端：收到 done（音频已全部下发）即回报道具「播放排空」
                # ——服务端出声期靠 playback_done 收尾（v1.5 起）
                if item[0] == "event" and item[1].get("type") == "response.text.done":
                    gen = item[1].get("gen")
                    if isinstance(gen, int):
                        try:
                            await self._ws.send(json.dumps(
                                {"type": "output.playback_done", "gen": gen}))
                        except Exception:
                            pass
        except ConnectionClosed:
            pass
        finally:
            await self.q.put(("closed", self._ws.close_code))

    # ---------------- 发送
    async def hello(self, timeout: float = 5) -> dict:
        await self._ws.send(json.dumps(
            {"type": "session.hello", "client": "web", "protocol": 1,
             "accept_audio": ["mp3"]}))
        return await self.wait_event("session.ready", timeout)

    async def send_ctl(self, obj: dict):
        await self._ws.send(json.dumps(obj, ensure_ascii=False))

    async def send_pcm(self, data: bytes, chunk: int = FRAME_BYTES * 25):
        for i in range(0, len(data), chunk):
            await self._ws.send(data[i:i + chunk])

    # ---------------- 接收
    def mark(self) -> int:
        """事件留痕标记位（之后用 self.events[mark:] 做负断言切片）。"""
        return len(self.events)

    async def wait(self, pred, timeout: float, desc: str = ""):
        async def _loop():
            while True:
                item = await self.q.get()
                if item[0] == "closed":
                    raise E2EFailure(f"WS 提前关闭 code={item[1]}（等 {desc}）")
                if pred(item):
                    return item
        try:
            return await asyncio.wait_for(_loop(), timeout)
        except asyncio.TimeoutError:
            raise E2EFailure(f"等待超时({timeout}s): {desc}") from None

    async def wait_event(self, type_: str, timeout: float = 10) -> dict:
        item = await self.wait(
            lambda it: it[0] == "event" and it[1].get("type") == type_,
            timeout, f"event {type_}")
        return item[1]

    async def wait_state(self, v: str, timeout: float = 10) -> dict:
        item = await self.wait(
            lambda it: it[0] == "event" and it[1].get("type") == "session.state"
            and it[1].get("v") == v, timeout, f"state {v}")
        return item[1]

    async def wait_audio(self, timeout: float = 10) -> tuple[dict, bytes]:
        item = await self.wait(lambda it: it[0] == "audio", timeout, "audio 帧")
        return item[1], item[2]

    async def close(self):
        try:
            await self._ws.close()
        finally:
            self._reader.cancel()


# ------------------------------------------------------------------ 事件断言工具
def event_types(events: list[tuple], since: int = 0) -> list[str]:
    return [it[1]["type"] for it in events[since:]
            if it[0] == "event" and isinstance(it[1], dict)]


def first_index(events: list[tuple], type_: str, since: int = 0) -> int:
    for i, it in enumerate(events):
        if i < since:
            continue
        if it[0] == "event" and isinstance(it[1], dict) and it[1].get("type") == type_:
            return i
    return -1


def audio_frames(events: list[tuple], since: int = 0) -> list[tuple[dict, bytes]]:
    return [(it[1], it[2]) for it in events[since:] if it[0] == "audio"]
