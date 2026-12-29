from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse

CORE_URL = os.environ.get("PIOS_CORE_URL", "http://127.0.0.1:8001").rstrip("/")
APP_VERSION = "0.2.0"
client: httpx.AsyncClient | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global client
    client = httpx.AsyncClient(timeout=600)
    try:
        yield
    finally:
        if client is not None:
            await client.aclose()
            client = None


app = FastAPI(title="PIOS Gateway", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=800)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:5174", "http://localhost:5174"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
    allow_headers=["Content-Type"],
)


def gateway_client() -> httpx.AsyncClient:
    if client is None:
        raise RuntimeError("Gateway client is not ready")
    return client


@app.get("/health")
async def health():
    try:
        response = await gateway_client().get(f"{CORE_URL}/health", timeout=3)
        response.raise_for_status()
        core = response.json()
    except Exception:
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "database": "unavailable",
                "runtime_root": "",
                "version": APP_VERSION,
                "gateway": "ok",
                "core": "unavailable",
            },
        )
    return {
        "status": core.get("status", "ok"),
        "database": core.get("database", "unknown"),
        "runtime_root": core.get("runtime_root", ""),
        "version": APP_VERSION,
        "gateway": "ok",
        "core": core.get("status", "ok"),
    }


@app.api_route("/{path:path}", methods=["GET", "POST", "PATCH", "PUT", "DELETE"])
async def proxy(path: str, request: Request):
    url = f"{CORE_URL}/{path}"
    if request.url.query:
        url = f"{url}?{request.url.query}"
    body = await request.body()
    headers = {"content-type": request.headers["content-type"]} if "content-type" in request.headers else {}
    try:
        upstream = await gateway_client().request(request.method, url, content=body, headers=headers)
    except httpx.HTTPError:
        return JSONResponse(status_code=503, content={"detail": "Core service unavailable"})
    excluded = {"content-encoding", "content-length", "transfer-encoding", "connection"}
    response_headers = {key: value for key, value in upstream.headers.items() if key.lower() not in excluded}
    return Response(content=upstream.content, status_code=upstream.status_code, headers=response_headers)
