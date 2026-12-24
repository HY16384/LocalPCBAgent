"""Whole-project snapshots. The board alone is not enough: DRC rules live in the sibling files."""
import hashlib
import shutil
from pathlib import Path

SUFFIXES = {".kicad_pcb", ".kicad_pro", ".kicad_dru", ".kicad_sch", ".kicad_sym", ".kicad_wks"}


def project_files(folder):
    return sorted(p for p in Path(folder).iterdir()
                  if p.is_file() and not p.name.startswith("._") and (p.suffix in SUFFIXES or p.name in ("fp-lib-table", "sym-lib-table")))


def board_file(folder):
    boards = [p for p in project_files(folder) if p.suffix == ".kicad_pcb"]
    if len(boards) != 1:
        raise ValueError(f"expected one .kicad_pcb in {folder}, found {len(boards)}")
    return boards[0]


def copy_project(src, dst):
    """Make dst hold exactly src's project files."""
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for p in project_files(dst):
        p.unlink()
    for p in project_files(src):
        shutil.copy2(p, dst / p.name)
    return board_file(dst)


def fingerprint(folder, boards=True):
    h = hashlib.sha256()
    for p in project_files(folder):
        if boards or p.suffix != ".kicad_pcb":
            h.update(p.name.encode() + b"\0" + hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()[:16]


class Snapshots:
    """Each snapshot is a plain KiCad project folder, so any of them can be opened directly."""

    def __init__(self, work, store):
        self.work, self.store, self.count = Path(work), Path(store), 0

    def save(self):
        self.count += 1
        name = f"{self.count:04d}"
        copy_project(self.work, self.store / name)
        return name

    def restore(self, name):
        copy_project(self.store / name, self.work)
