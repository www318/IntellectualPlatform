"""plugin_spec 帧协议（长度前缀 JSON）。"""
from __future__ import annotations

import asyncio

import pytest

from packages.plugin_spec import (
    MAX_FRAME_BYTES,
    RpcFrameError,
    decode_frame,
    encode_frame,
    error_response,
    read_frame,
    response,
    write_frame,
)


def _read(chunks: list[bytes]) -> dict:
    async def run() -> dict:
        reader = asyncio.StreamReader()
        for chunk in chunks:
            reader.feed_data(chunk)
        reader.feed_eof()
        return await read_frame(reader)

    return asyncio.run(run())


def test_encode_decode_roundtrip():
    payload = {"id": 1, "ok": True, "result": {"tools": ["a.b"]}}
    frame = encode_frame(payload)
    assert int.from_bytes(frame[:4], "big") == len(frame) - 4
    assert decode_frame(frame[4:]) == payload


def test_unicode_preserved():
    payload = {"id": "1", "ok": True, "result": {"message": "预算超限"}}
    assert decode_frame(encode_frame(payload)[4:]) == payload


def test_oversize_frame_rejected_before_allocation():
    with pytest.raises(RpcFrameError, match="exceeds"):
        encode_frame({"id": 1, "blob": "x" * MAX_FRAME_BYTES})


def test_header_claiming_oversize_length_rejected():
    header = (MAX_FRAME_BYTES + 1).to_bytes(4, "big")
    with pytest.raises(RpcFrameError, match="exceeds the"):
        _read([header])


def test_truncated_body_rejected():
    frame = encode_frame({"id": 1, "ok": True})
    with pytest.raises(RpcFrameError, match="mid-body"):
        _read([frame[: len(frame) - 3]])


def test_clean_eof_propagates_as_incomplete_read():
    with pytest.raises(asyncio.IncompleteReadError):
        _read([])


def test_non_object_frame_rejected():
    with pytest.raises(RpcFrameError, match="JSON object"):
        decode_frame(b"[1,2,3]")
    with pytest.raises(RpcFrameError, match="JSON object"):
        _read([b"\x00\x00\x00\x03[1]"])


def test_invalid_utf8_rejected():
    with pytest.raises(RpcFrameError, match="UTF-8"):
        decode_frame(b"\xff\xfe\x00")


def test_write_then_read_across_streams():
    async def roundtrip() -> dict:
        server = asyncio.StreamReader()
        # 写端与读端之间用一个简单的内存管道对接。
        class _Writer:
            def __init__(self) -> None:
                self.data = bytearray()

            def write(self, chunk: bytes) -> None:
                self.data.extend(chunk)

            async def drain(self) -> None:
                return None

        writer = _Writer()
        payload = {"id": "abc", "ok": True, "result": 42}
        await write_frame(writer, payload)  # type: ignore[arg-type]
        server.feed_data(bytes(writer.data))
        server.feed_eof()
        return await read_frame(server)

    assert asyncio.run(roundtrip()) == {"id": "abc", "ok": True, "result": 42}


def test_response_helpers():
    assert response("1", {"x": 1}) == {"id": "1", "ok": True, "result": {"x": 1}}
    assert error_response("2", "denied", "nope") == {
        "id": "2", "ok": False,
        "error": {"code": "denied", "message": "nope"},
    }
