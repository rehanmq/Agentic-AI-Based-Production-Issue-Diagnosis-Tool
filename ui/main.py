import re
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from common.config import service_headers, settings

app = FastAPI(docs_url=None, redoc_url=None)
assets = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=assets), name="static")


@app.get("/healthz")
def health() -> dict:
    return {"ok": True}


@app.get("/")
def home() -> FileResponse:
    return FileResponse(assets / "index.html", headers={
        "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"})


@app.api_route("/api/{path:path}", methods=["GET","POST"])
async def proxy(path: str, request: Request) -> Response:
    if not re.fullmatch(r"incidents(?:/[a-f0-9-]{36}(?:/(?:start|resume|recover))?)?", path):
        raise HTTPException(404)
    if request.method == "POST" and request.headers.get("x-signalroom") != "1":
        raise HTTPException(403, "Missing dashboard header")
    data = await request.body()
    if len(data) > 4096:
        raise HTTPException(413)
    url = settings().agent_url
    headers = await run_in_threadpool(service_headers, url)
    headers["Content-Type"] = "application/json"
    async with httpx.AsyncClient(timeout=550) as client:
        result = await client.request(request.method, f"{url}/api/{path}", content=data, headers=headers)
    return Response(content=result.content, status_code=result.status_code, media_type="application/json",
                    headers={"Cache-Control": "no-store"})
