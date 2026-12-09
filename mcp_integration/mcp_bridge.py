import asyncio
import json
import sys
import threading

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import traceback

class MCPBridge:
    def __init__(self, script_path: str):
        self._params = StdioServerParameters(command=sys.executable, args=[script_path])
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._ready = threading.Event()
        self._stop = None
        self._session = None
        self._future = None
        self.tools = []
        self._errlog = open("mcp_server_stderr.log", "w")

    async def _main(self):
        self._stop = asyncio.Event()
        async with stdio_client(self._params, errlog=self._errlog) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                self._session = session
                self.tools = (await session.list_tools()).tools
                self._ready.set()

    def _flatten(exc):
        """Yield the leaf exceptions inside nested ExceptionGroups."""
        if hasattr(exc, "exceptions"):
            for sub in exc.exceptions:
                yield from MCPBridge._flatten(sub)
        else:
            yield exc

    def start(self, timeout: float = 30):
        self._thread.start()
        self._future = asyncio.run_coroutine_threadsafe(self._main(), self._loop)
        waited = 0.0
        while not self._ready.wait(0.25):
            waited += 0.25
            if self._future.done():
                exc = self._future.exception()
                if exc is None:
                    raise RuntimeError("MCP server exited before it was ready.")
                details = "\n".join(
                    "".join(traceback.format_exception(leaf)) for leaf in MCPBridge._flatten(exc)
                )
                raise RuntimeError(f"MCP server failed to start:\n{details}")
            if waited >= timeout:
                raise RuntimeError("MCP server failed to start: timed out")

    def close(self):
        if self._stop is not None:
            self._loop.call_soon_threadsafe(self._stop.set)

    def tool_schemas(self) -> list[dict]:
        #Convert MCP tool definitions to OpenAI-style function schemas.
        schemas = []
        for t in self.tools:
            # v1 uses inputSchema; v2 uses snake_case, so try both
            params = (getattr(t, "input_schema", None)
                      or getattr(t, "inputSchema", None)
                      or {"type": "object", "properties": {}})
            schemas.append({"type": "function", "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": params,
            }})
        return schemas

    def call_tool(self, name: str, arguments: dict, timeout: float = 30) -> dict:
        try:
            fut = asyncio.run_coroutine_threadsafe(
                self._session.call_tool(name, arguments), self._loop)
            result = fut.result(timeout)
        except Exception as e:  # timeouts, dead server, protocol errors
            return {"ok": False, "error": f"MCP tool '{name}' failed: {type(e).__name__}: {e}"}

        is_error = getattr(result, "is_error", getattr(result, "isError", False))
        payload = (getattr(result, "structured_content", None)
                   or getattr(result, "structuredContent", None))
        if not payload:
            text = "".join(getattr(c, "text", "") for c in result.content)
            try:
                payload = json.loads(text)
            except ValueError:
                payload = {"text": text}
        return {"ok": False, "error": payload} if is_error else payload