"""What the wall round bare Claude's shell must hide, and what must go on working. Needs Linux with Landlock."""
import getpass, subprocess, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(sys.platform == "linux", "Landlock is part of Linux")
class Confined(unittest.TestCase):
    def test_wall(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            for d in ("work", "tmp", "home"):
                (Path(tmp) / d).mkdir()
            (Path(tmp) / "outside.txt").write_text("a hole")
            sys.path.insert(0, str(ROOT / "scripts"))
            import p5_bare
            wall = Path(tmp) / "wall.sh"
            wall.write_text(p5_bare.WALL.replace(str(p5_bare.ROOT), tmp))
            sh = lambda c: subprocess.run(["/bin/sh", str(wall), c], cwd=f"{tmp}/work", capture_output=True, text=True)
            self.assertEqual(sh("echo x > a; cat a; python3 -c 'print(1 + 1)'; cat <(echo pipe)").stdout, "x\n2\npipe\n")
            shown = sh(f"env; ls -la . /; cat ../outside.txt {ROOT}/README.md {Path.home()}/.claude.json; ls {ROOT} {Path.home()}; cat /etc/passwd /proc/*/cmdline /proc/*/environ; python3 -c 'import pcbnew'").stdout
            for secret in ("a hole", getpass.getuser(), str(ROOT), "pcb_agent"):
                self.assertNotIn(secret, shown)


if __name__ == "__main__":
    unittest.main()
