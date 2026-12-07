import base64
import json

import httpx
import pytest

from app.mcp_client import MCPClient, MCPError

MCP_URL = "http://mcp.test/mcp/magpie/image"

pytestmark = pytest.mark.asyncio


def _rpc_result(request_id, result):
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


class StubServer:
    """Minimal Streamable HTTP MCP endpoint used through httpx.MockTransport."""

    def __init__(self, tool_results, downloads=None, pending_result=None):
        self._tool_results = list(tool_results)
        self.downloads = dict(downloads or {})
        self.downloads_requested = []
        self._pending_result = pending_result or {
            "content": [{"type": "text", "text": "still working"}],
            "isError": False,
        }
        self.requests = []

    def __call__(self, request):
        if request.url.host == "example.test":
            self.downloads_requested.append(request.url.path)
            return httpx.Response(
                200,
                content=self.downloads[request.url.path],
                headers={"Content-Type": "image/png"},
            )

        payload = json.loads(request.content)
        self.requests.append((request, payload))
        method = payload["method"]

        if method == "initialize":
            return httpx.Response(
                200,
                json=_rpc_result(
                    payload["id"],
                    {
                        "protocolVersion": "2025-06-18",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "stub", "version": "0"},
                    },
                ),
                headers={"Mcp-Session-Id": "session-1"},
            )
        if method == "notifications/initialized":
            return httpx.Response(202)
        if method == "tools/call":
            result = self._tool_results.pop(0) if self._tool_results else self._pending_result
            return httpx.Response(200, json=_rpc_result(payload["id"], result))
        raise AssertionError(f"unexpected method {method}")


def _client(server):
    return MCPClient(MCP_URL, transport=httpx.MockTransport(server))


def _image_result(data: bytes):
    return {
        "content": [
            {
                "type": "image",
                "data": base64.b64encode(data).decode("ascii"),
                "mimeType": "image/png",
            }
        ],
        "isError": False,
    }


async def test_initialize_then_parse_image_content(sample_png_bytes):
    server = StubServer([_image_result(sample_png_bytes)])
    client = _client(server)

    images = await client.generate_image(
        "a cat",
        model="workbuddy-ai/hy-image-3.5",
        size="1024x1024",
        resolution="1K",
        quality="high",
        n=2,
    )

    assert images == [sample_png_bytes]
    methods = [payload["method"] for _, payload in server.requests]
    assert methods[0] == "initialize"
    assert methods[1] == "notifications/initialized"
    assert methods[2] == "tools/call"

    init_request = server.requests[0][0]
    assert init_request.headers["accept"] == "application/json, text/event-stream"

    tool_request, tool_payload = server.requests[2]
    assert tool_request.headers["mcp-session-id"] == "session-1"
    assert tool_payload["params"]["name"] == "generate_image"
    assert tool_payload["params"]["arguments"] == {
        "prompt": "a cat",
        "model": "workbuddy-ai/hy-image-3.5",
        "size": "1024x1024",
        "resolution": "1K",
        "quality": "high",
        "n": 2,
    }
    await client.aclose()


async def test_parse_text_url_downloads_image(sample_png_bytes):
    server = StubServer(
        [{"content": [{"type": "text", "text": "image: https://example.test/a.png"}], "isError": False}],
        downloads={"/a.png": sample_png_bytes},
    )
    client = _client(server)

    reference_images = ["data:image/png;base64,AAAA"]
    images = await client.generate_image("a dog", reference_images=reference_images)

    assert images == [sample_png_bytes]
    assert server.requests[2][1]["params"]["arguments"] == {
        "prompt": "a dog",
        "reference_images": reference_images,
    }
    await client.aclose()


async def test_parse_sse_response(sample_png_bytes):
    server = StubServer([_image_result(sample_png_bytes)])
    real_handler = server.__call__

    def sse_handler(request):
        response = real_handler(request)
        payload = json.loads(request.content)
        if payload["method"] != "tools/call":
            return response
        body = "event: message\ndata: " + response.text + "\n\n"
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, content=body)

    client = MCPClient(MCP_URL, transport=httpx.MockTransport(sse_handler))

    images = await client.generate_image("a bird")

    assert images == [sample_png_bytes]
    await client.aclose()


