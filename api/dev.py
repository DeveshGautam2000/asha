"""Start mock Epic and the agent API together: `uv run asha-dev`."""

import subprocess
import sys
import time
from urllib.parse import urlsplit

from agent.config import Settings

API_PORT = 8000


def main() -> int:
    epic_port = urlsplit(Settings().mock_epic_url).port or 8001
    servers: list[subprocess.Popen] = []
    try:
        for app, port in (("mock_epic.main:app", epic_port), ("api.main:app", API_PORT)):
            command = [sys.executable, "-m", "uvicorn", app, "--port", str(port)]
            if app.startswith("mock_epic"):
                command.append("--no-access-log")  # its URLs contain names and dates of birth
            servers.append(subprocess.Popen(command))
        print(f"Asha: http://localhost:{API_PORT}  (Ctrl+C to stop)", flush=True)
        while all(server.poll() is None for server in servers):
            time.sleep(0.5)
        print("A server stopped, so the other one is being stopped too.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for server in servers:
            server.terminate()
        for server in servers:
            server.wait()
