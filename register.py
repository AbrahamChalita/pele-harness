from __future__ import annotations

import re

from domain import Constraint, Deny, FileEntry, FileRole, Inventory, Register

_SUPERSEDED = re.compile(
    r"superseded|obsolete|do[-_ ]?not[-_ ]?use|outdated|old[-_ ]rev|voided",
    re.IGNORECASE,
)


def role_for_path(path: str) -> FileRole:
    if _SUPERSEDED.search(path):
        return "superseded"
    return "active"


def inventory_from_paths(workdir: str, paths: list[str]) -> Inventory:
    files = []
    seen = set()
    for raw in paths:
        path = raw.strip()
        if not path or path in seen:
            continue
        seen.add(path)
        files.append(FileEntry(path, role_for_path(path)))
    return Inventory(workdir, tuple(files))


def working_set(inventory: Inventory) -> tuple[str, ...]:
    return tuple(item.path for item in inventory.files if item.role == "active")


def _active(inventory: Inventory, path: str) -> bool:
    for item in inventory.files:
        if item.path == path:
            return item.role == "active"
    return False


def mark_superseded(inventory: Inventory, path: str) -> Inventory:
    found = False
    files = []
    for item in inventory.files:
        if item.path == path:
            files.append(FileEntry(path, "superseded"))
            found = True
        else:
            files.append(item)
    if not found:
        files.append(FileEntry(path, "superseded"))
    return Inventory(inventory.workdir, tuple(files))


def upsert_constraint(
    register: Register, item: Constraint, inventory: Inventory
) -> Register | Deny:
    if not item.clause.strip() or not item.value.strip() or not item.source_path.strip():
        return Deny("constraint needs a clause, a value, and a source path")
    if item.kind not in ("hard", "soft", "objective"):
        return Deny("kind must be hard, soft, or objective")
    if not _active(inventory, item.source_path):
        return Deny(f"source is not an active file: {item.source_path}")
    kept = []
    replaced = False
    for current in register.constraints:
        if current.clause == item.clause and current.source_path == item.source_path:
            kept.append(item)
            replaced = True
        else:
            kept.append(current)
    if not replaced:
        kept.append(item)
    return Register(
        tuple(kept),
        register.declared_paths,
        register.present_paths,
        register.recompute,
    )


def declare_path(register: Register, path: str) -> Register:
    paths = register.declared_paths
    if path not in paths:
        paths = paths + (path,)
    return Register(
        register.constraints, paths, register.present_paths, register.recompute
    )


def note_present(register: Register, path: str) -> Register:
    present = register.present_paths
    if path not in present:
        present = present + (path,)
    return Register(
        register.constraints, register.declared_paths, present, register.recompute
    )


def _replace(register: Register, constraint_id: str, **fields: object) -> Register:
    kept = []
    for item in register.constraints:
        if item.id == constraint_id:
            data = item.__dict__.copy()
            data.update(fields)
            kept.append(Constraint(**data))
        else:
            kept.append(item)
    return Register(
        tuple(kept),
        register.declared_paths,
        register.present_paths,
        register.recompute,
    )


def record_compute(register: Register, constraint_id: str, value: str) -> Register:
    return _replace(register, constraint_id, compute=value)


def record_recompute(register: Register, constraint_id: str, value: str) -> Register:
    return _replace(register, constraint_id, recompute=value)


def values_agree(compute: str, recompute: str) -> bool:
    return compute.strip() == recompute.strip()


def close_recompute(register: Register) -> Register:
    kept = []
    for item in register.constraints:
        if item.kind != "hard":
            kept.append(item)
            continue
        if item.compute is None or item.recompute is None:
            kept.append(
                Constraint(
                    item.id,
                    item.clause,
                    item.value,
                    item.source_path,
                    item.kind,
                    "open",
                    item.compute,
                    item.recompute,
                )
            )
            continue
        status = "met" if values_agree(item.compute, item.recompute) else "failed"
        kept.append(
            Constraint(
                item.id,
                item.clause,
                item.value,
                item.source_path,
                item.kind,
                status,
                item.compute,
                item.recompute,
            )
        )
    hard = [item for item in kept if item.kind == "hard"]
    if any(item.status == "failed" for item in hard):
        state = "disagree"
    elif hard and all(item.status == "met" for item in hard):
        state = "agree"
    else:
        state = "pending"
    return Register(
        tuple(kept), register.declared_paths, register.present_paths, state
    )
