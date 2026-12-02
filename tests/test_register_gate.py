import unittest

from domain import (
    Allow,
    Constraint,
    Deny,
    FileEntry,
    Inventory,
    Register,
    ToolCall,
    World,
)
from gate import gate_optimize, path_outcome, preflight
from loop import advance, next_phase
from register import (
    close_recompute,
    inventory_from_paths,
    mark_superseded,
    record_compute,
    record_recompute,
    scripts_independent,
    upsert_constraint,
)


def _item(value="75C", source="/app/spec.pdf"):
    return Constraint(
        "c1", "NEC 310.16", value, source, "hard", "open", None, None
    )


def _inventory():
    return Inventory("/app", (FileEntry("/app/spec.pdf", "active"),))


def _ready(status="met", recompute="agree", present=("/app/out.csv",)):
    item = Constraint(
        "c1", "NEC 310.16", "75C", "/app/spec.pdf", "hard", status, "1.2", "1.2"
    )
    return Register((item,), ("/app/out.csv",), present, recompute)


class RegisterTests(unittest.TestCase):
    def test_upsert_keeps_one_row_and_replaces_the_value(self):
        first = upsert_constraint(Register((), (), (), "pending"), _item(), _inventory())
        self.assertIsInstance(first, Register)
        second = upsert_constraint(first, _item("90C"), _inventory())
        self.assertIsInstance(second, Register)
        self.assertEqual(len(second.constraints), 1)
        self.assertEqual(second.constraints[0].value, "90C")
        self.assertEqual(second.constraints[0].status, "open")
        self.assertEqual(second.constraints[0].source_path, "/app/spec.pdf")

    def test_upsert_from_a_superseded_file_is_denied(self):
        inventory = mark_superseded(_inventory(), "/app/spec.pdf")
        result = upsert_constraint(
            Register((), (), (), "pending"), _item(), inventory
        )
        self.assertIsInstance(result, Deny)

    def test_agreeing_numbers_close_as_met(self):
        register = record_recompute(
            record_compute(Register((_item(),), (), (), "pending"), "c1", "1.2"),
            "c1",
            "1.2",
        )
        closed = close_recompute(register)
        self.assertEqual(closed.recompute, "agree")
        self.assertEqual(closed.constraints[0].status, "met")

    def test_disagreeing_numbers_close_as_failed(self):
        register = record_recompute(
            record_compute(Register((_item(),), (), (), "pending"), "c1", "1.2"),
            "c1",
            "9.9",
        )
        closed = close_recompute(register)
        self.assertEqual(closed.recompute, "disagree")
        self.assertEqual(closed.constraints[0].status, "failed")

    def test_missing_recompute_stays_pending(self):
        register = record_compute(
            Register((_item(),), (), (), "pending"), "c1", "1.2"
        )
        closed = close_recompute(register)
        self.assertEqual(closed.recompute, "pending")
        self.assertEqual(closed.constraints[0].status, "open")

    def test_a_copied_recompute_script_is_not_independent(self):
        self.assertFalse(scripts_independent("print(1)\n", "print(1)\n"))
        self.assertFalse(scripts_independent("   ", "print(1)\n"))
        self.assertTrue(scripts_independent("print(1)\n", "print(2)\n"))

    def test_lower_revision_in_the_same_folder_is_dropped(self):
        inventory = inventory_from_paths(
            "/app",
            [
                "/app/dir/a_revA.txt",
                "/app/dir/a_revB.txt",
                "/app/dir/notes.txt",
                "/app/other/a_revC.txt",
                "/app/calc_rev2.py",
                "/app/calc_rev10.py",
            ],
        )
        roles = {item.path: item.role for item in inventory.files}
        self.assertEqual(roles["/app/dir/a_revA.txt"], "superseded")
        self.assertEqual(roles["/app/dir/a_revB.txt"], "active")
        self.assertEqual(roles["/app/dir/notes.txt"], "active")
        self.assertEqual(roles["/app/other/a_revC.txt"], "active")
        self.assertEqual(roles["/app/calc_rev2.py"], "superseded")
        self.assertEqual(roles["/app/calc_rev10.py"], "active")
        self.assertEqual(len(inventory.files), 6)

    def test_whitespace_does_not_count_as_a_disagreement(self):
        register = record_recompute(
            record_compute(Register((_item(),), (), (), "pending"), "c1", "1.2"),
            "c1",
            " 1.2 ",
        )
        closed = close_recompute(register)
        self.assertEqual(closed.constraints[0].status, "met")


class GateTests(unittest.TestCase):
    def test_allows_optimize_only_when_hard_checks_and_files_agree(self):
        self.assertIsInstance(gate_optimize(_ready()), Allow)

    def test_refuses_an_open_hard_constraint(self):
        decision = gate_optimize(_ready(status="open", recompute="pending"))
        self.assertIsInstance(decision, Deny)

    def test_refuses_a_failed_hard_constraint(self):
        decision = gate_optimize(_ready(status="failed", recompute="disagree"))
        self.assertIsInstance(decision, Deny)

    def test_refuses_when_recompute_disagrees(self):
        decision = gate_optimize(_ready(recompute="disagree"))
        self.assertIsInstance(decision, Deny)

    def test_refuses_a_missing_declared_path(self):
        decision = gate_optimize(_ready(present=()))
        self.assertIsInstance(decision, Deny)
        self.assertIn("/app/out.csv", decision.reason)

    def test_missing_declared_path_is_zero(self):
        missing = Register((), ("/app/out.csv",), (), "agree")
        self.assertEqual(path_outcome(missing), 0)
        present = Register((), ("/app/out.csv",), ("/app/out.csv",), "agree")
        self.assertEqual(path_outcome(present), 1)
        self.assertEqual(path_outcome(Register((), (), (), "pending")), 0)

    def test_refuses_when_the_register_has_no_hard_constraint(self):
        register = Register((), ("/app/out.csv",), ("/app/out.csv",), "pending")
        decision = gate_optimize(register)
        self.assertIsInstance(decision, Deny)
        self.assertIn("no hard constraint", decision.reason)

    def test_optimize_tool_is_closed_before_the_optimize_phase(self):
        world = World("compute", _inventory(), _ready(), 1)
        decision = preflight(world, ToolCall("optimize", {}))
        self.assertIsInstance(decision, Deny)

    def test_optimize_tool_is_refused_when_the_gate_fails(self):
        world = World("optimize", _inventory(), _ready(status="open"), 1)
        decision = preflight(world, ToolCall("optimize", {}))
        self.assertIsInstance(decision, Deny)

    def test_emit_does_not_enter_optimize_when_the_gate_refuses(self):
        world = World("emit", _inventory(), _ready(status="open"), 1)
        self.assertEqual(next_phase(world), "finish")
        moved = advance(world)
        self.assertIsInstance(moved, World)
        self.assertEqual(moved.phase, "finish")

    def test_recompute_cannot_read_the_compute_script(self):
        world = World("recompute", _inventory(), _ready(), 1)
        denied = preflight(world, ToolCall("read_file", {"path": "/tmp/pele/compute.py"}))
        self.assertIsInstance(denied, Deny)
        allowed = preflight(world, ToolCall("read_file", {"path": "/app/spec.pdf"}))
        self.assertIsInstance(allowed, Allow)

    def test_write_file_is_closed_while_inventory_runs(self):
        world = World(
            "inventory", _inventory(), Register((), (), (), "pending"), 1
        )
        decision = preflight(world, ToolCall("write_file", {"path": "/app/x"}))
        self.assertIsInstance(decision, Deny)


if __name__ == "__main__":
    unittest.main()
