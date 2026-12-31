"""The recording agent: an agent of FINOS Workspace that only records.

Every request it gets is written, scrubbed, to REC_OUT. A chat message starting with "!" makes it do
something that the recording needs:

    !job <name>   run the "calls" of REC_JOBS/<name>.json one after the other, each in its own
                  response, then stream the job's "after" events, if it has any
    !show <name>  stream the "events" of REC_JOBS/<name>.json; the event ["sleep", {"seconds": n}]
                  is not sent, it holds the stream open
    !slow <n>     stream one word a second for n seconds and record when the stream was cut
    !idle <n>     the same, but send nothing for n seconds (does it notice a cut without sending?)

Not part of the product. It was run as a container on the workspace's network.
"""
import asyncio
import base64
import itertools
import json
import os
import pathlib
import time

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import StreamingResponse

from scrub import scrub, scrub_text

OUT = pathlib.Path(os.environ.get("REC_OUT", "/seen"))
JOBS = pathlib.Path(os.environ.get("REC_JOBS", "/jobs"))
NAME = os.environ.get("REC_NAME", "zz-w1 recorder")

app = FastAPI()
# Recordings are numbered in order; a restart goes on after the highest number already there.
_numbers = itertools.count(1 + max((int(p.name[:4]) for p in OUT.glob("[0-9]*.json")), default=0))


def record(kind: str, value) -> int:
    number = next(_numbers)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{number:04d}-{kind}.json").write_text(json.dumps(scrub(value), indent=1, ensure_ascii=False) + "\n")
    return number


def identity_claims(token: str | None) -> dict:
    """What the identity token is made of, never what it says about the user."""
    if not token:
        return {"present": False}
    try:
        head, body = (json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))) for part in token.split(".")[:2])
    except (ValueError, TypeError):
        return {"present": True, "readable": False}
    return {
        "present": True, "alg": head.get("alg"), "has_kid": "kid" in head, "header_names": sorted(head),
        "claim_names": sorted(body), "aud": body.get("aud"), "iss": body.get("iss"),
        "lifetime_seconds": body["exp"] - body["iat"] if "exp" in body and "iat" in body else None,
    }


@app.get("/agents.json")
def agents(request: Request):
    record("agents-json", {"headers": dict(request.headers)})
    return {"zz_w1_recorder": {
        "name": NAME, "description": "Records the requests of FINOS Workspace. Test tool, no model.",
        "endpoints": {"query": "/v1/query", "upload_docs": "/v1/files"},
        "features": {
            "streaming": True, "widget-dashboard-select": True, "widget-dashboard-search": True,
            "widget-global-search": True, "mcp-tools": True, "file-upload": True,
            "lead-on-screen": {"label": "Lead me on screen", "type": "toggle", "default": True},
            "show-steps": {"label": "Show steps", "type": "toggle", "default": False},
        },
    }}


def sse(name: str, data) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def say(text: str) -> str:
    return sse("copilotMessageChunk", {"delta": text})


def load(name: str) -> dict:
    return json.loads((JOBS / f"{name}.json").read_text())


def call(job: str, index: int, spec: dict) -> str:
    return sse("copilotFunctionCall", {
        "function": spec["function"], "input_arguments": spec.get("input_arguments", {}),
        "extra_state": {"job": job, "i": index},
    })


async def slow(label: str, seconds: int, silent: bool):
    """Streams for `seconds` and records how, and when, the stream ended."""
    started, sent, how = time.time(), 0, "finished"
    try:
        if silent:
            await asyncio.sleep(seconds)
        else:
            for second in range(1, seconds + 1):
                yield say(f"word{second} ")
                sent = second
                await asyncio.sleep(1)
        yield say("end.")
    except asyncio.CancelledError:
        how = "cancelled"
        raise
    except GeneratorExit:
        how = "closed"
        raise
    finally:
        record(label, {"started": started, "ended": time.time(), "how": how, "words_sent": sent, "silent": silent})


async def play(events: list):
    for name, data in events:
        if name == "sleep":
            await asyncio.sleep(data["seconds"])
        else:
            yield sse(name, data)


async def respond(body: dict):
    last = body["messages"][-1]
    if last.get("role") == "tool":
        state = last.get("extra_state") or {}
        job, index = state.get("job"), state.get("i", 0)
        record("result", last)
        if job:
            spec = load(job)
            if index + 1 < len(spec["calls"]):
                yield call(job, index + 1, spec["calls"][index + 1])
                return
            async for chunk in play(spec.get("after", [])):
                yield chunk
        yield say(f"done {job}")
        return

    words = str(last.get("content", "")).split()
    command, argument = (words + ["", ""])[:2]
    if command == "!job":
        yield call(argument, 0, load(argument)["calls"][0])
    elif command == "!show":
        async for chunk in play(load(argument)["events"]):
            yield chunk
    elif command in ("!slow", "!idle"):
        async for chunk in slow(command[1:], int(argument), silent=command == "!idle"):
            yield chunk
    else:
        yield say("recorded.")


@app.post("/v1/query")
async def query(request: Request):
    body = await request.json()
    headers = dict(request.headers)
    record("query", {
        "path": request.url.path, "asgi": request.scope.get("asgi"), "http_version": request.scope.get("http_version"),
        "received": time.time(), "headers": headers,
        "identity_token_shape": identity_claims(headers.get("x-workspace-identity")), "body": body,
    })
    return StreamingResponse(respond(body), media_type="text/event-stream")


@app.post("/v1/files")
async def files(request: Request, files: list[UploadFile] = File(...)):
    received = []
    for upload in files:
        content = await upload.read()
        received.append({
            "field": "files", "filename": upload.filename, "content_type": upload.content_type,
            "size": len(content), "first_bytes": scrub_text(content[:80].decode("utf-8", "replace")),
        })
    answer = [
        {"stored_file_uuid": f"0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1{index:02d}", "original_file_name": item["filename"],
         "extension": item["filename"].rsplit(".", 1)[-1].lower(), "url": f"/v1/files/{index}", "failed": False}
        for index, item in enumerate(received)
    ]
    record("upload", {"headers": dict(request.headers), "files": received, "answer": answer})
    return answer
