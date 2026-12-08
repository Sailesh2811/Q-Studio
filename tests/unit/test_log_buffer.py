"""The Output tab's Server channel: the server's own log lines, in memory, read after a sequence number."""

from __future__ import annotations

import logging

from fastapi.testclient import TestClient

from qstudio_api.log_buffer import LogBuffer, install


def test_keeps_studio_info_and_others_warnings_in_order() -> None:
    buf = LogBuffer(maxlen=3)
    log = logging.getLogger("qstudio.test.buffer")
    other = logging.getLogger("somelib")
    for lg in (log, other):
        lg.addHandler(buf)
        lg.setLevel(logging.DEBUG)
        lg.propagate = False
    try:
        log.debug("not kept")
        log.info("run %s started", "r1")
        other.info("library chatter")  # below WARNING from outside qstudio: not kept
        other.warning("library warning")
        log.error("boom")
        log.info("fourth")  # maxlen 3: the oldest goes
        got = buf.since(0)
        assert [x["text"] for x in got["lines"]] == ["library warning", "boom", "fourth"]
        assert [x["level"] for x in got["lines"]] == ["warn", "error", "info"]
        assert buf.since(got["lines"][1]["seq"])["lines"][0]["text"] == "fourth"
    finally:
        for lg in (log, other):
            lg.removeHandler(buf)
            lg.propagate = True


def test_redacts_tokens_and_serves_the_lines() -> None:
    from qstudio_api.main import app

    assert install() is install()  # one handler per process
    logging.getLogger("qstudio.test.api").info("GET /runs/x/log?token=secret-value-123 101")
    body = TestClient(app).get("/v1/log", params={"after": 0}).json()
    texts = [x["text"] for x in body["lines"]]
    mine = [t for t in texts if "/runs/x/log" in t]
    assert mine and "secret-value-123" not in mine[-1]
    assert body["last"] >= len(body["lines"])
