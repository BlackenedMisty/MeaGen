"""Image Studio APIs: generators/settings, preflight, batch queue, ComfyUI control."""

from __future__ import annotations

from typing import Any

import httpx
from fastapi import APIRouter, Header

from app.core.auth import authorize
from app.core.config import settings
from app.core.errors import APIError
from app.services import comfy_control, job_queue, preflight

router = APIRouter(prefix="/api/image", tags=["image"])


def _key(k: str | None) -> None:
    authorize(k)


@router.get("/generators")
async def generators(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    cfg = preflight.image_config()
    return {"generators": cfg.get("generators", []), "settings": cfg.get("settings", {}),
            "settings_schema": cfg.get("settings_schema", []), "backend": cfg.get("backend", {})}


@router.put("/generators")
async def save_generators(body: dict[str, Any], x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    cfg = preflight.image_config()
    if "settings" in body:
        cfg["settings"] = dict(body["settings"])
    if "generators" in body:
        cfg["generators"] = list(body["generators"])
    settings.save("image_generators.json", cfg)
    return {"saved": "image_generators.json"}


@router.get("/preflight")
async def preflight_check(generator: str = "z-image", x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    return await preflight.check(generator)


@router.post("/batch")
async def batch(body: dict[str, Any], x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise APIError(422, "prompt is required")
    try:
        count = int(body.get("count") or 1)
    except (TypeError, ValueError):
        raise APIError(422, "count must be a number")
    models = [str(m) for m in (body.get("models") or ["z-image"])]
    ids = job_queue.queue_batch(prompt, count, models, body.get("input"), body.get("output"))
    job_queue.start_runner()
    return {"ids": ids, "count": len(ids)}


@router.post("/describe")
async def describe_image(body: dict[str, Any], x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Describe an image with a vision model on a chosen Ollama runtime."""
    _key(x_api_key)
    import base64

    from app.api.gallery import _resolve

    raw = str(body.get("path") or "")
    if not raw:
        raise APIError(422, "image path is required")
    try:
        path = _resolve(raw)
    except ValueError:
        raise APIError(422, "invalid image path")
    if not path.is_file():
        raise APIError(404, "image not found")
    server = str(body.get("server") or "nas-ollama")
    ep = settings.endpoints.get("endpoints", {}).get(server)
    if not ep or ep.get("kind") != "ollama":
        raise APIError(404, f"ollama server {server!r} not configured")
    model = str(body.get("model") or "nas:5001/models/gemma4:e4b-it-q4_K_M")
    prompt = str(body.get("prompt") or "Describe this image in detail. Include subject, setting, style, lighting and mood.")
    b64 = base64.b64encode(path.read_bytes()).decode("ascii")
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=8.0, read=120.0, write=30.0, pool=8.0)) as client:
            r = await client.post(
                f"{str(ep.get('url') or '').rstrip('/')}/api/chat",
                json={
                    "model": model, "stream": False,
                    "messages": [{"role": "user", "content": prompt, "images": [b64]}],
                    "options": {"num_ctx": 32768, "num_predict": 512},
                },
            )
            if r.status_code >= 400:
                raise RuntimeError(f"vision model HTTP {r.status_code}: {r.text[:200]}")
            text = (r.json().get("message") or {}).get("content") or ""
    except Exception as exc:  # noqa: BLE001
        raise APIError(502, f"image description failed: {exc}")
    return {"description": text, "model": model, "server": server, "path": str(path)}


@router.post("/prompts")
async def queue_prompts(body: dict[str, Any], x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Queue a list of prompts (typed lines or a JSON list from the resident)."""
    _key(x_api_key)
    raw = body.get("prompts") or []
    if isinstance(raw, str):
        raw = [line.strip() for line in raw.splitlines()]
    prompts = [str(p).strip() for p in raw if str(p).strip()]
    if not prompts:
        raise APIError(422, "at least one prompt is required")
    models = [str(m) for m in (body.get("models") or ["z-image"])]
    ids: list[int] = []
    for prompt in prompts:
        ids.extend(job_queue.queue_batch(
            prompt, 1, models, body.get("input"), body.get("output"),
            flow=str(body.get("flow") or "Image_nsfw_flow"),
            source=str(body.get("source") or "prompt-queue"),
            metadata={"input_mode": body.get("input_mode") or "text"},
        ))
    job_queue.start_runner()
    return {"ids": ids, "count": len(ids)}


@router.post("/jobs/{job_id}/retry")
async def retry_job(job_id: int, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    """Re-queue a failed/blocked prompt with its original targets."""
    _key(x_api_key)
    try:
        new_ids = job_queue.retry_job(job_id)
    except KeyError:
        raise APIError(404, "job not found")
    except ValueError as exc:
        raise APIError(409, str(exc))
    job_queue.start_runner()
    return {"id": new_ids[0], "retried": job_id}


@router.get("/jobs")
async def jobs(limit: int = 100, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    rows = job_queue.list_jobs(limit)
    return {"jobs": rows, "running": next((j for j in rows if j["status"] == "running"), None)}


@router.post("/jobs/{job_id}/cancel")
async def cancel(job_id: int, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    return {"id": job_id, "cancelled": job_queue.cancel_job(job_id)}


@router.get("/comfy/status")
async def comfy_status(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    return await comfy_control.status()


@router.post("/comfy/{action}")
async def comfy_action(action: str, x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
    _key(x_api_key)
    if action == "free":
        return await comfy_control.free()
    if action == "start":
        return await comfy_control.start()
    if action == "stop":
        return await comfy_control.stop()
    raise APIError(404, f"unknown comfy action {action!r}")
