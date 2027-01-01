# -*- coding: utf-8 -*-
"""更新資訊:發版 commit 內文 → 全部上傳完 → POST /release/<target>/notes。

用真的 git repo(中文內文的編碼只有真 git 測得到)與整條 process();網路、VMProtect、
上傳都是替身。產品刻意不開 release.enabled。
"""

import os
import subprocess
import sys

import pytest

BUILD_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BUILD_DIR)

import Start  # noqa: E402
import release_flow  # noqa: E402
from test_notify import build_product, harness, run_one_pass  # noqa: E402,F401

REAL_SOURCE_COMMIT = release_flow.source_commit
REAL_RUN = subprocess.run

BLOCK = "release(apg5): 標題\n\n[更新資訊 12]\n- 修正壓槍\n- 新增「錄影」\n\nCo-Authored-By: x <x@x>\n"


@pytest.mark.parametrize(
    "message, expected",
    [
        (BLOCK, (12, ["修正壓槍", "新增「錄影」"])),
        ("[更新資訊 3]\r\n沒有減號\r\n- - 兩個減號", (3, ["沒有減號", "- 兩個減號"])),
        ("release(apg5): 標題\n\nCo-Authored-By: x", None),
        ("修正 [更新資訊 12] 的解析\n- x", None),
        ("[更新資訊 12]\n\n- 空行之後不算", None),
        ("", None),
    ],
)
def test_parse(message, expected):
    assert release_flow.parse_release_notes(message) == expected


@pytest.fixture
def product(tmp_path, harness, monkeypatch):  # noqa: F811
    """apg5 在真的 git repo 裡;harness 把 subprocess.run 換掉了,git 指令放行。"""
    def run(cmd, *args, **kwargs):
        if cmd[0] == "git":
            return REAL_RUN(cmd, *args, **kwargs)
        return type("Done", (), {"returncode": 0, "stdout": b"", "stderr": b""})()

    monkeypatch.setattr(Start.subprocess, "run", run)
    monkeypatch.setattr(release_flow, "source_commit", REAL_SOURCE_COMMIT)
    monkeypatch.setenv("AXG_RELEASE_TOKEN", "packer-token")
    monkeypatch.delenv("AXG_RELEASE_API_BASE_URL", raising=False)

    posts = harness["posts"] = []

    class Session:
        def post(self, url, json, headers, timeout):
            posts.append((url, json, headers, harness["sync_calls"]))
            status = harness.get("server_status", 200)
            return type("R", (), {"status_code": status, "json": lambda self: {}})()

    monkeypatch.setattr(Start.requests, "Session", Session)

    (tmp_path / "Setup").mkdir()
    info = build_product(tmp_path / "Setup", "apg5")

    def git(*args, **kwargs):
        REAL_RUN(["git", "-C", str(tmp_path), *args], check=True, capture_output=True, **kwargs)

    def commit(message, path="Setup/apg5/Src/AIAIM.exe"):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(os.urandom(8))
        git("add", path)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-F", "-",
            input=message.encode("utf-8"))

    git("init", "-q")
    harness["commit_to"] = commit
    harness["info"] = info
    return harness


def one_pass(state):
    Start.process_stop = False
    run_one_pass(state["info"])


def test_sent_once_after_everything_is_uploaded(product):
    product["commit_to"](BLOCK)
    product["commit_to"]("別的產品\n\n[更新資訊 99]\n- 不該送", "Setup/aig5/Src/a.exe")
    one_pass(product)
    one_pass(product)  # 重啟後同一個 commit 不重送

    assert product["posts"] == [(
        "https://server.axggame.com/release/apg5/notes",
        {"version": 12, "items": ["修正壓槍", "新增「錄影」"]},
        {"X-Release-Token": "packer-token"},
        2,  # FILE_AMOUNT 份都傳完才送
    )]

    product["commit_to"](BLOCK.replace("12", "13"))
    one_pass(product)
    assert [body["version"] for _, body, _, _ in product["posts"]] == [12, 13]


def test_commit_without_block_sends_nothing(product):
    product["commit_to"]("release(apg5): 標題\n\nCo-Authored-By: x <x@x>")
    one_pass(product)
    assert product["posts"] == []


def test_upload_failure_sends_nothing(product):
    product["commit_to"](BLOCK)
    product["sync_ok"] = False
    one_pass(product)
    assert product["posts"] == []


def test_server_failure_is_retried_next_pass_and_never_breaks_the_upload(product):
    product["commit_to"](BLOCK)
    product["server_status"] = 404
    one_pass(product)
    assert product["sync_calls"] == 2
    assert len(product["posts"]) == 1

    product["server_status"] = 200
    one_pass(product)
    one_pass(product)
    assert len(product["posts"]) == 2
