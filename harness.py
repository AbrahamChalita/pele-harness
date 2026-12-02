from __future__ import annotations

import json
import os
import re
import shlex

import openai
import taskbridge
from dataclasses import replace

from domain import ToolCall, World
from gate import preflight
from loop import apply_tool, legal_tools, summary
from register import (
    declare_path,
    inventory_from_paths,
    note_present,
    record_compute,
    record_recompute,
    scripts_independent,
)

MODEL = os.environ.get("MODEL_NAME", "")
EFFORT = os.environ.get("REASONING_EFFORT") or "high"
MAX_STEPS = 8
MAX_OUTPUT_TOKENS = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
client = openai.AsyncOpenAI(max_retries=2, timeout=1800)

_PATH = re.compile(
    r"`([^`\n]+)`|(?<![\w])((?:/[\w.-]+)+(?:/[\w.-]+)*\.[A-Za-z0-9]{1,8})"
    r"|(?<![\w])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]{1,8})"
)

SYSTEM = """You are an engineer working in a Linux container with no network. The harness, not you, \
picks the phase. Use only the tools offered in this phase. Compute by running Python in the \
container. Put each deliverable at the path the instruction names. A superseded file stays on \
disk and is not a source. Call advance when the phase is done. Do not search the web."""

PHASE_TEXT = {
    "prune": (
        "Mark superseded revisions with mark_superseded. Do not delete files. "
        "Then call advance."
    ),
    "register": (
        "Read the active files. Call upsert_constraint once per limit with clause, "
        "value, source_path, and kind hard, soft, or objective. Then call advance."
    ),
    "compute": (
        "Write /tmp/pele/compute.py and run it. The script prints one JSON object "
        "whose keys are constraint ids and whose values are the computed strings. "
        "Then call advance."
    ),
    "recompute": (
        "Write a different script at /tmp/pele/recompute.py. Do not copy compute.py. "
        "It prints the same ids. Then call advance."
    ),
    "emit": (
        "Write each declared path with write_file. Numbers go in the file. Then call advance."
    ),
    "optimize": (
        "The hard checks passed. You may revise declared paths and scratch files "
        "under /tmp/pele/. Keep /tmp/pele/recompute.py able to reprint the same "
        "ids. Call advance only if that script still agrees."
    ),
    "finish": "Reply with a short summary of each deliverable and the decisions.",
}


def declared_from_instruction(text: str) -> tuple[str, ...]:
    found = []
    for match in _PATH.finditer(text):
        raw = next(group for group in match.groups() if group)
        path = raw.strip()
        if "/" not in path or "." not in path.split("/")[-1]:
            continue
        if path not in found:
            found.append(path)
    return tuple(found)


def _tool(name, description, **params):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": {key: {"type": "string"} for key in params},
                "required": list(params),
            },
        },
    }


_SPECS = {
    "exec": _tool("exec", "Run bash in the task container.", command="string"),
    "read_file": _tool("read_file", "Read a file in the task container.", path="string"),
    "write_file": _tool(
        "write_file",
        "Write a file in the task container.",
        path="string",
        content="string",
    ),
    "http": _tool(
        "http",
        "Call a task MCP tool. arguments is a JSON object.",
        server="string",
        tool="string",
        arguments="string",
    ),
    "upsert_constraint": _tool(
        "upsert_constraint",
        "Record one limit from an active file.",
        id="string",
        clause="string",
        value="string",
        source_path="string",
        kind="string",
    ),
    "mark_superseded": _tool(
        "mark_superseded",
        "Drop a file from the working set. The file stays on disk.",
        path="string",
    ),
    "declare_path": _tool(
        "declare_path",
        "Name a deliverable path that appears in the instruction.",
        path="string",
    ),
    "advance": _tool("advance", "End this phase."),
    "optimize": _tool(
        "optimize",
        "Ask to search for a cheaper design. Refused until hard checks pass.",
    ),
}


def tool_specs(phase):
    return [_SPECS[name] for name in sorted(legal_tools(phase))]


def _clip(text, limit=20000):
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[cut]\n{text[-half:]}"


