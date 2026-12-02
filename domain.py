from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Phase = Literal[
    "inventory",
    "prune",
    "register",
    "compute",
    "recompute",
    "emit",
    "optimize",
    "finish",
]
Kind = Literal["hard", "soft", "objective"]
Status = Literal["open", "met", "failed"]
FileRole = Literal["active", "superseded", "unknown"]
Recompute = Literal["pending", "agree", "disagree"]
ToolName = Literal[
    "exec",
    "read_file",
    "write_file",
    "http",
    "upsert_constraint",
    "mark_superseded",
    "declare_path",
    "advance",
    "optimize",
]


@dataclass(frozen=True)
class Constraint:
    id: str
    clause: str
    value: str
    source_path: str
    kind: Kind
    status: Status
    compute: str | None
    recompute: str | None


@dataclass(frozen=True)
class FileEntry:
    path: str
    role: FileRole


@dataclass(frozen=True)
class Inventory:
    workdir: str
    files: tuple[FileEntry, ...]


@dataclass(frozen=True)
class Register:
    constraints: tuple[Constraint, ...]
    declared_paths: tuple[str, ...]
    present_paths: tuple[str, ...]
    recompute: Recompute


@dataclass(frozen=True)
class Deny:
    reason: str


@dataclass(frozen=True)
class Allow:
    pass


GateDecision = Deny | Allow


@dataclass(frozen=True)
class ToolCall:
    name: ToolName
    args: dict[str, object]


@dataclass(frozen=True)
class World:
    phase: Phase
    inventory: Inventory
    register: Register
    repairs: int = 1


def empty_register() -> Register:
    return Register((), (), (), "pending")


def empty_world(workdir: str) -> World:
    return World("inventory", Inventory(workdir, ()), empty_register(), 1)
