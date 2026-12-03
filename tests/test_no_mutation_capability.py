"""Static guard: the bmd_guest package contains no mutation-capable code.

This is a regression tripwire for reviewers, not a sandbox. Adding any of the
calls, imports or flags below to bmd_guest/ must fail CI and requires an
explicit security review and PI approval (see SECURITY.md).
"""

import ast
import pathlib
import unittest

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "bmd_guest"

FORBIDDEN_IMPORTS = {
    "subprocess", "socket", "shutil", "urllib", "http", "requests", "httpx", "paramiko",
    "asyncssh", "fabric", "ctypes", "cffi", "importlib", "pickle", "marshal", "shelve",
    "multiprocessing", "pty", "tempfile", "git", "github", "bmd_run", "bmd_check", "sqlite3",
    "ftplib", "smtplib", "telnetlib", "xmlrpc", "webbrowser", "runpy", "code", "pdb",
}
FORBIDDEN_NAMES = {"eval", "exec", "compile", "__import__", "breakpoint", "globals", "setattr", "delattr"}
FORBIDDEN_OS_ATTRIBUTES = {
    "write", "pwrite", "writev", "remove", "unlink", "rmdir", "removedirs", "rename",
    "renames", "replace", "mkdir", "makedirs", "mkfifo", "mknod", "chmod", "fchmod", "lchmod",
    "chown", "fchown", "lchown", "symlink", "link", "truncate", "ftruncate", "utime",
    "system", "popen", "fork", "forkpty", "kill", "killpg", "putenv", "unsetenv", "setuid",
    "seteuid", "setgid", "chdir", "fchdir", "chroot", "startfile", "posix_spawn", "posix_spawnp",
    "O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND", "O_EXCL", "O_TMPFILE",
}
FORBIDDEN_METHODS = {"write_text", "write_bytes", "touch", "unlink", "rmdir", "mkdir",
                     "rename", "replace", "chmod", "symlink_to", "hardlink_to", "send", "sendall"}


def _sources():
    files = sorted(PACKAGE.glob("**/*.py"))
    assert files, "package not found"
    return [(path, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))) for path in files]


def violations(tree):
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += ["import " + a.name for a in node.names if a.name.split(".")[0] in FORBIDDEN_IMPORTS]
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if (node.module or "").split(".")[0] in FORBIDDEN_IMPORTS:
                found.append("import " + (node.module or ""))
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            found.append("name " + node.id)
        elif isinstance(node, ast.Attribute):
            if isinstance(node.value, ast.Name) and node.value.id == "os" and (
                    node.attr in FORBIDDEN_OS_ATTRIBUTES or node.attr.startswith(("exec", "spawn"))):
                found.append("os." + node.attr)
            elif node.attr in FORBIDDEN_METHODS:
                found.append("." + node.attr)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
            mode = node.args[1] if len(node.args) > 1 else None
            for keyword in node.keywords:
                if keyword.arg == "mode":
                    mode = keyword.value
            if mode is not None and not (isinstance(mode, ast.Constant) and mode.value in ("r", "rb", "rt")):
                found.append("open(mode) line %d" % node.lineno)
    return found


class NoMutationCapabilityTests(unittest.TestCase):
    def test_package_has_no_mutation_capable_code(self):
        for path, tree in _sources():
            with self.subTest(file=path.name):
                self.assertEqual(violations(tree), [])

    def test_the_guard_detects_each_kind_of_violation(self):
        for source in ("import subprocess", "from socket import socket", "import urllib.request",
                       "os.write(1, b'x')", "os.open('f', os.O_WRONLY)", "os.execv('/bin/sh', [])",
                       "os.system('id')", "os.unlink('f')", "open('f', 'w')", "open('f', mode='a')",
                       "open('f', m)", "eval('1')", "__import__('os')", "p.write_text('x')",
                       "s.sendall(b'x')"):
            with self.subTest(source=source):
                self.assertTrue(violations(ast.parse(source)))
        self.assertEqual(violations(ast.parse("open('f')\nopen('f', 'rb')\nos.open('f', os.O_RDONLY)")), [])


if __name__ == "__main__":
    unittest.main()
