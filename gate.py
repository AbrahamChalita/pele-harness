from __future__ import annotations

from domain import Allow, Deny, GateDecision, Register, ToolCall, World


def gate_optimize(register: Register) -> GateDecision:
    hard = [item for item in register.constraints if item.kind == "hard"]
    if not hard:
        return Deny("no hard constraint is on the register")
    if register.recompute != "agree":
        return Deny(f"recompute is {register.recompute}")
    for item in hard:
        if item.status != "met":
            return Deny(f"hard constraint {item.clause} is {item.status}")
    if not register.declared_paths:
        return Deny("no declared path")
    missing = [
        path
        for path in register.declared_paths
        if path not in register.present_paths
    ]
    if missing:
        return Deny("declared path missing: " + ", ".join(missing))
    return Allow()


def path_outcome(register: Register) -> int:
    if not register.declared_paths:
        return 0
    if any(path not in register.present_paths for path in register.declared_paths):
        return 0
    return 1


def combine(first: GateDecision, second: GateDecision) -> GateDecision:
    if isinstance(first, Deny):
        return first
    return second


def preflight(world: World, call: ToolCall) -> GateDecision:
    from loop import legal_tools

    if call.name not in legal_tools(world.phase):
        return Deny(f"{call.name} is closed in {world.phase}")
    if call.name == "optimize":
        return gate_optimize(world.register)
    if call.name == "read_file" and world.phase == "recompute":
        path = str(call.args.get("path") or "")
        if path == "/tmp/pele/compute.py":
            return Deny("recompute cannot read the compute script")
    if call.name == "write_file":
        path = str(call.args.get("path") or "")
        if path in world.register.declared_paths and world.phase == "recompute":
            return Deny("recompute cannot write a declared path")
        if world.phase == "optimize" and not path.startswith("/tmp/pele/"):
            if path not in world.register.declared_paths:
                return Deny("optimize may write /tmp/pele/ or a declared path")
            return gate_optimize(world.register)
    if call.name == "upsert_constraint":
        source = str(call.args.get("source_path") or "")
        for item in world.inventory.files:
            if item.path == source and item.role != "active":
                return Deny(f"source is not an active file: {source}")
    return Allow()