async def test_polls_generation_result_when_id_returned(monkeypatch, sample_png_bytes):
    monkeypatch.setattr("app.mcp_client.POLL_INTERVAL", 0)
    server = StubServer(
        [
            {
                "content": [{"type": "text", "text": 'generation_result with id "job-1"'}],
                "isError": False,
            },
            _image_result(sample_png_bytes),
        ]
    )
    client = _client(server)

    images = await client.generate_image("a fox", n=1)

    assert images == [sample_png_bytes]
    tool_calls = [payload for _, payload in server.requests if payload["method"] == "tools/call"]
    assert [call["params"]["name"] for call in tool_calls] == [
        "generate_image",
        "generation_result",
    ]
    assert tool_calls[1]["params"]["arguments"] == {"id": "job-1"}
    await client.aclose()


async def test_is_error_raises():
    server = StubServer(
        [
            {
                "content": [{"type": "text", "text": "content rejected"}],
                "isError": True,
            }
        ]
    )
    client = _client(server)

    with pytest.raises(MCPError, match="content rejected"):
        await client.generate_image("a cat")
    await client.aclose()


async def test_http_error_raises():
    server = StubServer([])
    real_handler = server.__call__

    def failing_handler(request):
        payload = json.loads(request.content)
        if payload["method"] == "tools/call":
            return httpx.Response(500, text="boom")
        return real_handler(request)

    client = MCPClient(MCP_URL, transport=httpx.MockTransport(failing_handler))

    with pytest.raises(MCPError, match="500"):
        await client.generate_image("a cat")
    await client.aclose()


async def test_pending_text_url_does_not_beat_job_id(monkeypatch, sample_png_bytes):
    monkeypatch.setattr("app.mcp_client.POLL_INTERVAL", 0)
    server = StubServer(
        [
            {
                "content": [
                    {
                        "type": "text",
                        "text": 'status https://example.test/status generation_result with id "job-9"',
                    }
                ],
                "isError": False,
            },
            _image_result(sample_png_bytes),
        ],
        downloads={"/status": b"<html>pending</html>"},
    )
    client = _client(server)

    images = await client.generate_image("a wolf")

    assert images == [sample_png_bytes]
    assert server.downloads_requested == []
    tool_calls = [payload for _, payload in server.requests if payload["method"] == "tools/call"]
    assert [call["params"]["name"] for call in tool_calls] == [
        "generate_image",
        "generation_result",
    ]
    assert tool_calls[1]["params"]["arguments"] == {"id": "job-9"}
    await client.aclose()


async def test_generic_id_without_pending_is_not_a_job(
    monkeypatch, sample_png_bytes
):
    monkeypatch.setattr("app.mcp_client.POLL_INTERVAL", 0)
    result = _image_result(sample_png_bytes)
    result["content"].insert(0, {"type": "text", "text": 'request id "abc-123" done'})
    server = StubServer([result])
    client = _client(server)

    images = await client.generate_image("a frog")

    assert images == [sample_png_bytes]
    tool_calls = [payload for _, payload in server.requests if payload["method"] == "tools/call"]
    assert [call["params"]["name"] for call in tool_calls] == ["generate_image"]
    await client.aclose()


async def test_generic_id_with_pending_is_polled(monkeypatch, sample_png_bytes):
    monkeypatch.setattr("app.mcp_client.POLL_INTERVAL", 0)
    server = StubServer(
        [
            {
                "content": [{"type": "text", "text": 'pending, id "job-5"'}],
                "isError": False,
            },
            _image_result(sample_png_bytes),
        ]
    )
    client = _client(server)

    images = await client.generate_image("a toad")

    assert images == [sample_png_bytes]
    tool_calls = [payload for _, payload in server.requests if payload["method"] == "tools/call"]
    assert tool_calls[1]["params"]["arguments"] == {"id": "job-5"}
    await client.aclose()


async def test_poll_timing_constants():
    import app.mcp_client as mcp_module

    assert mcp_module.POLL_INTERVAL == 3.0
    assert mcp_module.POLL_TIMEOUT == 300.0


async def test_poll_times_out_when_job_stays_pending(monkeypatch):
    monkeypatch.setattr("app.mcp_client.POLL_INTERVAL", 0.001)
    monkeypatch.setattr("app.mcp_client.POLL_TIMEOUT", 0.05)
    server = StubServer(
        [
            {
                "content": [{"type": "text", "text": 'generation_result with id "job-2"'}],
                "isError": False,
            }
        ]
    )
    client = _client(server)

    with pytest.raises(MCPError, match="timed out"):
        await client.generate_image("a bear")
    await client.aclose()
