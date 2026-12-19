"""Real Cloudflare Tunnel integration for temporary public ModelFlow demos."""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import Optional, Tuple

TRYCLOUDFLARE_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")


def start_cloudflare_tunnel(
    port: int = 7860,
    binary: str = "cloudflared",
    timeout_lines: int = 40,
) -> Tuple[Optional[subprocess.Popen], Optional[str]]:
    """Launch a real Cloudflare quick tunnel when cloudflared is installed.

    Returns (process, public_url). Never fabricates a URL if unavailable.
    """
    exe = shutil.which(binary)
    if not exe:
        return None, None

    proc = subprocess.Popen(
        [exe, "tunnel", "--url", f"http://127.0.0.1:{port}", "--no-autoupdate"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    public_url: Optional[str] = None
    assert proc.stdout is not None
    for _ in range(timeout_lines):
        line = proc.stdout.readline()
        if not line:
            break
        match = TRYCLOUDFLARE_RE.search(line)
        if match:
            public_url = match.group(0)
            break
    return proc, public_url
