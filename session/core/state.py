"""会话状态机（spec §5.4）。VAD 在所有状态常驻（全双工的本义）。"""

IDLE = "idle"
LISTENING = "listening"
TRANSCRIBING = "transcribing"
THINKING = "thinking"
SPEAKING = "speaking"

ALL = (IDLE, LISTENING, TRANSCRIBING, THINKING, SPEAKING)
