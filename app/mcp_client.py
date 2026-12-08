"""Minimal MCP Streamable HTTP JSON-RPC client for the Magpie image endpoint."""

import asyncio
import base64
import json
import re
import time

import httpx

POLL_INTERVAL = 3.0
POLL_TIMEOUT = 300.0

_URL_RE = re.compile(r'https?://[^\s"\'<>]+')
_JOB_ID_RE = re.compile(r'generation_result with id\s+"([^"]+)"')
_GENERIC_ID_RE = re.compile(r'\bid\s+"([^"]+)"')
_PENDING_RE = re.compile(r"\bpending\b", re.IGNORECASE)


class MCPError(Exception):
    """Raised when the MCP endpoint reports an error or an invalid response."""


class MCPClient:
    def __init__(self, url, timeout=600, transport=None):
        """Create a per-task client.

        ``transport`` is only for tests (``httpx.MockTransport``); production
        callers leave it as ``None``.
        """
        self.url = url
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(timeout),
            transport=transport,
            follow_redirects=True,
        )
        self._session_id = None
        self._request_id = 0
        self._connected = False

    async def aclose(self):
        await self._client.aclose()

    def _next_id(self):
        self._request_id += 1
        return self._request_id

    def _headers(self):
        headers = {"Accept": "application/json, text/event-stream"}
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    async def connect(self):
        """Perform the MCP initialize handshake once per client."""
        if self._connected:
            return
        await self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "laoyuan-image", "version": "0.1"},
                },
            }
        )
        await self._post(
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
        )
        self._connected = True

    async def _post(self, payload):
        response = await self._client.post(self.url, json=payload, headers=self._headers())
        session_id = response.headers.get("Mcp-Session-Id")
        if session_id:
            self._session_id = session_id
        if not 200 <= response.status_code < 300:
            raise MCPError(
                f"MCP endpoint returned HTTP {response.status_code}: {response.text[:200]}"
            )
        if not response.content:
            return None

        content_type = response.headers.get("Content-Type", "")
        try:
            if "text/event-stream" in content_type:
                body = self._parse_sse(response.text)
            else:
                body = response.json()
        except ValueError as exc:
            raise MCPError(f"invalid JSON-RPC response: {exc}") from exc

        if isinstance(body, dict) and body.get("error"):
            error = body["error"]
            raise MCPError(f"MCP error {error.get('code')}: {error.get('message')}")
        return body

    @staticmethod
    def _parse_sse(text):
        data_lines = [
            line[5:].strip() for line in text.splitlines() if line.startswith("data:")
        ]
        if not data_lines:
            raise MCPError("empty SSE response")
        try:
            return json.loads(data_lines[-1])
        except ValueError as exc:
            raise MCPError(f"invalid SSE JSON payload: {exc}") from exc

    async def list_tools(self):
        """Return the ``tools/list`` catalog from the MCP endpoint."""
        await self.connect()
        body = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/list",
                "params": {},
            }
        )
        result = body.get("result") if isinstance(body, dict) else None
        tools = result.get("tools") if isinstance(result, dict) else None
        if not isinstance(tools, list):
            raise MCPError("invalid tools/list response")
        return tools

    async def call_tool(self, name, arguments):
        """Call a tool and return the raw MCP ``result`` object."""
        await self.connect()
        body = await self._post(
            {
                "jsonrpc": "2.0",
                "id": self._next_id(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        result = body.get("result") if isinstance(body, dict) else None
        if not isinstance(result, dict):
            raise MCPError(f"invalid tools/call response for {name}")
        if result.get("isError"):
            message = self._join_text(result.get("content", [])) or f"{name} failed"
            raise MCPError(message)
        return result

    @staticmethod
    def _join_text(content):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text" and item.get("text"):
                parts.append(item["text"])
        return "\n".join(parts)

    async def generate_image(
        self,
        prompt,
        model=None,
        size=None,
        resolution=None,
        quality=None,
        n=None,
        reference_images=None,
    ):
        """Run ``generate_image`` and return decoded image bytes."""
        arguments = {"prompt": prompt}
        for key, value in (
            ("model", model),
            ("size", size),
            ("resolution", resolution),
            ("quality", quality),
            ("n", n),
            ("reference_images", reference_images),
        ):
            if value is not None:
                arguments[key] = value

        result = await self.call_tool("generate_image", arguments)
        # An explicit job id outranks URLs in pending/status text: a status or
        # help-page URL must not be mistaken for a finished image.
        images = self._collect_inline_images(result)
        if images:
            return images

        job_id = self._find_job_id(result)
        if job_id:
            return await self._poll_result(job_id)

        images = await self._collect_text_images(result)
        if images:
            return images

        raise MCPError("MCP generate_image returned no images")

    def _collect_inline_images(self, result):
        images = []
        for item in result.get("content", []):
            if (
                isinstance(item, dict)
                and item.get("type") == "image"
                and item.get("data")
            ):
                images.append(self._decode_image(item["data"]))
        return images

    async def _collect_text_images(self, result):
        images = []
        for item in result.get("content", []):
            if not isinstance(item, dict) or item.get("type") != "text":
                continue
            for url in self._extract_urls(item.get("text") or ""):
                data = await self._download(url)
                if data is not None:
                    images.append(data)
        return images

    @staticmethod
    def _decode_image(data):
        if data.startswith("data:") and "," in data:
            data = data.split(",", 1)[1]
        try:
            return base64.b64decode(data)
        except ValueError as exc:
            raise MCPError(f"invalid base64 image content: {exc}") from exc

    @staticmethod
    def _extract_urls(text):
        return [match.rstrip(".,;:!?") for match in _URL_RE.findall(text)]

    @staticmethod
    def _find_job_id(result):
        for item in result.get("content", []):
            if not isinstance(item, dict) or item.get("type") != "text":
                continue
            text = item.get("text") or ""
            match = _JOB_ID_RE.search(text)
            if not match and _PENDING_RE.search(text):
                # Generic ``id "..."`` only when the text explicitly says the
                # job is still pending; otherwise arbitrary ids from payloads
                # would be mistaken for job ids.
                match = _GENERIC_ID_RE.search(text)
            if match:
                return match.group(1)
        return None

    async def _download(self, url):
        response = await self._client.get(url)
        if not 200 <= response.status_code < 300:
            raise MCPError(f"failed to download image {url}: HTTP {response.status_code}")
        content_type = response.headers.get("Content-Type", "")
        if not content_type.lower().startswith("image/"):
            return None
        return response.content

    async def _poll_result(self, job_id):
        deadline = time.monotonic() + POLL_TIMEOUT
        while True:
            if time.monotonic() >= deadline:
                raise MCPError(f"timed out waiting for generation_result {job_id}")
            await asyncio.sleep(POLL_INTERVAL)
            result = await self.call_tool("generation_result", {"id": job_id})
            images = self._collect_inline_images(result)
            if images:
                return images

            next_job_id = self._find_job_id(result)
            if next_job_id:
                job_id = next_job_id
                continue

            images = await self._collect_text_images(result)
            if images:
                return images
