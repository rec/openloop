"""Show page loads and anonymous listening statistics for an openLoop player."""

import re
import subprocess
import sys
from pathlib import Path

import tyro
from pydantic import BaseModel


class PlayerStats(BaseModel, frozen=True):
    slug: tyro.conf.Positional[str] = "size-probe-arch"
    """The last part of the player URL."""

    def run(self) -> None:
        if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", self.slug):
            sys.exit("Use a player slug such as size-probe-arch.")
        source = Path(__file__).with_name("player_report.py").read_text()
        command = "python3 -c 'import sys; exec(sys.stdin.read()); report(sys.argv[1])'"
        result = subprocess.run(
            ["ssh", "-T", "root@server.swirly.com", command, self.slug],
            input=source,
            text=True,
        )
        if result.returncode:
            sys.exit(result.returncode)


if __name__ == "__main__":
    tyro.cli(PlayerStats).run()
