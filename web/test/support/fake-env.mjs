/**
 * 测试基建：Node 环境下的假浏览器。
 *
 * 覆盖范围只到 voice.ts 模块加载期与音频 IO 需要的部分：
 *   document / 元素、localStorage / sessionStorage、requestAnimationFrame、
 *   navigator.mediaDevices、AudioContext、AudioWorkletNode、Blob URL、WebSocket 常量。
 *
 * 刻意不做成通用 DOM 实现：voice.ts 只用到了下列最小面。若源码新用了一个
 * 这里没有的 API，测试会直接抛错（而不是静默返回 undefined），便于发现。
 */

class FakeClassList {
  constructor() { this.set = new Set(); }
  add(c) { this.set.add(c); }
  remove(c) { this.set.delete(c); }
  contains(c) { return this.set.has(c); }
  toggle(c, force) {
    const on = force === undefined ? !this.set.has(c) : !!force;
    if (on) this.set.add(c); else this.set.delete(c);
    return on;
  }
}

export class FakeEl {
  constructor(id) {
    this.id = id;
    this.children = [];
    this.classList = new FakeClassList();
    this.className = "";
    this.style = {};
    this.dataset = {};
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
    this.onclick = null;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
  }
  appendChild(child) { this.children.push(child); return child; }
  replaceChildren(...nodes) { this.children = nodes; }
  addEventListener() {}
  removeEventListener() {}
  setAttribute(k, v) { this[k] = v; }
  getAttribute(k) { return this[k]; }
  getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0, bottom: 0, right: 0 }; }
  get firstChild() { return this.children[0] ?? null; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  closest() { return null; }
  focus() {}
  click() {}
}

/** 播放侧 AudioContext：记录所有被创建/被调度的节点，供断言读取 */
export class FakeAudioContext {
  constructor() {
    this.currentTime = 0;
    this.state = "running";
    this.sampleRate = 16000;
    this.destination = { kind: "destination" };
    this.closed = false;
    this.resumeCalls = 0;
    this.sources = [];
    this.oscillators = [];
    this.gains = [];
    this.buffers = [];
    this.mediaStreamSources = [];
    this.workletModules = [];
  }
  createBufferSource() {
    const src = {
      buffer: null,
      onended: null,
      started: false,
      startAt: null,
      stopCalls: 0,
      connect: (n) => n,
      start(at) { this.started = true; this.startAt = at; },
      stop() { this.stopCalls += 1; },
    };
    this.sources.push(src);
    return src;
  }
  createOscillator() {
    const osc = {
      type: "",
      frequency: { value: 0 },
      started: false,
      startAt: null,
      stopAt: null,
      connect: (n) => n,
      start(at) { this.started = true; this.startAt = at; },
      stop(at) { this.stopAt = at; },
    };
    this.oscillators.push(osc);
    return osc;
  }
  createGain() {
    const gain = {
      ramps: [],
      gain: {
        setValueAtTime: (v, t) => gain.ramps.push(["set", v, t]),
        linearRampToValueAtTime: (v, t) => gain.ramps.push(["linear", v, t]),
        exponentialRampToValueAtTime: (v, t) => gain.ramps.push(["exp", v, t]),
      },
      connect: (n) => n,
    };
    this.gains.push(gain);
    return gain;
  }
  createBuffer(channels, frames, rate) {
    const data = Array.from({ length: channels }, () => new Float32Array(frames));
    const buf = {
      numberOfChannels: channels,
      length: frames,
      sampleRate: rate,
      duration: frames / rate,
      getChannelData: (c) => data[c],
    };
    this.buffers.push(buf);
    return buf;
  }
  createMediaStreamSource(stream) {
    const node = {
      stream,
      connectedTo: null,
      connect(n) { this.connectedTo = n; return n; },
      disconnect() { this.disconnected = true; },
    };
    this.mediaStreamSources.push(node);
    return node;
  }
  get audioWorklet() {
    const self = this;
    return {
      addModule: async (url) => {
        if (self.failWorklet || globalThis.__fakeFailWorklet) throw new Error("worklet 加载失败");
        self.workletModules.push(url);
      },
    };
  }
  close() { this.closed = true; return Promise.resolve(); }
  // 真实浏览器里 resume() 是异步的，状态在 Promise 落定前不会变 —— 这里不模拟状态跃迁，
  // 否则 voice.ts 里 “suspended 就静默跳过” 的分支会被假实现带偏。
  resume() { this.resumeCalls += 1; return Promise.resolve(); }
  decodeAudioData() { return Promise.resolve(this.nextDecodedBuffer); }
}

export class FakeAudioWorkletNode {
  constructor(ctx, name, opts) {
    this.ctx = ctx;
    this.name = name;
    this.opts = opts;
    this.port = { onmessage: null, postMessage() {} };
    this.connectedTo = null;
    this.disconnected = false;
    (globalThis.__fakeWorkletNodes ||= []).push(this);
  }
  connect(n) { this.connectedTo = n; return n; }
  disconnect() { this.disconnected = true; }
}

