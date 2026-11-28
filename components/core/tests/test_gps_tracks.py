import re
import shutil
import subprocess
from pathlib import Path

import pytest


GPS_TRACKS_JS = Path(__file__).parents[1] / "app" / "static" / "gps-tracks.js"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is required for the JS runtime regression")
def test_gps_timestamp_formatter_accepts_timezone_name_with_date_and_time():
    source = GPS_TRACKS_JS.read_text(encoding="utf-8")
    match = re.search(
        r"function formatTimestamp\(value\) \{.*?\n  \}",
        source,
        re.DOTALL,
    )
    assert match is not None

    script = (
        match.group()
        + '\nconsole.log(formatTimestamp("2026-01-05T05:00:00+00:00"));'
    )
    result = subprocess.run(
        ["node", "-e", script],
        capture_output=True,
        check=False,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()
