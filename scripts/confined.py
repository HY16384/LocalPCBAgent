"""Run a command that can only see the system's programs and the folders named: confined.py FOLDER... -- COMMAND...

For the bare Claude of PHASE4_PLAN.md, section 8: without this its shell could read the designer's own board, this project's engine and the router.
Landlock (Linux 5.13 on) needs no rights, unlike bubblewrap, which Ubuntu keeps from normal users. It limits files, not the network.
"""
import ctypes, glob, os, sys

CREATE, ADD, RESTRICT = 444, 445, 446   # system calls, the same on every architecture
READ, ALL = 0b1101, (1 << 13) - 1       # execute, read files and list folders; every right of the first version
SYSTEM = ["/usr/bin", "/usr/share", "/usr/lib/x86_64-linux-gnu", "/usr/lib/locale", "/usr/lib/ssl", "/usr/lib/git-core", "/lib64", "/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/proc/filesystems", "/sys", "/run/systemd/resolve"]   # not /usr/lib/python3: pcbnew, KiCad's own editing library, is there; nor the rest of /proc: it shows every running program


def confine(folders):
    libc = ctypes.CDLL(None, use_errno=True)

    def call(n, *args):
        if (r := libc.syscall(n, *args)) < 0:
            raise OSError(ctypes.get_errno(), f"landlock call {n} failed")
        return r
    rules = call(CREATE, ctypes.byref(ctypes.c_uint64(ALL)), 8, 0)
    # not the lists of users and groups: a file listing would show the user's login name
    etc = [p for p in glob.glob("/etc/*") if not os.path.basename(p).startswith(("passwd", "group", "shadow", "gshadow", "subuid", "subgid"))]
    shared = [p for p in [*SYSTEM, f"/usr/lib/python3.{sys.version_info.minor}", *etc, *glob.glob("/usr/lib/*.so*")] if os.path.exists(p)]
    for path, rights in [*((p, READ if os.path.isdir(p) else 0b101) for p in shared), ("/dev", 0b1111), *((f, ALL) for f in folders)]:
        fd = os.open(path, os.O_PATH)
        call(ADD, rules, 1, ctypes.byref((ctypes.c_char * 12).from_buffer_copy(rights.to_bytes(8, "little") + fd.to_bytes(4, "little"))), 0)
        os.close(fd)
    libc.prctl(38, 1, 0, 0, 0)   # no new privileges, or the kernel refuses
    call(RESTRICT, rules, 0)


if __name__ == "__main__":
    at = sys.argv.index("--")
    confine(sys.argv[1:at])
    os.execvp(sys.argv[at + 1], sys.argv[at + 1:])
