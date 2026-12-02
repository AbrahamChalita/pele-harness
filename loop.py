from __future__ import annotations

from dataclasses import replace

from domain import Allow, Deny, Phase, ToolCall, ToolName, World
from gate import gate_optimize
from register import close_recompute

_ORDER: tuple[Phase, ...] = (
    "inventory",
    "prune",
    "register",
    "compute",
    "recompute",
    "emit",
    "optimize",
    "finish",
)

_TOOLS: dict[Phase, frozenset[ToolName]] = {
    "inventory": frozenset({"exec", "read_file", "http", "advance"}),
    "prune": frozenset(
        {"exec", "read_file", "http", "mark_superseded", "advance"}
    ),
    "register": frozenset(
        {"exec", "read_file", "http", "upsert_constraint", "advance"}
    ),
    "compute": frozenset(
        {
            "exec",
            "read_file",
            "write_file",
            "http",
            "upsert_constraint",
            "advance",
        }
    ),
    "recompute": frozenset(
        {
            "exec",
            "read_file",
            "write_file",
            "http",
            "upsert_constraint",
            "advance",
        }
    ),
    "emit": frozenset(
        {
            "exec",
            "read_file",
            "write_file",
            "http",
            "declare_path",
            "advance",
        }
    ),
    "optimize": frozenset(
        {
            "exec",
            "read_file",
            "write_file",
            "http",
            "upsert_constraint",
            "declare_path",
            "optimize",
            "advance",
        }
    ),
    "finish": frozenset(),
}


def legal_tools(phase: Phase) -> frozenset[ToolName]:
    return _TOOLS[phase]


def next_phase(world: World) -> Phase:
    phase = world.phase
    if phase == "finish":
        return "finish"
    if phase == "recompute":
        if world.register.recompute == "agree":
            return "emit"
        if world.register.recompute == "disagree" and world.repairs > 0:
            return "compute"
        return "emit"
    if phase == "emit":
        if isinstance(gate_optimize(world.register), Allow):
            return "optimize"
        return "finish"
    if phase == "optimize":
        return "finish"
    return _ORDER[_ORDER.index(phase) + 1]


def advance(world: World) -> World | Deny:
    register = world.register
    if world.phase == "register":
        for item in register.constraints:
            if item.kind == "hard" and not item.value.strip():
                return Deny(f"hard constraint {item.clause} has no value")
    if world.phase == "compute":
        for item in register.constraints:
            if item.kind == "hard" and item.compute is None:
                return Deny(f"hard constraint {item.clause} has no compute value")
    if world.phase == "recompute":
        register = close_recompute(register)
        if register.recompute == "pending":
            return Deny("recompute is pending")
        world = replace(world, register=register)
    if world.phase == "emit":
        if not world.register.declared_paths:
            return Deny("no declared path")
        missing = [
            path
            for path in world.register.declared_paths
            if path not in world.register.present_paths
        ]
        if missing:
            return Deny("declared path missing: " + ", ".join(missing))
    nxt = next_phase(world)
    repairs = world.repairs
    if world.phase == "recompute" and nxt == "compute":
        repairs = world.repairs - 1
    return replace(world, phase=nxt, repairs=repairs)


def apply_tool(world: World, call: ToolCall, result: object) -> World | Deny:
    from gate import preflight
    from register import (
        declare_path,
        mark_superseded,
        note_present,
        record_compute,
        record_recompute,
        upsert_constraint,
    )
    from domain import Constraint

    decision = preflight(world, call)
    if isinstance(decision, Deny):
        return decision
    if call.name == "advance":
        return advance(world)
    if call.name == "mark_superseded":
        path = str(call.args.get("path") or "")
        return replace(world, inventory=mark_superseded(world.inventory, path))
    if call.name == "declare_path":
        path = str(call.args.get("path") or "")
        return replace(world, register=declare_path(world.register, path))
    if call.name == "upsert_constraint":
        raw_kind = call.args.get("kind") or "hard"
        if raw_kind not in ("hard", "soft", "objective"):
            return Deny("kind must be hard, soft, or objective")
        item = Constraint(
            id=str(call.args.get("id") or call.args.get("clause") or ""),
            clause=str(call.args.get("clause") or ""),
            value=str(call.args.get("value") or ""),
            source_path=str(call.args.get("source_path") or ""),
            kind=raw_kind,
            status="open",
            compute=None,
            recompute=None,
        )
        updated = upsert_constraint(world.register, item, world.inventory)
        if isinstance(updated, Deny):
            return updated
        return replace(world, register=updated)
    if call.name == "optimize":
        return world
    if isinstance(result, dict) and result.get("present") and call.name == "write_file":
        path = str(call.args.get("path") or "")
        return replace(world, register=note_present(world.register, path))
    if isinstance(result, dict) and "compute" in result:
        return replace(
            world,
            register=record_compute(
                world.register, str(result["id"]), str(result["compute"])
            ),
        )
    if isinstance(result, dict) and "recompute" in result:
        return replace(
            world,
            register=record_recompute(
                world.register, str(result["id"]), str(result["recompute"])
            ),
        )
    return world


def summary(world: World) -> str:
    lines = [f"Phase ended at {world.phase}."]
    lines.append("Constraint register:")
    if not world.register.constraints:
        lines.append("- (none)")
    for item in world.register.constraints:
        lines.append(
            f"- {item.clause}: {item.value} ({item.source_path})"
            f" {item.kind} {item.status}"
        )
    decision = gate_optimize(world.register)
    if isinstance(decision, Allow):
        lines.append("Optimize: allowed.")
    else:
        lines.append(f"Optimize: refused. {decision.reason}")
    lines.append("Deliverables:")
    if not world.register.declared_paths:
        lines.append("- (none declared)")
    for path in world.register.declared_paths:
        mark = "present" if path in world.register.present_paths else "missing"
        lines.append(f"- {path}: {mark}")
    dropped = [
        item.path for item in world.inventory.files if item.role == "superseded"
    ]
    if dropped:
        lines.append("Superseded files left on disk: " + ", ".join(dropped))
    return "\n".join(lines)
