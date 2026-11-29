from __future__ import annotations

import subprocess


def command_lines(name: str) -> list[str]:
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name = '"
        + name
        + "'\" | Select-Object ProcessId,CommandLine | Format-List"
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", ps],
        capture_output=True, text=True, timeout=30,
    )
    return (result.stdout + result.stderr).strip().splitlines()


for name in ("node.exe", "pythonw.exe", "cloudflared.exe"):
    print("PROCESS", name)
    for line in command_lines(name):
        if line.strip():
            print(line)
