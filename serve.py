"""WebSocket entry. `taskbridge.run` sends the return value as `done`."""

import harness
import taskbridge

if __name__ == "__main__":
    taskbridge.run(harness.solve)
