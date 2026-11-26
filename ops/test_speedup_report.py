"""Focused regression: speedup.ps1 reports sampled load and never mutates in -Report."""
from __future__ import annotations

from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "ops" / "speedup.ps1"

HARNESS = r"""
$ErrorActionPreference = 'Stop'
$global:RemovalCalls = 0
$script:ProcessSample = 0
function Get-PSDrive {
  [pscustomobject]@{ Name='D'; Used=20GB; Free=80GB }
}
function Get-CimInstance {
  [pscustomobject]@{ NumberOfLogicalProcessors=8 }
}
function Get-Process {
  $script:ProcessSample++
  if ($script:ProcessSample -eq 1) {
    return @(
      [pscustomobject]@{ Id=1; ProcessName='CumulativeIdle'; CPU=100.0; WorkingSet=100MB },
      [pscustomobject]@{ Id=2; ProcessName='CurrentBusy'; CPU=10.0; WorkingSet=500MB }
    )
  }
  return @(
    [pscustomobject]@{ Id=1; ProcessName='CumulativeIdle'; CPU=100.05; WorkingSet=110MB },
    [pscustomobject]@{ Id=2; ProcessName='CurrentBusy'; CPU=10.5; WorkingSet=510MB }
  )
}
function Get-ChildItem { return @() }
function Remove-Item {
  $global:RemovalCalls++
  throw 'Report mode attempted Remove-Item'
}
& '__SCRIPT__' -Report -Deep
if ($global:RemovalCalls -ne 0) { throw "Report mode attempted $global:RemovalCalls removal(s)" }
'REPORT_TEST_OK'
"""


class SpeedupReportTests(unittest.TestCase):
    def test_report_uses_current_cpu_sample_and_never_removes(self):
        harness = HARNESS.replace("__SCRIPT__", str(SCRIPT).replace("'", "''"))
        completed = subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", harness],
            cwd=ROOT, capture_output=True, text=True, timeout=60,
        )
        output = completed.stdout + completed.stderr
        self.assertEqual(completed.returncode, 0, output)
        self.assertIn("REPORT_TEST_OK", output)
        self.assertIn("CPU_pct_1s", output)
        self.assertIn("RAM_MB", output)
        self.assertIn("CPU_seconds_total", output)
        self.assertIn("share of all cores", output)
        self.assertIn("(report only)", output)
        # CumulativeIdle has 100 CPU seconds but almost no sampled load. The
        # currently busy process must sort first despite lower lifetime CPU.
        self.assertLess(output.index("CurrentBusy"), output.index("CumulativeIdle"), output)


if __name__ == "__main__":
    unittest.main(verbosity=2)
