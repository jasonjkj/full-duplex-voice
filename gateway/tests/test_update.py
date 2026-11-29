"""更新清单端点（2026-11-04 C 组）：

- dist 空时**不能**报 hasUpdate=false 冒充「已是最新」，必须 ok=false + error；
- 有包时按 versionCode 比对，清单带 sha256/size/apkUrl。
"""
import hashlib

import pytest
from aiohttp.test_utils import TestClient, TestServer

from gateway.core.app import create_app
from gateway.tests.test_gateway import TOKEN, make_cfg

AUTH = {"Authorization": f"Bearer {TOKEN}"}


def _cfg(apk_dir):
    cfg = make_cfg()
    cfg["gateway"]["apk_dir"] = str(apk_dir)
    return cfg


async def _client(cfg):
    client = TestClient(TestServer(create_app(cfg)))
    await client.start_server()
    return client


async def test_dist_empty_is_manifest_error_not_no_update(tmp_path):
    """回归防：dist 没有包 ≠ 客户端已是最新。"""
    client = await _client(_cfg(tmp_path))
    try:
        resp = await client.get("/api/update?versionCode=24", headers=AUTH)
        assert resp.status == 200
        body = await resp.json()
        assert body["ok"] is False
        assert body["hasUpdate"] is False
        assert body["error"]
    finally:
        await client.close()


async def test_latest_apk_manifest(tmp_path):
    apk = tmp_path / "voice-app-1.4.8-vc24.apk"
    payload = b"fake-apk-bytes"
    apk.write_bytes(payload)
    client = await _client(_cfg(tmp_path))
    try:
        resp = await client.get("/api/update?versionCode=23", headers=AUTH)
        assert resp.status == 200
        body = await resp.json()
        assert body["ok"] is True
        assert body["hasUpdate"] is True
        assert body["versionCode"] == 24
        assert body["size"] == len(payload)
        assert body["sha256"] == hashlib.sha256(payload).hexdigest()
        assert body["apkUrl"] == "/download/voice-app-1.4.8-vc24.apk"
    finally:
        await client.close()


async def test_same_version_is_no_update(tmp_path):
    apk = tmp_path / "voice-app-1.4.8-vc24.apk"
    apk.write_bytes(b"x")
    client = await _client(_cfg(tmp_path))
    try:
        resp = await client.get("/api/update?versionCode=24", headers=AUTH)
        body = await resp.json()
        assert body["ok"] is True
        assert body["hasUpdate"] is False
    finally:
        await client.close()


async def test_release_preferred_when_versioncode_ties(tmp_path):
    """debug 与 release 同 versionCode（build.sh 默认不涨版本）时，清单必须发 release 包。

    发错成 debug 包 = 已装 release 的设备下载后装不上（证书不同，
    INSTALL_FAILED_UPDATE_INCOMPATIBLE）。
    """
    (tmp_path / "voice-app-1.4.8-vc24.apk").write_bytes(b"debug")
    (tmp_path / "voice-app-1.4.8-release-vc24.apk").write_bytes(b"release")
    client = await _client(_cfg(tmp_path))
    try:
        resp = await client.get("/api/update?versionCode=23", headers=AUTH)
        body = await resp.json()
        assert body["ok"] is True
        assert body["versionCode"] == 24
        assert body["apkUrl"] == "/download/voice-app-1.4.8-release-vc24.apk"
        assert body["size"] == len(b"release")
    finally:
        await client.close()
