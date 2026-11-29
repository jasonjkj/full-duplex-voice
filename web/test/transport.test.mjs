/**
 * 连接层单测（Node 原生 node:test）：换票分类、socket 归属、token 存取。
 * 这组测试钉的是「401 无限重连」「旧 socket 拆新连接」两起实测事故。
 * 运行：cd web && npm test
 */
import test from "node:test";
import assert from "node:assert/strict";

import { requestTicket, SocketOwner, TokenStore } from "../.test-build/transport.js";

function resp(status, body = {}, ok = status >= 200 && status < 300) {
  return { ok, status, json: async () => body };
}

test("P1-4 换票 401 → auth（确定性失败，调用方据此停重连）", async () => {
  const r = await requestTicket(async () => resp(401, { error: "unauthorized" }), "bad-token");
  assert.deepEqual(r, { ok: false, reason: "auth" });
});

test("P1-4 换票 403 也算 auth（服务端拒绝就是拒绝，退避没有意义）", async () => {
  const r = await requestTicket(async () => resp(403), "bad-token");
  assert.equal(r.reason, "auth");
});

test("P1-4 换票 500 → net（服务端抖动可退避）", async () => {
  const r = await requestTicket(async () => resp(500), "token");
  assert.equal(r.reason, "net");
  assert.match(r.detail, /500/);
});

test("P1-4 换票网络异常 → net（不当成鉴权失败停重连）", async () => {
  const r = await requestTicket(async () => {
    throw new Error("Failed to fetch");
  }, "token");
  assert.equal(r.reason, "net");
  assert.match(r.detail, /Failed to fetch/);
});

test("P1-4 换票 200 但坏 JSON / 缺 ticket → net", async () => {
  const badJson = { ...resp(200), json: async () => { throw new Error("bad json"); } };
  assert.equal((await requestTicket(async () => badJson, "token")).reason, "net");
  assert.equal((await requestTicket(async () => resp(200, {}), "token")).reason, "net");
});

test("P1-4 换票成功：Bearer 头带上 token，返回 ticket", async () => {
  let seen = null;
  const r = await requestTicket(async (url, init) => {
    seen = { url, init };
    return resp(200, { ticket: "t-1", expires_in: 30 });
  }, "tok");
  assert.equal(r.ok, true);
  assert.equal(r.ticket, "t-1");
  assert.equal(seen.url, "/api/ws-ticket");
  assert.equal(seen.init.headers.Authorization, "Bearer tok");
});

test("连接卫生：旧 socket 的 release 返回 false，不拆新连接", () => {
  const owner = new SocketOwner();
  const oldSock = { id: "old" };
  const newSock = { id: "new" };
  owner.adopt(oldSock);
  owner.adopt(newSock);
  assert.equal(owner.isCurrent(newSock), true);
  assert.equal(owner.isCurrent(oldSock), false);
  assert.equal(owner.release(oldSock), false);   // 旧连接迟到的 onclose：无视
  assert.equal(owner.release(newSock), true);    // 当前连接真的断了：认领 + teardown
  assert.equal(owner.value, null);
  assert.equal(owner.release(newSock), false);   // 同一次关闭不重复 teardown
});

test("token 存取：存储可注入，隐私模式抛错时静默降级", () => {
  const mem = new Map();
  const store = new TokenStore("k", {
    getItem: (k) => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => { mem.set(k, v); },
    removeItem: (k) => { mem.delete(k); },
  });
  store.save("tok-1");
  assert.equal(store.load(), "tok-1");
  store.save("");
  assert.equal(store.load(), "");

  const throwing = new TokenStore("k", {
    getItem() { throw new Error("SecurityError"); },
    setItem() { throw new Error("QuotaExceeded"); },
    removeItem() { throw new Error("SecurityError"); },
  });
  assert.equal(throwing.load(), "");   // 不抛，降级为空
  throwing.save("x");                  // 不抛，忽略
});

test("token 存取：没有存储（无 sessionStorage 环境）也能工作", () => {
  const store = new TokenStore("k", null);
  assert.equal(store.load(), "");
  store.save("x");
  assert.equal(store.load(), "");
});