const ELEMENT_IDS = [
  "chat", "banner", "meta", "stateText", "stateDot", "tokenInput",
  "btnConnect", "btnReconnect", "btnBarge", "btnReset", "btnMic", "btnHangup",
];

/**
 * 安装假浏览器环境。
 * @param {{audioCtorThrows?: boolean, getMediaError?: Error|null, secure?: boolean}} opts
 */
export function installFakeEnv(opts = {}) {
  const control = {
    elements: new Map(),
    contexts: [],
    workletNodes: [],
    intervals: [],
    timeouts: null,
    getUserMediaCalls: 0,
    tracks: [],
    warnings: [],
    audioCtorThrows: !!opts.audioCtorThrows,
  };

  for (const id of ELEMENT_IDS) control.elements.set(id, new FakeEl(id));

  const document = {
    getElementById: (id) => control.elements.get(id) ?? null,
    createElement: (tag) => new FakeEl(tag),
    createTextNode: (t) => ({ nodeType: 3, data: t, textContent: t, appendData(s) { this.data += s; } }),
    createRange: () => ({
      startContainer: null, startOffset: 0, endContainer: null, endOffset: 0,
      setStart(node, offset) { this.startContainer = node; this.startOffset = offset; },
      setEnd(node, offset) { this.endContainer = node; this.endOffset = offset; },
    }),
    body: new FakeEl("body"),
    documentElement: new FakeEl("html"),
    addEventListener() {},
    removeEventListener() {},
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };

  const store = () => {
    const m = new Map();
    return {
      getItem: (k) => (m.has(k) ? m.get(k) : null),
      setItem: (k, v) => { m.set(k, String(v)); },
      removeItem: (k) => { m.delete(k); },
      clear: () => m.clear(),
    };
  };

  const contextCtor = function AudioContextStub() {
    if (control.audioCtorThrows) throw new Error("AudioContext 构造被策略拦截");
    const ctx = new FakeAudioContext();
    control.contexts.push(ctx);
    return ctx;
  };

  class FakeWebSocket {
    static OPEN = 1;
    static CLOSED = 3;
    static CONNECTING = 0;
    constructor(url) {
      this.url = url;
      this.readyState = 0;
      this.sent = [];
      control.lastSocket = this;
    }
    send(data) { this.sent.push(data); }
    close(code) { this.readyState = 3; this.closeCode = code; }
    addEventListener(type, fn) { (this.handlers ||= {})[type] = fn; }
  }

  const mediaStream = {
    getTracks: () => control.tracks,
    getAudioTracks: () => control.tracks,
  };

  const def = (name, value) => {
    Object.defineProperty(globalThis, name, { value, writable: true, configurable: true });
  };

  def("window", globalThis);
  def("document", document);
  def("localStorage", store());
  def("sessionStorage", store());
  def("isSecureContext", opts.secure !== false);
  def("AudioContext", contextCtor);
  def("webkitAudioContext", contextCtor);
  def("AudioWorkletNode", FakeAudioWorkletNode);
  def("WebSocket", FakeWebSocket);
  def("requestAnimationFrame", () => 1);
  def("cancelAnimationFrame", () => {});
  def("fetch", async () => { throw new Error("测试不应发起真实网络请求"); });
  // CSS Custom Highlight API（逐句字幕）：只登记，供断言读取区间
  control.highlights = new Map();
  def("CSS", { highlights: control.highlights });
  def("Highlight", class { constructor(...ranges) { this.ranges = ranges; } });

  Object.defineProperty(globalThis, "navigator", {
    configurable: true,
    writable: true,
    value: {
      userAgent: "node-test",
      mediaDevices: {
        getUserMedia: async (constraints) => {
          control.getUserMediaCalls += 1;
          control.lastConstraints = constraints;
          if (control.getMediaError) throw control.getMediaError;
          return mediaStream;
        },
      },
    },
  });

  if (!globalThis.URL.createObjectURL) {
    globalThis.URL.createObjectURL = () => "blob:fake";
    globalThis.URL.revokeObjectURL = () => {};
  }

  // 定时器：setInterval 只登记不触发（避免思考滴答在测试里无限跑）；
  // setTimeout 保持真实，播放排空回报靠它。
  const realSetInterval = globalThis.setInterval;
  def("setInterval", (fn, ms) => {
    const id = { fn, ms, cleared: false };
    control.intervals.push(id);
    return id;
  });
  def("clearInterval", (id) => { if (id && typeof id === "object") id.cleared = true; });
  control.restoreTimers = () => { globalThis.setInterval = realSetInterval; };

  // 让 contextCtor 可被后续测试切换为“抛错”模式
  control.setAudioCtorThrows = (v) => { control.audioCtorThrows = v; };
  control.newAudioContext = () => {
    const ctx = new FakeAudioContext();
    control.contexts.push(ctx);
    return ctx;
  };

  for (const id of ELEMENT_IDS) {
    control.elements.get(id).classList = new FakeClassList();
  }
  control.el = (id) => control.elements.get(id);

  return control;
}