def _json_object(text):
    for line in reversed(text.splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return {str(key): str(value) for key, value in data.items()}
    return None


async def _usage(session, reply):
    usage = getattr(reply, "usage", None)
    if not usage:
        return
    details = getattr(usage, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", 0) or 0
    await session.usage(
        MODEL,
        getattr(usage, "prompt_tokens", 0) or 0,
        getattr(usage, "completion_tokens", 0) or 0,
        cached,
    )


async def _ask(session, messages, phase):
    tools = tool_specs(phase)
    kwargs = {
        "model": MODEL,
        "messages": messages,
        "max_completion_tokens": MAX_OUTPUT_TOKENS,
        "reasoning_effort": EFFORT,
    }
    if tools and phase != "finish":
        kwargs["tools"] = tools
        kwargs["tool_choice"] = "auto"
    try:
        reply = await client.chat.completions.create(**kwargs)
    except openai.APIError as exc:
        await session.log(f"model call failed: {str(exc)[:300]}")
        raise
    await _usage(session, reply)
    return reply.choices[0].message


async def _mcp(session, cache, server, tool, arguments):
    client_mcp = cache.get(server)
    if client_mcp is None:
        match = next(
            (item for item in session.mcp_servers if item["name"] == server), None
        )
        if match is None:
            return f"error: no MCP server named {server}"
        client_mcp = taskbridge.MCPClient(
            session, match["url"], client="pele-harness"
        )
        await client_mcp.initialize()
        cache[server] = client_mcp
    result = await client_mcp.call_tool(tool, arguments)
    return _clip(json.dumps(result)[:20000])


async def _run_call(session, world, call, cache):
    from domain import Deny

    decision = preflight(world, call)
    if isinstance(decision, Deny):
        return world, decision.reason
    name = call.name
    try:
        if name == "exec":
            result = await session.exec(str(call.args.get("command") or ""))
            text = f"exit code {result['exit_code']}\n{result['output']}"
            return world, _clip(text)
        if name == "read_file":
            path = str(call.args.get("path") or "")
            data = await session.read_file(path)
            if path in world.register.declared_paths:
                world = replace(world, register=note_present(world.register, path))
            return world, _clip(data.decode("utf-8", "replace"))
        if name == "write_file":
            path = str(call.args.get("path") or "")
            content = str(call.args.get("content") or "")
            size = await session.write_file(path, content)
            if path in world.register.declared_paths:
                world = replace(world, register=note_present(world.register, path))
            updated = apply_tool(world, call, {"present": True})
            if isinstance(updated, Deny):
                return world, updated.reason
            return updated, f"wrote {size} bytes to {path}"
        if name == "http":
            raw = str(call.args.get("arguments") or "{}")
            try:
                arguments = json.loads(raw)
            except json.JSONDecodeError:
                arguments = {}
            if not isinstance(arguments, dict):
                arguments = {}
            text = await _mcp(
                session,
                cache,
                str(call.args.get("server") or ""),
                str(call.args.get("tool") or ""),
                arguments,
            )
            return world, text
    except taskbridge.Cancelled:
        raise
    except (taskbridge.TaskError, KeyError, ValueError) as exc:
        return world, f"error: {type(exc).__name__}: {exc}"
    updated = apply_tool(world, call, None)
    if isinstance(updated, Deny):
        return world, updated.reason
    if name == "advance":
        return updated, f"advanced to {updated.phase}"
    return updated, "ok"


async def _read_script(session, path):
    try:
        return (await session.read_file(path)).decode("utf-8", "replace")
    except taskbridge.TaskError:
        return ""


async def _ingest(session, world):
    if world.phase == "compute":
        script = "/tmp/pele/compute.py"
        field = "compute"
    elif world.phase in ("recompute", "optimize"):
        script = "/tmp/pele/recompute.py"
        field = "recompute"
    else:
        return world
    if world.phase == "optimize":
        first = await _read_script(session, "/tmp/pele/compute.py")
        second = await _read_script(session, script)
        if first.strip() and not scripts_independent(first, second):
            register = world.register
            for item in register.constraints:
                if item.kind == "hard" and item.compute is not None:
                    register = record_recompute(register, item.id, item.compute + "#copy")
            return replace(world, register=register)
    elif field == "recompute":
        first = await _read_script(session, "/tmp/pele/compute.py")
        second = await _read_script(session, script)
        if not scripts_independent(first, second):
            await session.log("recompute script matches compute.py")
            return world
    result = await session.exec(
        f"python3 {shlex.quote(script)}", timeout_sec=300
    )
    parsed = _json_object(result["output"])
    if result["exit_code"] != 0 or not parsed:
        await session.log(
            f"{script} did not print a JSON object (exit {result['exit_code']})"
        )
        return world
    register = world.register
    known = {item.id for item in register.constraints}
    for cid, value in parsed.items():
        if cid not in known:
            continue
        if field == "compute":
            register = record_compute(register, cid, value)
        else:
            register = record_recompute(register, cid, value)
    return replace(world, register=register)


async def _snapshot(session, world):
    saved = {}
    if world.phase != "optimize":
        return saved
    for path in world.register.declared_paths:
        try:
            saved[path] = await session.read_file(path)
        except taskbridge.TaskError:
            continue
    return saved


async def _restore(session, saved, register, prior):
    from register import close_recompute

    closed = close_recompute(register)
    if closed.recompute == "agree":
        return closed
    for path, blob in saved.items():
        await session.write_file(path, blob)
    await session.log("optimize failed recompute; restored declared files")
    return prior


async def _phase(session, world, messages, cache):
    from domain import Deny

    messages = list(messages)
    prior = world.register
    saved = await _snapshot(session, world)
    messages.append(
        {
            "role": "user",
            "content": PHASE_TEXT.get(world.phase, "Call advance when done."),
        }
    )
    steps = 0
    while world.phase != "finish" and steps < MAX_STEPS:
        steps += 1
        message = await _ask(session, messages, world.phase)
        text = message.content or ""
        if text.strip():
            session.final_message = text.strip() + "\n\n" + summary(world)
        turn = message.model_dump(exclude_none=True)
        calls = turn.get("tool_calls") or []
        if not calls:
            messages.append(turn)
            messages.append(
                {
                    "role": "user",
                    "content": "That text did not run a tool. Continue this phase, then call advance.",
                }
            )
            continue
        messages.append(turn)
        advanced = None
        for call in calls:
            fn = call["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if not isinstance(args, dict):
                args = {}
            name = fn.get("name")
            if name not in legal_tools(world.phase):
                content = f"{name} is closed in {world.phase}"
                messages.append(
                    {"role": "tool", "tool_call_id": call["id"], "content": content}
                )
                continue
            if name == "advance":
                world = await _ingest(session, world)
            tool = ToolCall(name, args)
            world, content = await _run_call(session, world, tool, cache)
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": call["id"],
                    "content": content,
                }
            )
            if name == "advance" and content.startswith("advanced"):
                advanced = world
        session.final_message = summary(world)
        if advanced is not None:
            if saved:
                register = await _restore(
                    session, saved, advanced.register, prior
                )
                advanced = replace(advanced, register=register)
            return advanced, messages
    forced = await _ingest(session, world)
    moved = apply_tool(forced, ToolCall("advance", {}), None)
    if isinstance(moved, Deny):
        from loop import next_phase

        moved = replace(forced, phase=next_phase(forced))
    if saved:
        register = await _restore(session, saved, moved.register, prior)
        moved = replace(moved, register=register)
    return moved, messages


async def solve(session: taskbridge.Session) -> str:
    listing = await session.exec(
        f"find {shlex.quote(session.workdir)} -type f -print", timeout_sec=120
    )
    paths = [
        line.strip()
        for line in listing["output"].splitlines()
        if line.strip() and not line.startswith("find:")
    ]
    inventory = inventory_from_paths(session.workdir, paths)
    from domain import empty_register

    register = empty_register()
    for path in declared_from_instruction(session.instruction):
        register = declare_path(register, path)
    world = World("prune", inventory, register, 1)
    session.final_message = summary(world)
    active = "\n".join(
        item.path for item in inventory.files if item.role == "active"
    )
    dropped = "\n".join(
        item.path for item in inventory.files if item.role == "superseded"
    )
    messages = [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": (
                session.instruction
                + "\n\nActive files:\n"
                + (active or "(none)")
                + "\n\nSuperseded files, left on disk:\n"
                + (dropped or "(none)")
            ),
        },
    ]
    cache = {}
    while world.phase != "finish":
        world, messages = await _phase(session, world, messages, cache)
        session.final_message = summary(world)
    try:
        message = await _ask(session, messages, "finish")
        prose = (message.content or "").strip()
    except (openai.APIError, taskbridge.Cancelled):
        prose = ""
    text = (prose + "\n\n" if prose else "") + summary(world)
    session.final_message = text
    return text
