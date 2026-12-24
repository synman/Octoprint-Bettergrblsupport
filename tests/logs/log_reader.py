"""What a project's code does about logging, read from disk by AST. No import of the app.

One function per finding. A test, or the census in `__main__`, takes its facts from here and
never from a list typed into a test. Standard library only.

A conformity test holds a product to named obligations: every module has a logger, every entry
point (`unlogged_entries`), except handler (`unlogged_handlers`) and call that leaves the process
(`unlogged_outside_calls`) writes a line, and nothing turns logging off (`disable_calls`,
`propagate_off`). `coverage` is a number for the census only: a share of functions rewards filler.

Entry points with no decorator have readers of their own: programs (`unlogged_mains`), functions
registered by a call (`unlogged_registered`) and HTTP `do_*` methods (`unlogged_http_handlers`).
A wrapper installed by a call covers entries only while the install is unconditional
(`covered_by_install`). A helper that writes a line for its caller counts when `line_writers` names it.

No log grows for ever: `unbounded_sinks` names each place a file grows with no cap, and
`bound_settings` the size cap, kept count and age settings the code names. `log_files` names the
places it sees a file opened to hold log lines, capped or not. Both see only the forms that the
docstring of `log_files` allows for.

The reader judges what the source spells out. It does not run it, so a call through a name it
cannot resolve is not seen, and it does not follow a call into another file.
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
SETUP_CALLS = {"logging.basicConfig", "logging.config.dictConfig", "logging.config.fileConfig"}
_STDOUT = {"sys.stdout", "sys.__stdout__"}
_STDOUT_WRITES = {f"{o}{part}.{how}" for o in _STDOUT for part in ("", ".buffer") for how in ("write", "writelines")}
_SKIP_DIRS = {
    ".git", "node_modules", "dist", "build", "__pycache__", ".pytest_cache", ".ruff_cache",
    ".venv", "venv", "tests", "test", "evaluations", "examples", "docs",
}  # fmt: skip
# Calls that leave the process, by their dotted name after imports are resolved.
_OUTSIDE_CALLS = {
    "subprocess.run", "subprocess.Popen", "subprocess.check_output", "subprocess.check_call", "subprocess.call",
    "os.system", "os.popen", "asyncio.create_subprocess_exec", "asyncio.create_subprocess_shell",
    "urllib.request.urlopen", "socket.create_connection", "socket.getaddrinfo",
    "asyncio.open_connection", "asyncio.open_unix_connection", "os.posix_spawn", "os.posix_spawnp",
    "sqlite3.connect",
}  # fmt: skip
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "send", "stream"}
# Whole names that read as an HTTP client, leading underscores aside. A longer name counts when it
# ends in `client` or holds `http`: `api_client`, `http_session`. `pending_requests` does not.
_HTTP_OWNERS = {"httpx", "requests", "client", "session", "http"}
# What makes a name a client, whatever it is called.
_HTTP_CLIENTS = {"httpx.Client", "httpx.AsyncClient", "requests.Session", "requests.session", "aiohttp.ClientSession"}
# Objects that are not HTTP clients by name, and the one method of each that leaves the process.
_OPENERS = {"urllib.request.build_opener", "urllib.request.OpenerDirector"}
_CONNECTIONS = {"http.client.HTTPConnection", "http.client.HTTPSConnection"}
_SOCKETS = {"socket.socket"}
# `<browser context>.request.get(...)`: a word of the context's name that says it is one.
_BROWSER_WORDS = {"ctx", "context", "page", "browser"}
_BROWSER_METHODS = {"get", "post", "put", "patch", "delete", "head", "fetch"}
# Handlers that never cap their file, and the two that cap it only when told to.
_PLAIN_HANDLERS = {"logging.FileHandler", "logging.handlers.WatchedFileHandler"}
_SIZE_HANDLER = "logging.handlers.RotatingFileHandler"
_TIME_HANDLER = "logging.handlers.TimedRotatingFileHandler"
_DOTTED_FILE_HANDLER = re.compile(r"[A-Za-z_][\w.]*\.\w*FileHandler")
# Calls whose first argument is a path and whose second is the mode.
_PATH_WRAPS = {"Path", "pathlib.Path", "str", "os.fspath"}
_OPENS = {"open", "io.open", "codecs.open", "gzip.open", "bz2.open", "lzma.open", "os.fdopen"}
_MODE = re.compile(r"[rwaxbtU+]+")
# Calls that lock a file: a handle that only reaches these is a lock file, not a log.
_LOCKS = {"fcntl.flock", "fcntl.lockf"}
# The standard streams, and the calls whose `stdout=` and `stderr=` a child process writes to.
_STREAMS = {f"sys.{s}" for s in ("stdout", "stderr", "__stdout__", "__stderr__")}
_CHILD_CALLS = {"subprocess." + c for c in ("Popen", "run", "call", "check_call", "check_output")}
_BOUND_NAMES = "MAX_BYTES|KEEP|MAX_DAYS"
# What a package does to be called from outside with no `__main__` guard: it builds a server or a
# command line app of a known library, or registers a function with one.
_APPS = re.compile(
    r"(?:mcp|fastmcp|fastapi|flask|starlette|typer)\.(?:[\w.]*\.)?"
    r"(?:FastMCP|MCPServer|Server|FastAPI|Flask|Starlette|Typer)"
)
_REGISTERS = {"tool", "call_tool", "resource", "prompt", "command", "route"}
_REGISTER_CALLS = {"add_tool", "add_resource", "add_prompt", "add_command"}
_SCRIPT_KEY = re.compile(r"(?:project|tool\.poetry)\.(?:gui-)?scripts(?:\.|$)")
# A function shorter than this many statements owes no log line of its own.
SMALL_FUNCTION = 5


def _git_files(root: Path, untracked: bool) -> list[str] | None:
    """Git's Python files under `root`, from one process. None where git cannot answer."""
    which = ["--cached", "--others", "--exclude-standard"] if untracked else ["--cached"]
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", *which, "--", "*.py"],
            cwd=root, capture_output=True, text=True, check=True, timeout=30,
        ).stdout  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return sorted({name for name in listed.split("\0") if name})


def python_files(root: Path, *, untracked: bool = True) -> list[str]:
    """Every product Python file, as a path from the root.

    In a git work tree: the tracked files and, unless `untracked` is false, the untracked ones git
    does not ignore. Anywhere else, or where git cannot answer, the folder is walked. So is a
    folder with no `.git` of its own for which git lists nothing: an ignored copy inside a work tree.
    """
    root = Path(root)
    listed = _git_files(root, untracked)
    if listed is None or not (listed or (root / ".git").exists()):
        listed = [str(p.relative_to(root)) for p in root.rglob("*.py")]
    keep = []
    for name in listed:
        parts = Path(name).parts
        if _SKIP_DIRS & set(parts[:-1]):
            continue
        if parts[-1].startswith("test_") or parts[-1] == "conftest.py":
            continue
        if (root / name).is_file():
            keep.append(name)
    return sorted(keep)


_KEPT_WALKS = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _walk(node: ast.AST) -> list[ast.AST]:
    """`ast.walk(node)` as a list, in the same order. The list of a module, function or class is kept
    on the node, since the checks walk the same ones many times. No check changes a tree it has read."""
    if not isinstance(node, _KEPT_WALKS):
        return list(ast.walk(node))
    kept = node.__dict__.get("_walked")
    if kept is None:
        kept = node.__dict__["_walked"] = list(ast.walk(node))
    return kept


def _tree(root: Path, name: str) -> ast.Module:
    return ast.parse((Path(root) / name).read_text(encoding="utf-8"), filename=name)


def _is_get_logger(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, (ast.Attribute, ast.Name))
        and (getattr(node.func, "attr", None) or getattr(node.func, "id", None)) == "getLogger"
    )


def logger_names(tree: ast.Module) -> set[str]:
    """The names a module binds to a logger, at any depth."""
    names = set()
    for node in _walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and _is_get_logger(node.value):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names |= {t.id for t in targets if isinstance(t, ast.Name)}
            names |= {t.attr for t in targets if isinstance(t, ast.Attribute)}
    return names


def _is_line_writer(call: ast.Call, line_writers: frozenset[str]) -> bool:
    """`name(...)`, `self.name(...)`, or a dotted name written out in full, such as `journal.write_line(...)`."""
    func = call.func
    if isinstance(func, ast.Name):
        return func.id in line_writers
    if not isinstance(func, ast.Attribute):
        return False
    if getattr(func.value, "id", None) in ("self", "cls"):
        return func.attr in line_writers
    return _dotted(func, {}) in line_writers


def log_calls(tree: ast.Module, line_writers: frozenset[str] = frozenset()) -> list[ast.Call]:
    """Every call that writes a log line: `<logger>.info(...)`, `self.log.debug(...)`, `logging.warning(...)`.

    `line_writers` names the project's own helpers that write a line for their caller.
    """
    known = logger_names(tree) | {"logging"}
    found = []
    for node in _walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if line_writers and _is_line_writer(node, line_writers):
            found.append(node)
            continue
        if not isinstance(node.func, ast.Attribute) or node.func.attr not in LOG_METHODS:
            continue
        owner = node.func.value
        name = getattr(owner, "id", None) or getattr(owner, "attr", None)
        if name in known or (name or "").lower().lstrip("_") in {"log", "logger"}:
            found.append(node)
    return found


def _functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [n for n in _walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _statements(fn: ast.AST) -> int:
    return sum(isinstance(n, ast.stmt) for n in _walk(fn)) - 1


def _own_nodes(body: list[ast.stmt]):
    """Every node of a body, leaving out nested functions and classes: they answer for themselves."""
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    todo = [n for n in body if not isinstance(n, nested)]
    while todo:
        node = todo.pop()
        yield node
        todo += [c for c in ast.iter_child_nodes(node) if not isinstance(c, nested)]


def _decorator_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """`@tool`, `@server.tool()` and `@a.tool` all name `tool`."""
    names = set()
    for decorator in fn.decorator_list:
        node = decorator.func if isinstance(decorator, ast.Call) else decorator
        names.add(getattr(node, "id", None) or getattr(node, "attr", None))
    return names - {None}


def _aliases(tree: ast.Module) -> dict[str, str]:
    """What each imported name stands for: `sp` is `subprocess`, `urlopen` is `urllib.request.urlopen`."""
    found = {}
    for node in _walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.asname: a.name for a in node.names if a.asname}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found |= {a.asname or a.name: f"{node.module}.{a.name}" for a in node.names}
    return found


def _dotted(node: ast.AST, aliases: dict[str, str]) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return ""
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def modules_without_logger(root: Path, files: list[str], *, line_writers: frozenset[str] = frozenset()) -> list[str]:
    """Files that define a function, bind no logger and call no named line writer."""
    out = []
    for name in files:
        tree = _tree(root, name)
        writes = any(_is_line_writer(c, line_writers) for c in log_calls(tree, line_writers))
        if _functions(tree) and not logger_names(tree) and not writes:
            out.append(name)
    return out


def _builds_a_string(node: ast.AST) -> bool:
    """An f-string, `.format`, or `%` or `+` on a string written in the source."""
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.Call):
        return isinstance(node.func, ast.Attribute) and node.func.attr == "format"
    if isinstance(node, ast.BinOp):
        return any(
            _builds_a_string(side) or isinstance(getattr(side, "value", None), str) for side in (node.left, node.right)
        )
    return False


def eager_log_calls(root: Path, files: list[str]) -> list[str]:
    """Log calls that build a text before the level is checked: an f-string, `%`, `+` or `.format`.

    The message counts with any `%` or `+`. An argument after it counts when it spells a string out,
    so arithmetic passes. Function calls, such as `json.dumps(x)`, and a variable built just before
    the log call are not judged.
    """
    out = []
    for name in files:
        for call in log_calls(_tree(root, name)):
            args = call.args[1:] if call.func.attr == "log" else call.args
            if not args:
                continue
            if isinstance(args[0], ast.BinOp) or any(_builds_a_string(arg) for arg in args):
                out.append(f"{name}:{call.lineno}")
    return out


def _is_stdout_descriptor(node: ast.expr, aliases: dict[str, str]) -> bool:
    """`1`, or `sys.stdout.fileno()`."""
    if isinstance(node, ast.Call):
        return _dotted(node.func, aliases) in {f"{o}.fileno" for o in _STDOUT}
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == 1


def prints(root: Path, files: list[str]) -> list[str]:
    """Every write to stdout, which a stdio server owns: `print`, `sys.stdout.write` or `writelines`,
    and `os.write` to descriptor 1.

    A `print` is one unless its `file=` names something other than stdout. A stdio transport's own
    write is an allowance of the test that calls this.
    """
    out = []
    for name in files:
        tree = _tree(root, name)
        aliases = _aliases(tree)
        for node in _walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if getattr(node.func, "id", None) == "print":
                target = next((k.value for k in node.keywords if k.arg == "file"), None)
                if target is not None and getattr(target, "value", 0) is not None:
                    if _dotted(target, aliases) not in _STDOUT:
                        continue
            elif _dotted(node.func, aliases) == "os.write":
                if not (node.args and _is_stdout_descriptor(node.args[0], aliases)):
                    continue
            elif _dotted(node.func, aliases) not in _STDOUT_WRITES:
                continue
            out.append((name, node.lineno))
    return [f"{name}:{line}" for name, line in sorted(out)]


def _suppressions(tree: ast.Module) -> list[ast.With | ast.AsyncWith]:
    """`with suppress(...):` blocks: an except handler with no body to write a line in."""
    aliases = _aliases(tree)
    return [
        node
        for node in _walk(tree)
        if isinstance(node, (ast.With, ast.AsyncWith))
        and any(
            isinstance(item.context_expr, ast.Call)
            and _dotted(item.context_expr.func, aliases) == "contextlib.suppress"
            for item in node.items
        )
    ]


def silent_excepts(root: Path, files: list[str]) -> list[str]:
    """Handlers that swallow an error with no log line, no raise and no use of the error."""
    out = []
    for name in files:
        tree = _tree(root, name)
        found = [node.lineno for node in _suppressions(tree)]
        for node in _walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            body = [n for n in node.body if not _is_docstring(n)]
            if all(isinstance(n, (ast.Pass, ast.Continue)) or _is_ellipsis(n) for n in body):
                found.append(node.lineno)
        out += [f"{name}:{line}" for line in sorted(found)]
    return out


def entry_functions(root: Path, files: list[str], entry_decorators: frozenset[str]) -> list[str]:
    """Every function that carries an entry decorator. A test asserts this is not empty."""
    out = []
    for name in files:
        for fn in _functions(_tree(root, name)):
            if _decorator_names(fn) & entry_decorators:
                out.append(f"{name}:{fn.lineno} {fn.name}")
    return out


def _level_guard(test: ast.expr) -> bool:
    return any(isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "isEnabledFor" for n in _walk(test))


def _writes(body: list[ast.stmt], calls: set[int]) -> bool:
    """Whether running these statements writes a line when nothing fails.

    A line in an except handler does not count, nor one under an `if` with no line on the other
    side, nor one in a loop that may not run. An `if <logger>.isEnabledFor(...)` guard counts.
    """
    return any(_statement_writes(statement, calls) for statement in body)


def _statement_writes(node: ast.stmt, calls: set[int]) -> bool:
    def said(*parts) -> bool:
        return any(id(n) in calls for part in parts if part is not None for n in _walk(part))

    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return False
    if isinstance(node, ast.If):
        if said(node.test) or (_level_guard(node.test) and _writes(node.body, calls)):
            return True
        return _writes(node.body, calls) and _writes(node.orelse, calls)
    if isinstance(node, (ast.For, ast.AsyncFor)):
        return said(node.iter) or _writes(node.orelse, calls)
    if isinstance(node, ast.While):
        for_ever = isinstance(node.test, ast.Constant) and bool(node.test.value)
        return said(node.test) or _writes(node.body if for_ever else node.orelse, calls)
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return said(*(item.context_expr for item in node.items)) or _writes(node.body, calls)
    if isinstance(node, ast.Try) or type(node).__name__ == "TryStar":
        return any(_writes(part, calls) for part in (node.body, node.orelse, node.finalbody))
    if isinstance(node, ast.Match):
        last = node.cases[-1]
        total = isinstance(last.pattern, ast.MatchAs) and last.pattern.pattern is None and last.guard is None
        return said(node.subject) or (total and all(_writes(case.body, calls) for case in node.cases))
    return said(node)


_CONSTRUCTORS = {"__init__", "__new__", "__init_subclass__", "__post_init__", "__set_name__"}


def _nested_definitions(body: list[ast.stmt]) -> list:
    """The functions and classes a body defines itself, under any statement, and no deeper."""
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    found, todo = [], list(body)
    while todo:
        node = todo.pop()
        if isinstance(node, kinds):
            found.append(node)
        else:
            todo += list(ast.iter_child_nodes(node))
    return found


def writes_each_call(
    node: ast.AST, calls: set[int], defined: dict[str, list] | None = None, *, method: bool = False
) -> bool:
    """Whether a logging wrapper writes a line each time the thing it wraps is called.

    A line written while wrapping, or while being built, does not count. A class is judged by
    `__call__`, `dispatch` and its `on_` methods, else by any method but its constructors. A function
    that returns a function it defines, a `partial` or an instance of a class is judged by that. A
    function that hands back its own argument unchanged writes nothing per call.
    """
    defined = defined or {}
    if isinstance(node, ast.ClassDef):
        methods = [
            n for n in node.body
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name not in _CONSTRUCTORS
        ]  # fmt: skip
        called = [m for m in methods if m.name in ("__call__", "dispatch") or m.name.startswith("on_")]
        return any(writes_each_call(m, calls, defined, method=m.name != "__call__") for m in called or methods)
    own = list(_own_nodes(node.body))
    if any(isinstance(n, (ast.Yield, ast.YieldFrom)) for n in own):  # a context manager: the body is the call
        return _writes(node.body, calls)
    returned = [n.value for n in own if isinstance(n, ast.Return) and n.value is not None]
    nested: dict[str, list] = {}
    for inner in _nested_definitions(node.body):
        nested.setdefault(inner.name, []).append(inner)
    if nested:
        named = {n.id for value in returned for n in _walk(value) if isinstance(n, ast.Name)} & set(nested)
        if named:
            return all(writes_each_call(d, calls, defined) for name in named for d in nested[name])
        return any(writes_each_call(d, calls, defined) for group in nested.values() for d in group)
    for value in returned:
        if isinstance(value, ast.Call):
            word = _last_name(value.func)
            if word == "partial" and value.args:
                targets = defined.get(_last_name(value.args[0]), [])
            else:
                targets = [d for d in defined.get(word, []) if isinstance(d, ast.ClassDef)]
            if targets:
                return all(writes_each_call(d, calls, defined) for d in targets)
    params = {a.arg for a in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
    if not method and returned and all(isinstance(v, ast.Name) and v.id in params for v in returned):
        return False
    return _writes(node.body, calls)


def _is_stub(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """A declaration no call can silently land in: abstract, an overload, or one that only raises."""
    if {"abstractmethod", "overload"} & _decorator_names(fn):
        return True
    body = [n for n in fn.body if not _is_docstring(n)]
    return (
        len(body) == 1
        and isinstance(body[0], ast.Raise)
        and body[0].exc is not None
        and _last_name(getattr(body[0].exc, "func", body[0].exc)) == "NotImplementedError"
    )


def quiet_named(
    root: Path, files: list[str], writers: frozenset[str], wrappers: frozenset[str] = frozenset()
) -> list[str]:
    """The named line writers and wrappers that write no line, or are not in the project.

    Every definition of the name must write, since the reader cannot tell which one a call reaches.
    A writer named with a qualifier, such as `logs.start`, is judged only by the definitions in a
    module or a class of that name, when there is one: another class's `start` is then not its.
    A writer writes on every call that succeeds, a wrapper on every call of what it wraps.
    """
    trees = {name: _tree(root, name) for name in files}
    defined: dict[str, list] = {}
    logged: dict[int, set[int]] = {}
    homes: dict[int, set[str]] = {}
    for file, tree in trees.items():
        calls = {id(c) for c in log_calls(tree, writers)}
        path = Path(file)
        module = path.parent.name if path.stem == "__init__" else path.stem
        for node in _walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                defined.setdefault(node.name, []).append(node)
                logged[id(node)] = calls
                homes.setdefault(id(node), set()).add(module)
            if isinstance(node, ast.ClassDef):
                for inner in node.body:
                    homes.setdefault(id(inner), set()).add(node.name)
    quiet = set()
    for writer in writers:
        *before, name = writer.split(".")
        found = [d for d in defined.get(name, []) if not isinstance(d, ast.ClassDef) and not _is_stub(d)]
        named = [d for d in found if before and before[-1] in homes[id(d)]]
        found = named or found
        if not found or not all(_writes(d.body, logged[id(d)]) for d in found):
            quiet.add(name)
    for name in wrappers:
        found = defined.get(name, [])
        if not found or not all(writes_each_call(d, logged[id(d)], defined) for d in found):
            quiet.add(name)
    return sorted(quiet)


def unlogged_entries(
    root: Path,
    files: list[str],
    entry_decorators: frozenset[str],
    logged_decorators: frozenset[str] = frozenset(),
    *,
    line_writers: frozenset[str] = frozenset(),
) -> list[str]:
    """Entry points, such as tools, with no line of their own and no decorator that logs for them.

    The line must be written when the entry succeeds: see `_writes`.
    """
    out = []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        for fn in _functions(tree):
            names = _decorator_names(fn)
            if not names & entry_decorators or names & logged_decorators:
                continue
            if not _writes(fn.body, calls):
                out.append(f"{name}:{fn.lineno} {fn.name}")
    return out


def _outside_handlers(body: list[ast.stmt]):
    """Every node of a body, leaving out except handlers and nested definitions."""
    nested = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler)
    todo = [n for n in body if not isinstance(n, nested)]
    while todo:
        node = todo.pop()
        yield node
        todo += [c for c in ast.iter_child_nodes(node) if not isinstance(c, nested)]


def _reaches_a_line(tree: ast.Module, body: list[ast.stmt], calls: set[int]) -> bool:
    """Whether running the body writes a line, itself or through a function of its file, however far.

    A call counts by name, or as `self.name`, and only where `_writes` would count a log call in its
    place: a helper called on one side of an `if`, in a loop or in an except handler proves nothing.
    """
    functions: dict[str, list] = {}
    for fn in _functions(tree):
        functions.setdefault(fn.name, []).append(fn)
    made: dict[str, set[int]] = {}
    for node in _walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None)
            if isinstance(node.func, ast.Attribute) and getattr(node.func.value, "id", None) in ("self", "cls"):
                name = node.func.attr
            made.setdefault(name, set()).add(id(node))
    said, writing, grew = set(calls), set(), True
    while grew:
        grew = False
        for name, defined in functions.items():
            if name not in writing and any(_writes(fn.body, said) for fn in defined):
                writing.add(name)
                said |= made.get(name, set())
                grew = True
    return _writes(body, said)


def _main_guards(tree: ast.Module) -> list[ast.If]:
    return [
        node
        for node in tree.body
        if isinstance(node, ast.If)
        and any(
            isinstance(part, ast.Compare)
            and {"__name__", "__main__"}
            <= {getattr(side, "id", getattr(side, "value", None)) for side in (part.left, *part.comparators)}
            for part in _walk(node.test)
        )
    ]


def main_programs(root: Path, files: list[str]) -> list[str]:
    """Every `__main__` guard. A test of a project with programs asserts this is not empty."""
    return [f"{name}:{guard.lineno} __main__" for name in files for guard in _main_guards(_tree(root, name))]


def _manifest_scripts(root: Path) -> list[str]:
    """The commands that `pyproject.toml`, `setup.cfg` or `setup.py` installs, from the nearest folder
    that holds one, up to the repository's root."""
    root = Path(root).resolve()
    top = next((p for p in (root, *root.parents) if (p / ".git").exists()), root)
    for folder in (p for p in (root, *root.parents) if p.is_relative_to(top)):
        out, held = [], False
        for name in ("pyproject.toml", "setup.cfg", "setup.py"):
            if not (folder / name).is_file():
                continue
            held, section = True, ""
            for number, line in enumerate((folder / name).read_text(encoding="utf-8").splitlines(), 1):
                line = re.sub(r"(?:^|\s)#.*", "", line).strip()
                if name != "pyproject.toml":
                    script = re.search(r"\b(?:console|gui)_scripts\b|\bscripts\s*=", line)
                elif line.startswith("["):  # a table of scripts with none in it installs nothing
                    section, script = re.sub(r"[\s\"'\[\]]", "", line), None
                else:
                    key = re.sub(r"[\s\"']", "", line.partition("=")[0]) if "=" in line else ""
                    script = key and _SCRIPT_KEY.match(f"{section}.{key}".strip("."))
                if script:
                    out.append(f"{name}:{number} script")
        if held:
            return out
    return []


def registered_entries(root: Path, files: list[str]) -> list[str]:
    """Every way into the package from outside but a `__main__` guard, which `main_programs` finds.

    That is a command its manifest installs, a `__main__.py`, a server or command line app of a known
    library that it builds, and a function it registers with one, such as `@server.tool()`. A library
    has none of them. An app built by a library that is not in `_APPS`, or by a name the reader cannot
    resolve, is seen only by what it registers.
    """
    out = _manifest_scripts(root)
    for name in files:
        tree = _tree(root, name)
        aliases = _aliases(tree)
        if Path(name).name == "__main__.py":
            out.append(f"{name}:1 __main__.py")
        for fn in _functions(tree):
            for decorator in fn.decorator_list:
                node = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(node, ast.Attribute) and node.attr in _REGISTERS:
                    out.append(f"{name}:{fn.lineno} {fn.name}")
        for node in _walk(tree):
            if not isinstance(node, ast.Call):
                continue
            added = isinstance(node.func, ast.Attribute) and node.func.attr in _REGISTER_CALLS
            if added or _APPS.fullmatch(_dotted(node.func, aliases)):
                out.append(f"{name}:{node.lineno} {_last_name(node.func)}")
    return out


def unlogged_mains(root: Path, files: list[str], *, line_writers: frozenset[str] = frozenset()) -> list[str]:
    """Programs that write no line: not in the guard, nor in a function of the file that it reaches."""
    out = []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        out += [
            f"{name}:{guard.lineno} __main__"
            for guard in _main_guards(tree)
            if not _reaches_a_line(tree, guard.body, calls)
        ]
    return out


def _handler_methods(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """The `do_GET`, `do_POST` and like methods of every class."""
    return [
        fn
        for cls in _walk(tree)
        if isinstance(cls, ast.ClassDef)
        for fn in cls.body
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and re.fullmatch(r"do_[A-Z]+", fn.name)
    ]


def http_handlers(root: Path, files: list[str]) -> list[str]:
    """Every HTTP handler method. A test of a project with such a server asserts this is not empty."""
    return [f"{name}:{fn.lineno} {fn.name}" for name in files for fn in _handler_methods(_tree(root, name))]


def unlogged_http_handlers(
    root: Path,
    files: list[str],
    logged_decorators: frozenset[str] = frozenset(),
    *,
    line_writers: frozenset[str] = frozenset(),
) -> list[str]:
    """HTTP handler methods that write no line, themselves or through a function of their file."""
    out = []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        out += [
            f"{name}:{fn.lineno} {fn.name}"
            for fn in _handler_methods(tree)
            if not _decorator_names(fn) & logged_decorators and not _reaches_a_line(tree, fn.body, calls)
        ]
    return out


def _last_name(node: ast.AST) -> str:
    return getattr(node, "attr", None) or getattr(node, "id", None) or ""


def _registrations(root: Path, files: list[str], registrars: frozenset[str], logged_wrappers: frozenset[str]):
    """(label, wrapped, tree, function) for each thing a call of a registrar publishes.

    `function` is None, and the label names the call, where the argument is no function of the
    project: a name got at run time, or one defined elsewhere.
    """
    trees = {name: _tree(root, name) for name in files}
    defined: dict[str, list] = {}
    for name, tree in trees.items():
        for fn in _functions(tree):
            defined.setdefault(fn.name, []).append((name, tree, fn))

    def targets(node: ast.expr, wrapped: bool):
        if isinstance(node, ast.Call):
            wrapped = wrapped or _last_name(node.func) in logged_wrappers
            found = [t for arg in node.args for t in targets(arg, wrapped)]
            return found or ([("", wrapped)] if wrapped else [])
        word = _last_name(node)
        return [(word, wrapped)] if word else []

    for name, tree in trees.items():
        for call in _walk(tree):
            if not (isinstance(call, ast.Call) and _last_name(call.func) in registrars):
                continue
            named = [k.value for k in call.keywords if k.arg in ("fn", "func", "handler", "callback", "endpoint")]
            found = [t for arg in [*call.args, *named] for t in targets(arg, False)]
            known = [(word, wrapped) for word, wrapped in found if word in defined]
            if not known:
                wrapped = any(flag for _, flag in found)
                yield f"{name}:{call.lineno} {_last_name(call.func)}(?)", wrapped, tree, None
            for word, wrapped in known:
                here = [d for d in defined[word] if d[0] == name] or defined[word]
                for where, holder, fn in here:
                    yield f"{where}:{fn.lineno} {fn.name}", wrapped, holder, fn


def registered_functions(root: Path, files: list[str], registrars: frozenset[str]) -> list[str]:
    """Every function, or unresolved registration, that a call of a registrar publishes."""
    return sorted({label for label, *_ in _registrations(root, files, registrars, frozenset())})


def unlogged_registered(
    root: Path,
    files: list[str],
    registrars: frozenset[str],
    logged_wrappers: frozenset[str] = frozenset(),
    *,
    line_writers: frozenset[str] = frozenset(),
) -> list[str]:
    """Functions registered by a call, such as `add_tool(wrapper(fn))`, that write no line.

    `registrars` names the registering calls. A registration that passes through a wrapper named
    in `logged_wrappers` is logged by it: a test still holds that wrapper to writing its line. A
    registration of something the reader cannot resolve is reported at the call, unless wrapped.
    """
    out = set()
    for label, wrapped, tree, fn in _registrations(root, files, registrars, logged_wrappers):
        if wrapped or (fn is not None and _writes(fn.body, {id(c) for c in log_calls(tree, line_writers)})):
            continue
        out.add(label)
    return sorted(out)


def _unconditional_installs(tree: ast.Module, install: str, wrapper: str) -> list[ast.Call]:
    """Calls of `install` that are statements of the module's own body: under no `if`, `try` or `def`."""
    found = []
    for node in tree.body:
        if not (isinstance(node, (ast.Expr, ast.Assign)) and isinstance(node.value, ast.Call)):
            continue
        call = node.value
        spelled = _dotted(call.func, {})
        if spelled != install and not spelled.endswith("." + install):
            continue
        args = [*call.args, *(k.value for k in call.keywords)]
        if wrapper and not any(_last_name(n) == wrapper for arg in args for n in _walk(arg)):
            continue
        found.append(call)
    return found


def install_names_wrapper(
    root: Path, files: list[str], install: str, wrapper: str, wrappers: frozenset[str]
) -> bool:
    """Whether the installing call is tied to a named logging wrapper.

    The argument is one, the installing function is one, or a project function of that name refers to one.
    """
    called = install.split(".")[-1]
    if {wrapper, called} & wrappers:
        return True
    return any(
        fn.name == called and any(_last_name(n) in wrappers for n in _walk(fn))
        for name in files
        for fn in _functions(_tree(root, name))
    )


def _module_file(module: str, level: int, here: str, files: list[str]) -> str | None:
    """The project file a module name stands for, or None when none or more than one does."""
    parts = module.split(".") if module else []
    if level:
        parts = [*Path(here).parts[: len(Path(here).parts) - level], *parts]
    if not parts:
        return None
    path = "/".join(parts)
    for wanted in (f"{path}.py", f"{path}/__init__.py"):
        found = [f for f in files if f == wanted] or ([] if level else [f for f in files if f.endswith("/" + wanted)])
        if len(found) == 1:
            return found[0]
    return None


def _origins(trees: dict[str, ast.Module]):
    """A function (file, node) -> the (file, name) an instance comes from, followed through imports."""
    files = list(trees)
    names: dict[str, dict] = {}
    modules: dict[str, dict] = {}
    for here, tree in trees.items():
        names[here], modules[here] = {}, {}
        for node in _walk(tree):
            if isinstance(node, ast.ImportFrom):
                base = node.module or ""
                for a in node.names:
                    local = a.asname or a.name
                    as_module = _module_file(f"{base}.{a.name}".lstrip("."), node.level, here, files)
                    if as_module:
                        modules[here][local] = as_module
                    else:
                        holder = _module_file(base, node.level, here, files) or f"<{base}>"
                        names[here][local] = (holder, a.name)
            elif isinstance(node, ast.Import):
                for a in node.names:
                    if found := _module_file(a.name, 0, here, files):
                        modules[here][a.asname or a.name] = found

    def follow(here: str, name: str) -> tuple[str, str]:
        seen = set()
        while name in names.get(here, {}) and (here, name) not in seen:
            seen.add((here, name))
            here, name = names[here][name]
        return here, name

    def origin(here: str, node: ast.AST) -> tuple[str, str]:
        if isinstance(node, ast.Attribute) and (holder := modules[here].get(_dotted(node.value, {}))):
            return follow(holder, node.attr)
        return follow(here, _last_name(node))

    return origin


def covered_by_install(
    root: Path, files: list[str], entry_decorators: frozenset[str], install: str, wrapper: str = ""
) -> list[str]:
    """The entries a wrapper installed by a call logs for, while the install is unconditional.

    `install` is the installing call, such as `add_middleware` or `call_log.install`, and `wrapper`
    a name among its arguments, such as the middleware's class. The covered entries are those
    decorated `@<instance>.<entry decorator>` for the instance the call names: the one it is
    called on, or its first argument. An install under an `if` covers nothing.

    An instance belongs to its file: a same-named one of another file is covered only when an import
    ties the two.
    """
    trees = {name: _tree(root, name) for name in files}
    origin = _origins(trees)
    instances = set()
    for name, tree in trees.items():
        for call in _unconditional_installs(tree, install, wrapper):
            owner = call.func.value if isinstance(call.func, ast.Attribute) else None
            instances |= {origin(name, n) for n in (owner, *call.args[:1]) if n is not None and _last_name(n)}
    out = []
    for name, tree in trees.items():
        for fn in _functions(tree):
            for decorator in fn.decorator_list:
                node = decorator.func if isinstance(decorator, ast.Call) else decorator
                if isinstance(node, ast.Attribute) and node.attr in entry_decorators:
                    if _last_name(node.value) and origin(name, node.value) in instances:
                        out.append(f"{name}:{fn.lineno} {fn.name}")
                        break
    return out


# A call of one of these says something about an error, and does not hand the error on.
_ASKS_ABOUT = {"isinstance", "issubclass", "type", "hasattr", "getattr", "bool", "len"}


def _holds(node: ast.AST | None, error: str) -> bool:
    """Whether a returned value carries the error itself, `str(error)` or `repr(error)`.

    A value derived from it, such as `error.errno == 2`, does not.
    """
    if isinstance(node, ast.Name):
        return node.id == error
    if isinstance(node, ast.Call):
        if getattr(node.func, "id", None) in _ASKS_ABOUT:
            return False
        inner = [*node.args, *(k.value for k in node.keywords)]
    elif isinstance(node, ast.JoinedStr):
        inner = [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
    elif isinstance(node, ast.Dict):
        inner = node.values
    elif isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        inner = node.elts
    elif isinstance(node, ast.BinOp):
        inner = [node.left, node.right]
    elif isinstance(node, ast.IfExp):
        inner = [node.body, node.orelse]
    elif isinstance(node, ast.Starred):
        inner = [node.value]
    else:
        return False
    return any(_holds(n, error) for n in inner)


def _bound_names(fn) -> dict[str, list]:
    """What a function binds itself, by parameter or local: each name with the functions it defines
    under it, or with none when anything else binds it too.
    """
    args = fn.args
    given = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    other = {a.arg for a in given if a}
    declared: set[str] = set()
    for node in _own_nodes(fn.body):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            other.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            other |= {alias.asname or alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            other.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            declared |= set(node.names)
    bound: dict[str, list] = {}
    for made in _nested_definitions(fn.body):
        if isinstance(made, ast.ClassDef):
            other.add(made.name)
        else:
            bound.setdefault(made.name, []).append(made)
    bound.update({name: [] for name in other})
    return {name: defined for name, defined in bound.items() if name not in declared}


def _calls_of_line_helpers(tree: ast.Module, calls: set[int]) -> set[int]:
    """The calls that reach a helper with a log call in its own body, one step deep.

    `name(...)` reaches what the name stands for where the call is: the functions an enclosing
    function defines under it, else those of the module. A parameter or another local of that name
    reaches none. `self.name(...)` and `cls.name(...)` reach the methods of the class the call stands
    in. Every definition reached must hold a log call.
    """
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef)

    def writes(fn) -> bool:
        return any(id(n) in calls for n in _own_nodes(fn.body))

    def writers(defined) -> set[str]:
        said: dict[str, bool] = {}
        for fn in defined:
            said[fn.name] = said.get(fn.name, True) and writes(fn)
        return {name for name, written in said.items() if written}

    plain = writers([n for n in _nested_definitions(tree.body) if isinstance(n, kinds)])
    found = set()
    todo: list[tuple[ast.AST, list[dict[str, list]]]] = [(tree, [])]
    while todo:
        node, scopes = todo.pop()
        if isinstance(node, kinds):
            scopes = [*scopes, _bound_names(node)]
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            name = node.func.id
            local = next((bound[name] for bound in reversed(scopes) if name in bound), None)
            if name in plain if local is None else local and all(map(writes, local)):
                found.add(id(node))
        todo += [(child, scopes) for child in ast.iter_child_nodes(node)]
    for made in (n for n in _walk(tree) if isinstance(n, ast.ClassDef)):
        own = writers([n for n in _nested_definitions(made.body) if isinstance(n, kinds)])
        inside: list[ast.AST] = list(made.body)
        while inside:
            node = inside.pop()
            if isinstance(node, ast.ClassDef):
                continue  # its `self` is another object: it answers for its own calls
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and getattr(node.func.value, "id", None) in ("self", "cls")
                and node.func.attr in own
            ):
                found.add(id(node))
            inside += list(ast.iter_child_nodes(node))
    return found


def unlogged_handlers(root: Path, files: list[str], *, line_writers: frozenset[str] = frozenset()) -> list[str]:
    """Except handlers, and `with suppress(...)` blocks, that can swallow an error without a line.

    A handler passes with a log call, with a call of a function of its module or a method of its
    class whose own body has one, with a `raise` as one of its own statements, or when each
    `return` in it carries the caught error. A raise on one branch only does not pass. A helper is
    followed one step and no further.
    """
    out = []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        owner = {id(n): fn.name for fn in _functions(tree) for n in _own_nodes(fn.body)}
        found = list(_suppressions(tree))
        helped = _calls_of_line_helpers(tree, calls)
        for node in _walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            inner = list(_own_nodes(node.body))
            if any(id(n) in calls or id(n) in helped for n in inner) or any(isinstance(n, ast.Raise) for n in node.body):
                continue
            returns = [n for n in inner if isinstance(n, ast.Return)]
            if node.name and returns and all(_holds(n.value, node.name) for n in returns):
                continue
            found.append(node)
        out += [f"{name}:{n.lineno} {owner.get(id(n), '<module>')}" for n in sorted(found, key=lambda n: n.lineno)]
    return out


def _makes(value, aliases: dict[str, str], types: set[str], factories: set[str]) -> bool:
    """Whether a value is a call of one of these types, or of a function of the file that returns one."""
    if not isinstance(value, ast.Call):
        return False
    if _dotted(value.func, aliases) == "contextlib.closing" and value.args:
        return _makes(value.args[0], aliases, types, factories)
    return _dotted(value.func, aliases) in types or _last_name(value.func) in factories


def _factories(tree: ast.Module, aliases: dict[str, str], types: set[str]) -> set[str]:
    """The functions of a file that return one of these: by annotation, or by what they return."""
    found = set()
    for fn in _functions(tree):
        inner = list(_own_nodes(fn.body))
        bound = _bound_clients(inner, aliases, types)
        if (fn.returns is not None and _dotted(fn.returns, aliases) in types) or any(
            isinstance(n, ast.Return) and (_makes(n.value, aliases, types, set()) or _last_name(n.value) in bound)
            for n in inner
        ):
            found.add(fn.name)
    return found


def _bound_clients(
    nodes, aliases: dict[str, str], types: set[str] = _HTTP_CLIENTS, factories: frozenset[str] = frozenset()
) -> set[str]:
    """The names these nodes bind to one of these types: by a constructor, a `with` or an annotation."""

    def makes(value) -> bool:
        return _makes(value, aliases, types, factories)

    targets = []
    for node in nodes:
        if isinstance(node, ast.Assign) and makes(node.value):
            targets += node.targets
        elif isinstance(node, ast.AnnAssign):
            if makes(node.value) or _dotted(node.annotation, aliases) in types:
                targets.append(node.target)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            targets += [i.optional_vars for i in node.items if i.optional_vars and makes(i.context_expr)]
        elif isinstance(node, ast.arg) and node.annotation is not None:
            if _dotted(node.annotation, aliases) in types:
                targets.append(ast.Name(id=node.arg))
    return {getattr(t, "id", None) or getattr(t, "attr", None) for t in targets} - {None}


def _is_dict_type(node: ast.expr | None) -> bool:
    """`dict`, `Dict[...]`, or a union of those with each other or with `None`."""
    if isinstance(node, ast.BinOp):
        sides = (node.left, node.right)
        return any(map(_is_dict_type, sides)) and all(
            _is_dict_type(side) or (isinstance(side, ast.Constant) and side.value is None) for side in sides
        )
    if isinstance(node, ast.Subscript):
        node = node.value
    return node is not None and _last_name(node) in ("dict", "Dict")


def _is_dict_value(node: ast.expr | None) -> bool:
    return isinstance(node, (ast.Dict, ast.DictComp)) or (
        isinstance(node, ast.Call) and getattr(node.func, "id", None) == "dict"
    )


def _place(node: ast.expr, in_class: bool = False) -> tuple[bool, str]:
    """(an attribute, its name). A name bound in a class body is read as an attribute."""
    return in_class or isinstance(node, ast.Attribute), _last_name(node)


def _dicts(tree: ast.Module) -> set[tuple[bool, str]]:
    """The places a module binds to a dict and to nothing else but `None`."""
    in_class = {id(s) for c in _walk(tree) if isinstance(c, ast.ClassDef) for s in c.body}
    held, other, judged = set(), set(), set()
    for node in _walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            noted = getattr(node, "annotation", None)
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                judged.add(id(target))
                place = _place(target, id(node) in in_class)
                if _is_dict_value(node.value) or _is_dict_type(noted):
                    held.add(place)
                elif node.value is not None and not (
                    isinstance(node.value, ast.Constant) and node.value.value is None
                ):
                    other.add(place)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            other |= {(False, alias.asname or alias.name.split(".")[0]) for alias in node.names}
        elif isinstance(node, ast.arg):
            (held if _is_dict_type(node.annotation) else other).add((False, node.arg))
        elif isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Store):
            if id(node) not in judged:  # ast.walk reaches an assignment before its targets
                other.add(_place(node))
    return held - other


def _words(name: str) -> list[str]:
    return name.lower().strip("_").split("_")


def _browser_request(node: ast.AST) -> bool:
    """`<context>.request`, the request side of a browser context or page."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "request"
        and bool(_BROWSER_WORDS & set(_words(_last_name(node.value))))
    )


def _leaves_the_process(call: ast.Call, aliases: dict[str, str], clients: set[str], others: dict) -> bool:
    """`others` holds, for openers and for connections, (the bound names, the factory functions), and the dicts."""
    if _dotted(call.func, aliases) in _OUTSIDE_CALLS:
        return True
    if not isinstance(call.func, ast.Attribute):
        return False
    method, owner = call.func.attr, call.func.value
    word = _last_name(owner)
    if method in ("connect", "connect_ex"):
        bound, factories = others["connect"]
        if _makes(owner, aliases, _SOCKETS, factories) or word in bound:
            return True
    if method in ("create_connection", "create_unix_connection"):  # an event loop's own
        maker = _last_name(owner.func) if isinstance(owner, ast.Call) else word
        if "loop" in _words(maker):
            return True
    if method == "open":
        bound, factories = others["open"]
        return _makes(owner, aliases, _OPENERS, factories) or word in bound or _words(word)[-1] == "opener"
    if method == "request":
        bound, factories = others["request"]
        if _makes(owner, aliases, _CONNECTIONS, factories) or word in bound:
            return True
    if method == "call_tool":
        return _words(word)[-1] in ("session", "client") or word in clients
    if method in _BROWSER_METHODS and (_browser_request(owner) or word.lower().endswith("request_context")):
        return True
    if method not in _HTTP_METHODS:
        return False
    if isinstance(owner, ast.Call):  # httpx.Client().get(...)
        if _dotted(owner.func, aliases) in _HTTP_CLIENTS:
            return True
        owner = owner.func
    dotted = _dotted(owner, aliases)
    if dotted in ("httpx", "requests"):
        return True
    if dotted == "request.session" or dotted.endswith(".request.session"):  # a web session, a dict
        return False
    word = _last_name(owner)
    if word in clients:
        return True
    if method == "get" and isinstance(owner, (ast.Name, ast.Attribute)) and _place(owner) in others["dicts"]:
        return False  # a plain dict read
    words = _words(word)
    return "_".join(words) in _HTTP_OWNERS or words[-1] == "client" or "http" in words


def unlogged_outside_calls(
    root: Path,
    files: list[str],
    logged_decorators: frozenset[str] = frozenset(),
    *,
    line_writers: frozenset[str] = frozenset(),
) -> list[str]:
    """Functions that run a program or open a connection and write no line about it.

    Calls at module level count too: they are reported once, at the first one, as `<module>`,
    when no statement of the module's own body writes a line.

    A wrapper that logs each call does not say what the call reached, so no decorator exempts a
    function here. `logged_decorators` is still taken, so an older caller keeps working.
    """
    out = []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        aliases = _aliases(tree)
        # A module-level name and a `self.x` hold for the whole module, a local name for its function.
        kept = [node for node, target, _ in _assignments(tree) if isinstance(target, ast.Attribute)]
        shared = [*_own_nodes(tree.body), *kept]
        everywhere = _bound_clients(shared, aliases)
        made = {}
        for method, types in (("open", _OPENERS), ("request", _CONNECTIONS), ("connect", _SOCKETS)):
            factories = _factories(tree, aliases, types)
            made[method] = (types, factories, _bound_clients(shared, aliases, types, factories))
        dicts = _dicts(tree)
        for fn in _functions(tree):
            inner = list(_own_nodes(fn.body))
            if any(id(n) in calls for n in inner):
                continue
            args = [*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs]
            clients = everywhere | _bound_clients([*args, *inner], aliases)
            clients |= {
                t.id
                for n in inner
                if isinstance(n, ast.Assign) and _browser_request(n.value)
                for t in n.targets
                if isinstance(t, ast.Name)
            }
            others = {
                method: (bound | _bound_clients([*args, *inner], aliases, types, factories), factories)
                for method, (types, factories, bound) in made.items()
            }
            others["dicts"] = dicts
            if any(isinstance(n, ast.Call) and _leaves_the_process(n, aliases, clients, others) for n in inner):
                out.append(f"{name}:{fn.lineno} {fn.name}")
        top = list(_own_nodes(tree.body))
        if not any(id(n) in calls for n in top):
            held = {method: (bound, factories) for method, (_, factories, bound) in made.items()}
            held["dicts"] = dicts
            lines = [
                n.lineno for n in top
                if isinstance(n, ast.Call) and _leaves_the_process(n, aliases, everywhere, held)
            ]  # fmt: skip
            if lines:
                out.append(f"{name}:{min(lines)} <module>")
    return out


def _assignments(tree: ast.Module):
    """(node, target, value) for every assignment."""
    for node in _walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                yield node, target, node.value


def disable_calls(root: Path, files: list[str]) -> list[str]:
    """Every way the code turns logging off above or beside the switch.

    A `logging.disable(` call, anything assigned to `manager.disable`, and a true constant assigned
    to the `disabled` of a logger.
    """
    out = []
    for name in files:
        tree = _tree(root, name)
        aliases, known = _aliases(tree), logger_names(tree)

        def is_logger(node) -> bool:
            word = getattr(node, "id", None) or getattr(node, "attr", None) or ""
            last = word.lower().split("_")[-1]
            return _is_get_logger(node) or word in known or last in {"log", "logger"}

        found = [
            node.lineno
            for node in _walk(tree)
            if isinstance(node, ast.Call) and _dotted(node.func, aliases) == "logging.disable"
        ]
        for node, target, value in _assignments(tree):
            if not isinstance(target, ast.Attribute):
                continue
            owner = target.value
            if target.attr == "disable" and (getattr(owner, "attr", None) or getattr(owner, "id", None)) == "manager":
                found.append(node.lineno)
            elif target.attr == "disabled" and getattr(value, "value", None) and is_logger(owner):
                found.append(node.lineno)
        out += [f"{name}:{line}" for line in sorted(found)]
    return out


_ITEM_SETTERS = {"setattr", "__setattr__", "setitem", "__setitem__"}


def _stores(target, value):
    """(place, value) for each single place an assignment writes. The value is None where the source
    does not pair one with that place."""
    if not isinstance(target, (ast.Tuple, ast.List)):
        yield target, value
        return
    paired = (
        isinstance(value, (ast.Tuple, ast.List))
        and len(value.elts) == len(target.elts)
        and not any(isinstance(inner, ast.Starred) for inner in (*target.elts, *value.elts))
    )
    for index, inner in enumerate(target.elts):
        yield from _stores(inner, value.elts[index] if paired else None)


def _truth(value) -> bool | None:
    """What the source alone says of a value: True, False, or None when only a run can tell."""
    if isinstance(value, ast.Constant):
        return bool(value.value)
    if isinstance(value, ast.UnaryOp) and isinstance(value.op, ast.Not):
        inner = _truth(value.operand)
        return None if inner is None else not inner
    return None


def _writes_of(tree: ast.Module, word: str):
    """(line, value) for every write of the attribute or the table key `word`: an assignment, plain,
    annotated, augmented or one of several targets, to `<x>.word` or `<x>["word"]`, a call of `setattr`,
    `__setattr__`, `setitem` or `__setitem__` that names it, alone or after a dot, a keyword `word=` of
    any call, and a key of a table written in the source. The value is None where none is paired.

    Not seen: a `for` or `with` target, `exec`, a name built at run time, a helper of another package."""

    def names(place) -> bool:
        if isinstance(place, ast.Attribute):
            return place.attr == word
        return isinstance(place, ast.Subscript) and getattr(place.slice, "value", None) == word

    for node, target, value in _assignments(tree):
        for place, given in _stores(target, value):
            if names(place):
                yield node.lineno, given
    for node in _walk(tree):
        if isinstance(node, ast.AugAssign) and names(node.target):
            yield node.lineno, None
        elif isinstance(node, ast.Dict):
            for key, given in zip(node.keys, node.values):
                if getattr(key, "value", None) == word:
                    yield key.lineno, given
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == word:
                    yield node.lineno, keyword.value
            if (getattr(node.func, "attr", None) or getattr(node.func, "id", None)) not in _ITEM_SETTERS:
                continue
            texts = [getattr(arg, "value", None) for arg in node.args]
            for index, text in enumerate(texts[:-1]):
                if isinstance(text, str) and (text == word or text.endswith("." + word)):
                    yield node.lineno, node.args[index + 1]


def raw_report_off(root: Path, files: list[str]) -> list[str]:
    """Every write of `raiseExceptions` that the source does not show to be true: the product's guard
    against logging's own report of a line that no handler could write. A fit that finds one holds it
    with the setup check. A value only a run can tell counts, since it may be false. The forms read,
    and the ones not seen, are those of `_writes_of`."""
    out = []
    for name in files:
        found = {line for line, value in _writes_of(_tree(root, name), "raiseExceptions") if _truth(value) is not True}
        out += [f"{name}:{line}" for line in sorted(found)]
    return out


def propagate_off(root: Path, files: list[str]) -> list[str]:
    """Every `<x>.propagate =` a false constant, by assignment or `setattr`: that logger's lines no
    longer reach the process's handlers."""

    def off(value) -> bool:
        return isinstance(value, ast.Constant) and not value.value

    out = []
    for name in files:
        tree = _tree(root, name)
        found = [
            node.lineno
            for node, target, value in _assignments(tree)
            if isinstance(target, ast.Attribute) and target.attr == "propagate" and off(value)
        ]
        found += [
            node.lineno
            for node in _walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", None) == "setattr"
            and len(node.args) == 3
            and getattr(node.args[1], "value", None) == "propagate"
            and off(node.args[2])
        ]
        out += [f"{name}:{line}" for line in sorted(found)]
    return out


def _is_docstring(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and isinstance(getattr(node.value, "value", None), str)


def _is_ellipsis(node: ast.stmt) -> bool:
    return isinstance(node, ast.Expr) and getattr(node.value, "value", None) is Ellipsis


def _string_constants(tree: ast.Module) -> dict[str, str]:
    """The module-level names bound to a string written in the source."""
    return {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, (ast.Assign, ast.AnnAssign))
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name)
    }


def _literal_parts(node: ast.AST, constants: dict[str, str]) -> str:
    """What the source spells out of a logger's name: constants, f-string text and each side of a `+`."""
    if isinstance(node, ast.Constant):
        return str(node.value)
    if isinstance(node, ast.Name):
        return constants.get(node.id, "")
    if isinstance(node, ast.FormattedValue):
        return _literal_parts(node.value, constants)
    if isinstance(node, ast.JoinedStr):
        return "".join(_literal_parts(part, constants) for part in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _literal_parts(node.left, constants) + _literal_parts(node.right, constants)
    return ""


def _child_logger(node: ast.AST, name: str, constants: dict[str, str]) -> bool:
    """A `getLogger` call that names a logger below the package: a dotted name, or a module's own."""
    if not (_is_get_logger(node) and node.args):
        return False
    given = node.args[0]
    if getattr(given, "id", None) == "__name__":
        return Path(name).name != "__init__.py"
    return "." in _literal_parts(given, constants)


def _handler_calls(tree: ast.Module, name: str, aliases: dict[str, str]) -> list[tuple[int, bool]]:
    """(line, on the root logger) for the first `addHandler` on the root or package logger in each scope.

    The receiver is a logger: bound to `getLogger`, a call of it, `logging.root`, or named as one.
    A null handler configures nothing. A function that also calls a setup is already counted.
    """
    bound: dict[str, list] = {}
    for _, target, value in _assignments(tree):
        if _is_get_logger(value):
            bound.setdefault(_last_name(target), []).append(value)
    constants = _string_constants(tree)
    owner = {id(n): id(fn) for fn in _functions(tree) for n in _own_nodes(fn.body)}
    calls = [n for n in _walk(tree) if isinstance(n, ast.Call)]
    set_up = {owner.get(id(n)) for n in calls if _dotted(n.func, aliases) in SETUP_CALLS}
    first: dict = {}
    for call in calls:
        if not (isinstance(call.func, ast.Attribute) and call.func.attr == "addHandler"):
            continue
        if call.args and isinstance(call.args[0], ast.Call) and _last_name(call.args[0].func) == "NullHandler":
            continue
        logger = call.func.value
        made = [logger] if _is_get_logger(logger) else bound.get(_last_name(logger), [])
        words = _words(_last_name(logger))
        if not made and words[-1] not in ("log", "logger") and _dotted(logger, aliases) != "logging.root":
            continue
        if made and all(_child_logger(value, name, constants) for value in made):
            continue
        scope = owner.get(id(call))
        if scope in set_up:
            continue
        on_root = not made or any(  # a logger the file does not bind could be the root
            not value.args or getattr(value.args[0], "value", 0) in ("", None, "root") for value in made
        )
        line, was = first.get(scope, (call.lineno, False))
        first[scope] = (min(call.lineno, line), was or on_root)
    return list(first.values())


def setups(root: Path, files: list[str]) -> list[str]:
    """Every call that configures logging for the process: `basicConfig`, `dictConfig`, `fileConfig`."""
    out = []
    for name in files:
        tree = _tree(root, name)
        aliases = _aliases(tree)
        found = [
            node.lineno
            for node in _walk(tree)
            if isinstance(node, ast.Call) and _dotted(node.func, aliases) in SETUP_CALLS
        ]
        out += [f"{name}:{line}" for line in sorted(found)]
    return out


def handler_setups(root: Path, files: list[str]) -> list[str]:
    """Every scope that puts a handler on the root or package logger itself."""
    out = []
    for name in files:
        tree = _tree(root, name)
        out += [f"{name}:{line}" for line, _ in sorted(_handler_calls(tree, name, _aliases(tree)))]
    return out


def _reference_switch_setups(root: Path, files: list[str]) -> set[str]:
    """The `basicConfig` of the reference switch: in the `start` method of a class named `Switch`."""
    out = set()
    for name in files:
        tree = _tree(root, name)
        aliases = _aliases(tree)
        for cls in _walk(tree):
            if not (isinstance(cls, ast.ClassDef) and cls.name == "Switch"):
                continue
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef) and fn.name == "start":
                    out |= {
                        f"{name}:{n.lineno}"
                        for n in _walk(fn)
                        if isinstance(n, ast.Call) and _dotted(n.func, aliases) == "logging.basicConfig"
                    }
    return out


def program_setups(root: Path, files: list[str]) -> list[str]:
    """`setups` and `handler_setups` together, the places a program sets logging up.

    A reference switch beside a handler on a package logger is one program's setup, so its
    `basicConfig` is then left out. Beside a handler on the root logger it still counts.
    """
    on_root = []
    for name in files:
        tree = _tree(root, name)
        on_root += [rooted for _, rooted in _handler_calls(tree, name, _aliases(tree))]
    calls = setups(root, files)
    if on_root and not any(on_root):
        switch = _reference_switch_setups(root, files)
        calls = [item for item in calls if item not in switch]
    return sorted([*calls, *handler_setups(root, files)], key=lambda x: (x.rsplit(":", 1)[0], int(x.rsplit(":", 1)[1])))


def _joined(node: ast.AST) -> tuple[str, ast.expr, str] | None:
    """(literal head, the variable part, literal tail) of an f-string or a `+` that builds a name."""

    def text(part) -> str:
        return part.value if isinstance(part, ast.Constant) and isinstance(part.value, str) else ""

    if isinstance(node, ast.JoinedStr):
        holes = [part.value for part in node.values if isinstance(part, ast.FormattedValue)]
        if len(holes) != 1:
            return None
        return text(node.values[0]), holes[0], text(node.values[-1])
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        if text(node.right) and not text(node.left):
            return "", node.left, text(node.right)
        if text(node.left) and not text(node.right):
            return text(node.left), node.right, ""
    return None


def _first_literals(trees: list[ast.Module], called: str) -> set[str]:
    """The text given first, or as `prefix=`, to each call of this name, a module constant included."""
    found = set()
    for tree in trees:
        aliases, constants = _aliases(tree), _string_constants(tree)
        for n in _walk(tree):
            if not isinstance(n, ast.Call):
                continue
            if called not in (_last_name(n.func), _dotted(n.func, aliases).split(".")[-1]):
                continue
            for given in [*n.args[:1], *(k.value for k in n.keywords if k.arg == "prefix")]:
                text = given.value if isinstance(given, ast.Constant) else constants.get(getattr(given, "id", None))
                if isinstance(text, str):
                    found.add(text)
    return found


def _texts(node: ast.AST) -> set[str]:
    """The strings of a dict's keys, or of a tuple, list or set, written out as a literal."""
    parts = node.keys if isinstance(node, ast.Dict) else getattr(node, "elts", [])
    return {p.value for p in parts if isinstance(p, ast.Constant) and isinstance(p.value, str)}


def _looped_keys(trees: list[ast.Module], called: str) -> set[str]:
    """The strings a module loops over, in a module that hands `called` a variable.

    Such as `for name in LIMITS: settings.get(name)`, where `LIMITS` is a dict, tuple or list literal.
    """
    found = set()
    for tree in trees:
        nodes = list(_walk(tree))
        if not any(
            isinstance(n, ast.Call) and _last_name(n.func) == called and n.args
            and not isinstance(n.args[0], ast.Constant)
            for n in nodes
        ):  # fmt: skip
            continue
        literals: dict[str, set[str]] = {}
        for n in nodes:
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                for target in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    if isinstance(target, ast.Name):
                        literals.setdefault(target.id, set()).update(_texts(n.value))
        for n in nodes:
            if not isinstance(n, (ast.For, ast.AsyncFor, ast.comprehension)):
                continue
            over = n.iter
            if isinstance(over, ast.Call) and isinstance(over.func, ast.Attribute):
                over = over.func.value  # LIMITS.items() and LIMITS.keys()
            found |= literals.get(over.id, set()) if isinstance(over, ast.Name) else _texts(over)
    return found


def _built_settings(trees: list[ast.Module], names: str = "LEVEL|SWITCH") -> set[str]:
    """Setting names the code puts together at run time.

    `<variable> + "_LOG_SWITCH"` is reported by its full name where the variable is a `self` attribute
    of a class constructed with a literal prefix, and as `*_LOG_SWITCH` where no such prefix is found. `"APP_" +
    key.upper()` is reported when the function that builds it is called with `"log_switch"`, or with a
    variable in a module that loops over a literal holding `"log_switch"`.
    """
    found = set()
    for tree in trees:
        holders = [n for n in _walk(tree) if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))]
        for node in _walk(tree):
            parts = _joined(node)
            if parts is None:
                continue
            head, hole, tail = parts
            around = [h for h in holders if h.lineno <= node.lineno <= h.end_lineno]
            if re.fullmatch(rf"(?:_[A-Z0-9]+)*_LOG_(?:{names})", tail) and not head:
                full = set()
                if isinstance(hole, ast.Attribute) and getattr(hole.value, "id", None) == "self":
                    for cls in (h for h in around if isinstance(h, ast.ClassDef)):
                        full |= {prefix.upper() + tail for prefix in _first_literals(trees, cls.name)}
                found |= full or {"*" + tail}
            elif re.fullmatch(r"[A-Z][A-Z0-9_]*_", head) and not tail and isinstance(hole, ast.Call):
                if _last_name(hole.func) != "upper":
                    continue
                for fn in (h for h in around if not isinstance(h, ast.ClassDef)):
                    for key in _first_literals(trees, fn.name) | _looped_keys(trees, fn.name):
                        if re.search(rf"(?:^|_)log_(?:{names.lower()})$", key):
                            found.add(head + key.upper())
    return found


def level_settings(root: Path, files: list[str]) -> set[str]:
    """Every `<PREFIX>_LOG_LEVEL` style setting name the code mentions.

    A name built at run time from a prefix the source does not spell out is listed by its literal
    end with `*` in front, such as `*_LOG_SWITCH`: see `_built_settings` and `names_setting`.
    """
    trees = [_tree(root, name) for name in files]
    found = _built_settings(trees)
    for tree in trees:
        for node in _walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                found |= set(re.findall(r"\b[A-Z][A-Z0-9_]*_LOG_(?:LEVEL|SWITCH)\b", node.value))
    return found


def names_setting(found: set[str], setting: str) -> bool:
    """Whether `level_settings` saw this setting: spelled out, or by the literal end of a built name.

    A built end matches any prefix, so it says the code builds such a name, not which one.
    """
    return setting in found or any(n.startswith("*") and setting.endswith(n[1:]) for n in found)


def bound_settings(root: Path, files: list[str]) -> set[str]:
    """Every size cap, kept count and age setting the code mentions, spelled out or built.

    The names are `<PREFIX>_LOG_MAX_BYTES`, `<PREFIX>_LOG_KEEP` and `<PREFIX>_LOG_MAX_DAYS`. One
    whose prefix the source does not spell out is listed with `*` in front, as in `level_settings`.
    A string that is just `LOG_KEEP`, handed to a helper with the prefix, counts that way too.
    """
    trees = [_tree(root, name) for name in files]
    found = _built_settings(trees, _BOUND_NAMES)
    for tree in trees:
        for node in _walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
                continue
            if re.fullmatch(rf"LOG_(?:{_BOUND_NAMES})", node.value):
                found.add("*_" + node.value)
            found |= set(re.findall(rf"\b[A-Z][A-Z0-9_]*_LOG_(?:{_BOUND_NAMES})\b", node.value))
    return found


def _argument(call: ast.Call, name: str, position: int) -> ast.expr | None:
    """What a call spells for one parameter, by keyword or by position. A `*` or `**` spells nothing."""
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    before = call.args[: position + 1]
    if len(before) > position and not any(isinstance(a, ast.Starred) for a in before):
        return before[position]
    return None


def _no_cap(value: ast.expr | None) -> bool:
    """A cap that is not spelled, or is spelled as 0 or None."""
    return value is None or (isinstance(value, ast.Constant) and not value.value)


def _mode_has(mode: ast.expr | None, letters: str) -> bool:
    """Whether a mode is spelled out and holds one of these letters."""
    text = mode.value if isinstance(mode, ast.Constant) else None
    return isinstance(text, str) and bool(_MODE.fullmatch(text)) and bool(set(letters) & set(text))


def _is_append_open(node: ast.AST, aliases: dict) -> bool:
    """Whether a sink is a file opened to append, and not a handler or a logging setup."""
    if not isinstance(node, ast.Call):
        return False
    name = _dotted(node.func, aliases)
    method = isinstance(node.func, ast.Attribute) and node.func.attr == "open"
    return method or name in _OPENS or name == "os.open"


def _is_allowed(allowed: frozenset[str], name: str, target: ast.expr | None) -> bool:
    """Whether `allowed` holds this sink as `"path target"`, the target as the source writes it."""
    return f"{name} {None if target is None else ast.unparse(target)}" in allowed


def _unbounded_call(
    call: ast.Call,
    aliases: dict,
    plain: set,
    supers: dict,
    inherits: dict,
    through: ast.Call | None = None,
    modes: str = "a",
) -> tuple[bool | None, ast.expr | None]:
    """(whether this call leaves a file with no bound, the file it writes as the source spells it).

    None, and not False, when the call opens no log file. False is a log file with a bound.

    `through` is the `os.open` that made the descriptor an `os.fdopen` was handed. A file that
    `open` opens counts when its mode holds one of the letters of `modes`.
    """
    name = _dotted(call.func, aliases)
    method = isinstance(call.func, ast.Attribute)
    explicit, skip = supers.get(id(call), (None, 0))  # a base's `__init__`: `skip` drops its `self`
    if skip:
        call = ast.Call(func=call.func, args=call.args[skip:], keywords=call.keywords)
    if name in _PLAIN_HANDLERS or name.split(".")[-1] in plain:
        return True, _argument(call, "filename", 0)
    kind = explicit or inherits.get(name.split(".")[-1], name)
    if kind == _SIZE_HANDLER:
        caps = (_argument(call, "maxBytes", 2), _argument(call, "backupCount", 3))
        return any(map(_no_cap, caps)), _argument(call, "filename", 0)
    if kind == _TIME_HANDLER:
        return _no_cap(_argument(call, "backupCount", 3)), _argument(call, "filename", 0)
    if name == "logging.basicConfig":
        target = _argument(call, "filename", 99)
        return True if target is not None else None, target
    if name == "logging.config.fileConfig":
        return True, None  # the handlers are in a file this reader does not read
    if name == "os.open":
        return _opens_to_append(call, aliases) or None, _argument(call, "path", 0)
    if name == "os.fdopen" and through is not None:
        if _opens_to_append(through, aliases):
            return None, None  # the pair is one sink, counted at the os.open
        return _mode_has(_argument(call, "mode", 1), modes) or None, _argument(through, "path", 0)
    if name in _OPENS:
        return _mode_has(_argument(call, "mode", 1), modes) or None, _argument(call, "file", 0)
    if method and call.func.attr == "open":
        return _mode_has(_argument(call, "mode", 0), modes) or None, call.func.value
    return None, None


def _opens_to_append(call: ast.Call, aliases: dict) -> bool:
    flags = _argument(call, "flags", 1)
    return flags is not None and any(_dotted(n, aliases) == "os.O_APPEND" for n in _walk(flags))


def _unbounded_entry(
    node: ast.Dict, aliases: dict, plain: set, inherits: dict
) -> tuple[bool | None, ast.expr | None]:
    """A handler written as a `dictConfig` entry, by its `class` or its `()` factory. As `_unbounded_call`."""
    entry = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
    named = entry.get("class") or entry.get("()")
    if named is None:
        return None, None
    kind = named.value if isinstance(named, ast.Constant) else _dotted(named, aliases)
    if not isinstance(kind, str):
        return None, None
    last = kind.split(".")[-1]
    if kind in _PLAIN_HANDLERS or last in plain:
        return True, entry.get("filename")
    kind = inherits.get(last, kind)
    if kind == _SIZE_HANDLER:
        return _no_cap(entry.get("maxBytes")) or _no_cap(entry.get("backupCount")), entry.get("filename")
    if kind == _TIME_HANDLER:
        return _no_cap(entry.get("backupCount")), entry.get("filename")
    return None, None


def _module_level(body: list[ast.stmt]):
    """The statements a module runs as its own, also under an `if` or a `try` there."""
    for node in body:
        yield node
        if isinstance(node, (ast.If, ast.Try)):
            nested = [*node.body, *node.orelse, *getattr(node, "finalbody", [])]
            nested += [s for handler in getattr(node, "handlers", []) for s in handler.body]
            yield from _module_level(nested)


def _class_aliases(tree: ast.Module, aliases: dict):
    """(new name, what it stands for) for each `H = logging.FileHandler` of a module."""
    for node in _module_level(tree.body):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, (ast.Name, ast.Attribute)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                if isinstance(target, ast.Name) and (named := _dotted(node.value, aliases)):
                    yield target.id, named


def _foreign_file_handlers(tree: ast.Module, aliases: dict[str, str]):
    """(class name, the library handler it is judged as) for each file handler of another package that a module names.

    Only the name tells: it ends in `FileHandler`. With `Timed` in it the class is judged as the timed library
    handler, with `Rotating` as the size one, else as a plain file. A `dictConfig` spells it in a string.
    """
    roots = {a.name.split(".")[0] for n in _walk(tree) if isinstance(n, ast.Import) for a in n.names if not a.asname}
    for node in _walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            named = node.value if _DOTTED_FILE_HANDLER.fullmatch(node.value) else ""
        elif isinstance(node, (ast.Name, ast.Attribute)):
            named = _dotted(node, aliases)
            base = node
            while isinstance(base, ast.Attribute):
                base = base.value
            if not isinstance(base, ast.Name) or not (base.id in aliases or base.id in roots):
                continue
        else:
            continue
        made = named.split(".")[-1]
        if "." in named and made.endswith("FileHandler") and not named.startswith("logging."):
            timed, sized = "Timed" in made, "Rotating" in made
            yield made, _TIME_HANDLER if timed else _SIZE_HANDLER if sized else "logging.FileHandler"


def _sink_classes(trees: dict[str, ast.Module]) -> tuple[set[str], dict[str, dict[int, tuple]], dict[str, str]]:
    """What the project's own handler classes are, however deep the chain of its classes goes.

    A module-level alias of a handler class counts as a subclass of it with no `__init__`. So does a
    file handler of another package, on the library handler its name tells. A class with `Handler` at the end
    of its name and a base this reader does not know is a rotating handler when a call hands it
    `maxBytes` or `backupCount`.

    Returns (names of the classes on a handler with no cap; for each file, the calls of a base's
    `__init__` that reach a rotating handler, as `(kind, leading arguments to drop)`; the classes on
    a rotating handler that have no `__init__` anywhere in their chain, so each constructor call
    hands the library its caps). A base's `__init__` is `super().__init__(...)` or
    `Base.__init__(self, ...)`.
    """
    classes = [
        (name, cls.name, [_dotted(b, aliases) for b in cls.bases], cls)
        for name, tree in trees.items()
        for aliases in [_aliases(tree)]
        for cls in _walk(tree)
        if isinstance(cls, ast.ClassDef)
    ]
    classes += [
        (name, new, [named], None)
        for name, tree in trees.items()
        for new, named in _class_aliases(tree, _aliases(tree))
    ]
    own = {made for _, made, _, _ in classes}
    classes += [
        (name, made, [library], None)
        for name, tree in trees.items()
        for made, library in dict.fromkeys(_foreign_file_handlers(tree, _aliases(tree)))
        if made not in own
    ]
    library = (_SIZE_HANDLER, _TIME_HANDLER)
    kinds: dict[str, set[str]] = {}
    with_init = {
        made for _, made, _, cls in classes
        if cls is not None and any(getattr(n, "name", None) == "__init__" for n in cls.body)
    }  # fmt: skip
    size = None
    while size != (size := (sum(map(len, kinds.values())), len(with_init))):
        for _, made, bases, _ in classes:
            for base in bases:
                last = base.split(".")[-1]
                if base in _PLAIN_HANDLERS:
                    found = {"plain"}
                elif base in library:
                    found = {base}
                else:
                    found = kinds.get(last, set())
                    if found and last in with_init:
                        with_init.add(made)
                if found:
                    kinds.setdefault(made, set()).update(found)
    plain = {name for name, held in kinds.items() if "plain" in held}
    inherits = {
        name: kind
        for name, held in kinds.items()
        for kind in library
        if kind in held and name not in with_init
    }
    for tree in trees.values():
        aliases = _aliases(tree)
        for call in (n for n in _walk(tree) if isinstance(n, ast.Call)):
            made, caps = _dotted(call.func, aliases), {k.arg for k in call.keywords} & {"maxBytes", "backupCount"}
            last = made.split(".")[-1]
            if caps and last.endswith("Handler") and last not in kinds and not made.startswith("logging."):
                inherits.setdefault(last, _SIZE_HANDLER if "maxBytes" in caps else _TIME_HANDLER)
    supers: dict[str, dict[int, tuple]] = {name: {} for name in trees}
    for name, made, bases, cls in classes:
        if cls is None:
            continue
        aliases = _aliases(trees[name])
        own = not any(b.split(".")[-1] in with_init and b not in library for b in bases)
        for node in _walk(cls):
            if not (isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "__init__"):
                continue
            inner = node.func.value
            if isinstance(inner, ast.Call):
                # with a project class that has its own, the call is judged there
                if own and _last_name(inner.func) == "super":
                    for kind in kinds.get(made, set()) - {"plain"}:
                        supers[name][id(node)] = (kind, 0)
            elif node.args:
                base = _dotted(inner, aliases)
                kind = base if base in library else inherits.get(base.split(".")[-1])
                if kind:
                    supers[name][id(node)] = (kind, 1)
    return plain, supers, inherits


def _local_names(scope: ast.AST) -> set[str]:
    """The names a function or lambda binds itself: its parameters and everything it assigns."""
    args = scope.args
    names = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg) if a}
    declared: set[str] = set()
    todo = list(scope.body) if isinstance(scope.body, list) else [scope.body]
    while todo:
        node = todo.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            continue
        if isinstance(node, ast.Lambda):
            continue
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            names.add(node.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            declared |= set(node.names)
        todo += ast.iter_child_nodes(node)
    return names - declared


class _Scopes:
    """Where each name of a module is bound, so one `path` is not taken for another."""

    _FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)

    def __init__(self, tree: ast.Module):
        self.chain: dict[int, tuple] = {}
        self.names: dict[int, set[str]] = {}
        todo: list[tuple[ast.AST, tuple]] = [(tree, ())]
        while todo:
            node, chain = todo.pop()
            self.chain[id(node)] = chain
            if isinstance(node, self._FUNCTIONS):
                self.names[id(node)] = _local_names(node)
            if isinstance(node, (*self._FUNCTIONS, ast.ClassDef)):
                chain = (*chain, node)
            todo += [(child, chain) for child in ast.iter_child_nodes(node)]

    def function(self, node: ast.AST) -> ast.AST | None:
        """The innermost function around a node. None at module or class level."""
        return next((s for s in reversed(self.chain[id(node)]) if isinstance(s, self._FUNCTIONS)), None)

    def _home(self, name: str, at: ast.AST) -> ast.AST | None:
        """The function that binds `name` as seen from `at`; its class for `self`; None for the module."""
        chain = self.chain[id(at)]
        for depth in range(len(chain) - 1, -1, -1):
            scope = chain[depth]
            if isinstance(scope, ast.ClassDef) or name not in self.names[id(scope)]:
                continue
            first = [a.arg for a in (*scope.args.posonlyargs, *scope.args.args)][:1]
            if name in ("self", "cls") and first == [name] and depth and isinstance(chain[depth - 1], ast.ClassDef):
                return chain[depth - 1]
            return scope
        return None

    def _homes(self, expr: ast.expr, at: ast.AST) -> list[tuple[str, ast.AST | None]]:
        names = sorted({n.id for n in _walk(expr) if isinstance(n, ast.Name)})
        return [(name, self._home(name, at)) for name in names]

    def key(self, expr: ast.expr, at: ast.AST) -> tuple:
        """Two expressions are one file when they are written the same and their names are the same ones."""
        return ast.unparse(expr), tuple((name, id(home)) for name, home in self._homes(expr, at))

    def shared(self, expr: ast.expr, at: ast.AST) -> bool:
        """Whether no name of the expression is local to a function."""
        return not any(isinstance(home, self._FUNCTIONS) for _, home in self._homes(expr, at))


def _descriptor_source(call: ast.Call, tree: ast.Module, scopes: _Scopes, aliases: dict) -> ast.Call | None:
    """The `os.open` call behind the first argument of an `os.fdopen`, written inline or bound to a name."""
    if _dotted(call.func, aliases) != "os.fdopen" or not call.args:
        return None
    given = call.args[0]
    if isinstance(given, ast.Name):
        made = [
            n for n in _walk(tree)
            if isinstance(n, ast.Assign) and n.lineno <= call.lineno and scopes.function(n) is scopes.function(call)
            and any(getattr(t, "id", None) == given.id for t in n.targets)
        ]  # fmt: skip
        given = max(made, key=lambda n: n.lineno).value if made else None
    if isinstance(given, ast.Call) and _dotted(given.func, aliases) == "os.open":
        return given
    return None


def _lock_opens(tree: ast.Module, scopes: _Scopes, aliases: dict) -> set[int]:
    """The opens whose handle is only locked: a lock file, to which nothing is written."""
    bound = []
    for node in _walk(tree):
        if isinstance(node, ast.withitem):
            bound.append((node.context_expr, node.optional_vars))
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            bound.append((node.value, node.targets[0]))
    found = set()
    read: dict[int, tuple] = {}  # one reading of each scope, shared by every binding in it
    for call, target in bound:
        if not (isinstance(call, ast.Call) and isinstance(target, ast.Name)):
            continue
        scope = scopes.function(call) or tree
        if id(scope) not in read:
            locked_by: dict[str, set[int]] = {}
            closed: set[int] = set()
            loads: dict[str, list[int]] = {}
            for node in _walk(scope):
                if isinstance(node, ast.Name):
                    if isinstance(node.ctx, ast.Load):
                        loads.setdefault(node.id, []).append(id(node))
                elif not isinstance(node, ast.Call):
                    continue
                elif _dotted(node.func, aliases) in _LOCKS and node.args:
                    given = node.args[0]
                    if isinstance(given, ast.Call) and getattr(given.func, "attr", None) == "fileno":
                        given = given.func.value
                    if isinstance(given, ast.Name):
                        locked_by.setdefault(given.id, set()).add(id(given))
                elif isinstance(node.func, ast.Attribute) and node.func.attr == "close":
                    closed.add(id(node.func.value))
            read[id(scope)] = locked_by, closed, loads
        locked_by, closed, loads = read[id(scope)]
        allowed = locked_by.get(target.id)
        if allowed and all(use in allowed or use in closed for use in loads.get(target.id, ())):
            found.add(id(call))
    return found


def _handed_over(tree: ast.Module, aliases: dict):
    """Each expression given to a place that keeps writing to it for as long as the program runs.

    A stream handler, `basicConfig(stream=)`, `setStream`, `sys.stdout`, `sys.stderr`, and the
    output of a child process.
    """
    for _, target, value in _assignments(tree):
        # Spelled on the module: a bare `stderr` imported from `sys` is rebound here only.
        if isinstance(target, ast.Attribute) and _dotted(target, aliases) in _STREAMS:
            yield value
    for call in _walk(tree):
        if not isinstance(call, ast.Call):
            continue
        name = _dotted(call.func, aliases)
        if name == "logging.StreamHandler" or getattr(call.func, "attr", None) == "setStream":
            yield _argument(call, "stream", 0)
        elif name == "logging.basicConfig":
            yield _argument(call, "stream", 99)
        elif name in _CHILD_CALLS:
            yield from (k.value for k in call.keywords if k.arg in ("stdout", "stderr"))


_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_NAMING = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.ExceptHandler, ast.MatchAs, ast.MatchStar)


def _named_by(node: ast.AST) -> list[str]:
    """The names a node binds without a `Name` node of its own."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [(a.asname or a.name).split(".")[0] for a in node.names]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, ast.MatchMapping):
        return [node.rest] if node.rest else []
    return [node.name] if isinstance(node, _NAMING) and node.name else []


class _Bindings:
    """What each name and `self.x` of a module is bound to, whatever form binds it.

    Only an assignment to the name itself, a `with ... as` and a `class` can be followed. Every other
    binding is kept with no value, so that it hides what was bound before it.
    """

    def __init__(self, tree: ast.Module, scopes: _Scopes):
        self.scopes = scopes
        self.made: dict[tuple, list] = {}  # key: (position, value, the `with` that bound it)
        self.stars: list = []  # `from x import *` may bind any name
        self.hidden: dict[int, set[str]] = {}  # the variables of the comprehensions around a node
        values = {id(target): (value, None) for _, target, value in _assignments(tree)}
        no_binding: set[int] = set()
        for node in _walk(tree):
            if isinstance(node, (ast.With, ast.AsyncWith)):
                values |= {id(i.optional_vars): (i.context_expr, node) for i in node.items if i.optional_vars}
            elif isinstance(node, ast.AnnAssign) and node.value is None:
                no_binding.add(id(node.target))
            elif isinstance(node, _COMPREHENSIONS):  # its variables stay inside it
                own = [n for g in node.generators for n in _walk(g.target) if isinstance(n, ast.Name)]
                no_binding |= {id(n) for n in own}
                for inner in _walk(node):
                    self.hidden.setdefault(id(inner), set()).update(n.id for n in own)
            if isinstance(node, (ast.Name, ast.Attribute)):
                if isinstance(node.ctx, ast.Store) and id(node) not in no_binding:
                    self._add(self._key(node, node), node, *values.get(id(node), (None, None)))
                continue
            for name in _named_by(node):
                if name == "*":
                    self.stars.append(((node.lineno, node.col_offset), None, None))
                else:
                    value = node if isinstance(node, ast.ClassDef) else None
                    self._add(self._key(ast.Name(id=name), node), node, value, None)

    def _add(self, key: tuple, at: ast.AST, value: ast.AST | None, block: ast.AST | None) -> None:
        self.made.setdefault(key, []).append(((at.lineno, at.col_offset), value, block))

    def _key(self, expr: ast.expr, at: ast.AST) -> tuple:
        """As `_Scopes.key`, but a name in a class body is the class's own, not the module's."""
        chain = self.scopes.chain[id(at)]
        if isinstance(expr, ast.Name) and chain and isinstance(chain[-1], ast.ClassDef):
            return "class", id(chain[-1]), expr.id
        return self.scopes.key(expr, at)

    def _of_class(self, expr: ast.Attribute, at: ast.AST) -> list:
        """The class-body bindings behind `self.x`, `cls.x` or `A.x`."""
        if not isinstance(expr.value, ast.Name):
            return []
        owner = self.scopes._home(expr.value.id, at) if expr.value.id in ("self", "cls") else None
        if not isinstance(owner, ast.ClassDef):
            owner = self.value(expr.value, at)
        return self.made.get(("class", id(owner), expr.attr), []) if isinstance(owner, ast.ClassDef) else []

    def value(self, expr: ast.expr, at: ast.AST) -> ast.AST | None:
        """What a name or `self.x` was last bound to at or above its use. None where that is not followed."""
        if isinstance(expr, ast.Name) and expr.id in self.hidden.get(id(at), ()):
            return None
        made = self.made.get(self._key(expr, at)) or self.made.get(self.scopes.key(expr, at), [])
        if isinstance(expr, ast.Name):
            made = made + self.stars
        elif not made:
            made = self._of_class(expr, at)
        if not made:
            return None
        above = [b for b in made if b[0] < (at.lineno, at.col_offset)]
        _, value, block = max(above or made, key=lambda b: b[0])
        if block is not None and not block.lineno <= at.lineno <= block.end_lineno:
            return None  # the file is closed when its `with` block ends
        return value


def _is_no_file(target: ast.expr | None, aliases: dict) -> bool:
    """Whether what is opened is no file that grows: a device, or a descriptor that is open already."""
    if isinstance(target, ast.JoinedStr):
        target = target.values[0] if target.values else None
    if isinstance(target, ast.Constant):
        value = target.value
        device = isinstance(value, str) and value.startswith("/dev/") and not value.startswith("/dev/shm/")
        return type(value) is int or device
    if isinstance(target, ast.Call):
        name = _dotted(target.func, aliases)
        if name in _PATH_WRAPS and target.args:
            return _is_no_file(target.args[0], aliases)
        return name == "os.dup" or getattr(target.func, "attr", None) == "fileno"
    return target is not None and _dotted(target, aliases) in ("os.devnull", "os.path.devnull")


def _pipe_ends(tree: ast.Module, scopes: _Scopes, aliases: dict) -> set[tuple]:
    """(function, name) of each name that an unpacking of `os.pipe()` binds."""
    found = set()
    for node in _walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            if _dotted(node.value.func, aliases) == "os.pipe":
                names = [n for t in node.targets for n in _walk(t) if isinstance(n, ast.Name)]
                found |= {(id(scopes.function(node)), n.id) for n in names}
    return found


def _write_opens(tree: ast.Module, scopes: _Scopes, aliases: dict):
    """(call, target) for each file opened to write, not to append, and then handed over.

    The open stands in the handover, or is what `_Bindings.value` reads for the name there. Left out
    are a device, a descriptor that `_is_no_file` reads as open already, an end of an `os.pipe()`,
    and an `os.fdopen` whose descriptor is not followed to its `os.open`: this reader cannot say
    that such a descriptor is a file.
    """
    bindings = _Bindings(tree, scopes)
    pipe_ends = _pipe_ends(tree, scopes, aliases)
    for given in _handed_over(tree, aliases):
        if isinstance(given, (ast.Name, ast.Attribute)):
            given = bindings.value(given, given)
        if not isinstance(given, ast.Call):
            continue
        through = _descriptor_source(given, tree, scopes, aliases)
        if through is None and _dotted(given.func, aliases) == "os.fdopen":
            continue
        found, target = _unbounded_call(given, aliases, set(), {}, {}, through, modes="wx")
        if not found:
            continue
        opened = [target, _argument(given, "filename", 99)]
        opened += [bindings.value(t, t) for t in opened if isinstance(t, ast.Name)]
        piped = isinstance(target, ast.Name) and (id(scopes.function(given)), target.id) in pipe_ends
        if not piped and not any(_is_no_file(t, aliases) for t in opened):
            yield given, target


def _opened(
    tree: ast.Module, scopes: _Scopes, aliases: dict, classes: tuple, name: str, skip: frozenset[str] = frozenset()
):
    """(node, unbounded, target) for each place a module opens a file to hold log lines.

    `classes` is what `_sink_classes` returned. A call of a name in `skip` is left out. So is an
    open whose handle is only locked.
    """
    plain, supers, inherits = classes
    locks = _lock_opens(tree, scopes, aliases)
    for node in _walk(tree):
        if isinstance(node, ast.Call):
            if _last_name(node.func) in skip or id(node) in locks:
                continue
            through = _descriptor_source(node, tree, scopes, aliases)
            found, target = _unbounded_call(node, aliases, plain, supers[name], inherits, through)
        elif isinstance(node, ast.Dict):
            found, target = _unbounded_entry(node, aliases, plain, inherits)
        else:
            continue
        if found is not None:
            yield node, found, target
    # A write mode empties the file at start only: held open, it grows like one opened to append.
    for node, target in _write_opens(tree, scopes, aliases):
        yield node, True, target


def log_files(root: Path, files: list[str], allowed: frozenset[str] = frozenset()) -> list[str]:
    """Every place this reader sees a file opened to hold log lines, capped or not, as `path:line target`.

    These are a file handler, plain or rotating, a class of the project built on one or a
    module-level alias of one, a class of another package whose name ends in `FileHandler`, a
    `...Handler` that a call hands `maxBytes` or `backupCount`, the same as a `dictConfig` entry,
    `basicConfig(filename=)`,
    `logging.config.fileConfig`, whose target is `?`, and a file opened to append. A file that is
    opened to append and only locked is not one. A target the source does not spell is `?`.

    A file opened with a `w` or `x` mode is one too when it is handed to `logging.StreamHandler`,
    `basicConfig(stream=)`, `setStream`, `sys.stdout`, `sys.stderr`, `sys.__stdout__`,
    `sys.__stderr__`, or the `stdout=` or `stderr=` of `subprocess.Popen`, `run`, `call`,
    `check_call` or `check_output`. It is reported at the open. The open stands in that place
    itself, or an assignment or a `with` binds it to a name or `self.x` that is handed over. A stream
    of `sys` must be spelled on the module: assigning a `stderr` imported from `sys` is not counted.

    A name is read in the function or module that binds it; in a class body, in the class and then
    the module. `self.x`, `cls.x` and `A.x` are read from what is assigned to that spelling, else from
    the body of that class. The binding that counts is the last one at or above the use, by its place
    in the file and not by the path the program takes. A name used above all its bindings takes the
    last of them. A name that `with` bound is read only on the lines of that block. Where the binding
    that counts is of another form, such as a `for`, an unpacking, an import or a parameter, nothing
    is seen.

    In these two modes these are not counted, since the open makes no file that grows: `os.devnull`
    or `os.path.devnull`, a path literal or f-string that starts with `/dev/` and not with
    `/dev/shm/`, a descriptor given as an integer, `os.dup(...)` or a `.fileno()` call, each spelled
    in the open, in a `Path(...)`, `str(...)` or `os.fspath(...)` there, or in a name read as above.
    Nor is a name that an unpacking of `os.pipe()` binds in the same function. An `os.fdopen` is
    counted only when its descriptor is an `os.open` written in the call or assigned to that name
    in the same function. An append to any of them is still counted as before.

    That rule misses a real log behind a descriptor: `os.fdopen(os.dup(fd), 'w')` and
    `open(f.fileno(), 'w')` over a log file, and an `os.fdopen` of a descriptor that a parameter,
    `self.x` or another function holds. And it counts a descriptor that is no file when `open`
    takes it by a name it cannot read, such as a parameter: that open goes in the allowance.

    It does not see a mode held in a variable, a handler of another package that neither its name nor its caps tell, such as loguru's, a
    `getattr`, `__import__` or `functools.partial` spelling, or a shell redirect. Nor does it see a `w` or `x`
    file whose stream reaches the handover another way: passed as a function argument, returned
    from a helper, copied from name to name, wrapped in another object, picked by a conditional or
    `or`, unpacked from a tuple, bound by a walrus or a `for`, bound in another module, inherited
    from a base class, or bound by a `with` and used outside its block, as by a function called from
    inside it. Nor a module name that a comprehension in the same function, or a `match` pattern in
    a function, also binds. Nor a stream given to `redirect_stdout` or `redirect_stderr`, to a
    subclass of `StreamHandler`, as `stream` of a `dictConfig` entry, to a child of `asyncio` or
    `os`, to `Popen` by position, in a `**` mapping to any of these, as `print(file=)`, to
    `faulthandler.enable`, or as a bare `os.open` descriptor; nor a file of `tempfile`. So an empty list says only that
    none of the forms above is there. An empty `unbounded_sinks` says less, since a capped handler
    passes it.

    `allowed` holds `"path target"` for a file that is not a log, spelled as for `unbounded_sinks`.
    It covers only a file that `open` or `os.open` opens, never a handler or a logging setup.
    """
    trees = {name: _tree(root, name) for name in files}
    classes = _sink_classes(trees)
    out = []
    for name, tree in trees.items():
        aliases = _aliases(tree)
        found = {
            (node.lineno, "?" if target is None else ast.unparse(target))
            for node, _, target in _opened(tree, _Scopes(tree), aliases, classes, name)
            if not (_is_append_open(node, aliases) and _is_allowed(allowed, name, target))
        }
        out += [f"{name}:{line} {target}" for line, target in sorted(found)]
    return out


def unbounded_sinks(
    root: Path,
    files: list[str],
    *,
    bounded_by: frozenset[str] = frozenset(),
    allowed: frozenset[str] = frozenset(),
    capped_by_call: frozenset[str] = frozenset(),
) -> list[str]:
    """Every place this reader sees a file that grows with no bound, as `path:line`.

    These are a `FileHandler` or `WatchedFileHandler`, or a class of the project built on one; a
    size-rotating handler with no `maxBytes` or no `backupCount`; a timed one with no `backupCount`;
    a class of the project built on either with no `__init__` of its own, built without them; a
    module-level alias of any of these; a class of another package whose name ends in `FileHandler`,
    judged as the library handler its name tells; a `...Handler` of another make that is handed
    `maxBytes` or `backupCount` and lacks a cap; the same as a `dictConfig` entry; `basicConfig(filename=)`;
    `logging.config.fileConfig`; a file opened to append, whatever its target; and a file opened
    with a `w` or `x` mode and handed to a stream handler, `basicConfig(stream=)`, `setStream`, a
    standard stream of `sys` or a child process's `stdout=` or `stderr=`, since that mode empties it
    at start only. A file that is opened to append and only locked is not one. The forms handed
    over, the `w` and `x` targets that are not counted and what is not seen are listed at
    `log_files`.

    `bounded_by` names the project's own helpers, functions or classes, that cap a file. A sink
    passes when it stands inside one, is a call of one, or calls one with the same file, written the
    same way, in the same function. A name bound by the module, or `self.x` in one class, is the same
    file in every function. `capped_by_call` holds `"helper target"` for a helper that is not handed
    the file, such as `"bound LOG_PATH"`: a sink on that target passes while its module calls the
    helper. The target may hold no name that is local to a function. `allowed` holds `"path target"`
    for a file that is bounded some other way, with the target as the source writes it.
    """
    trees = {name: _tree(root, name) for name in files}
    classes = _sink_classes(trees)
    paired = [entry.split(" ", 1) for entry in capped_by_call]
    helpers = bounded_by | {helper for helper, _ in paired}
    out = []
    for name, tree in trees.items():
        aliases = _aliases(tree)
        scopes = _Scopes(tree)
        calls = [n for n in _walk(tree) if isinstance(n, ast.Call)]
        capped = {
            scopes.key(a, c)
            for c in calls
            if _last_name(c.func) in bounded_by
            for a in (*c.args, *(k.value for k in c.keywords))
        }
        called = {_last_name(c.func) for c in calls}
        by_call = {target for helper, target in paired if helper in called}
        inside = [
            (n.lineno, n.end_lineno)
            for n in _walk(tree)
            if isinstance(n, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in helpers
        ]
        lines = set()
        for node, unbounded, target in _opened(tree, scopes, aliases, classes, name, bounded_by):
            if not unbounded:
                continue
            if target is not None:
                written = ast.unparse(target)
                if scopes.key(target, node) in capped or (written in by_call and scopes.shared(target, node)):
                    continue
            if _is_allowed(allowed, name, target):
                continue
            if not any(first <= node.lineno <= last for first, last in inside):
                lines.add(node.lineno)
        out += [f"{name}:{line}" for line in sorted(lines)]
    return out


def set_level_calls(root: Path, files: list[str]) -> list[str]:
    """Every `.setLevel(` call: the only way a running process changes what it writes."""
    out = []
    for name in files:
        for node in _walk(_tree(root, name)):
            if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "setLevel":
                out.append(f"{name}:{node.lineno}")
    return out


def coverage(
    root: Path,
    files: list[str],
    logged_decorators: frozenset[str] = frozenset(),
    *,
    line_writers: frozenset[str] = frozenset(),
) -> dict:
    """How many functions of `SMALL_FUNCTION` statements or more write a log line.

    A function counts as logged when its body holds a log call or it carries a decorator named in
    `logged_decorators`, such as the one wrapper that logs every tool call. This number is our own
    measure of "pervasive". No outside standard sets one.
    """
    total, logged, missing = 0, 0, []
    for name in files:
        tree = _tree(root, name)
        calls = {id(c) for c in log_calls(tree, line_writers)}
        for fn in _functions(tree):
            if _statements(fn) < SMALL_FUNCTION:
                continue
            total += 1
            if _decorator_names(fn) & logged_decorators or any(id(n) in calls for n in _walk(fn)):
                logged += 1
            else:
                missing.append(f"{name}:{fn.lineno} {fn.name}")
    percent = round(100 * logged / total, 1) if total else 100.0
    return {"functions": total, "logged": logged, "percent": percent, "missing": missing}


def census(
    root: Path, logged_decorators: frozenset[str] = frozenset(), *, line_writers: frozenset[str] = frozenset()
) -> dict:
    """One project's logging facts, for a first measurement before any change."""
    root = Path(root)
    files = python_files(root)
    cover = coverage(root, files, logged_decorators, line_writers=line_writers)
    return {
        "root": str(root),
        "files": len(files),
        "modules_without_logger": len(modules_without_logger(root, files, line_writers=line_writers)),
        "functions": cover["functions"],
        "logged_percent": cover["percent"],
        "eager_log_calls": len(eager_log_calls(root, files)),
        "stdout_prints": len(prints(root, files)),
        "silent_excepts": len(silent_excepts(root, files)),
        "setups": len(program_setups(root, files)),
        "level_settings": sorted(level_settings(root, files)),
        "set_level_calls": len(set_level_calls(root, files)),
        "disable_calls": len(disable_calls(root, files)),
        "propagate_off": len(propagate_off(root, files)),
        "unbounded_sinks": len(unbounded_sinks(root, files)),
        "bound_settings": sorted(bound_settings(root, files)),
    }


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        try:
            print(json.dumps(census(Path(arg))))
        except (SyntaxError, OSError, subprocess.SubprocessError) as error:
            print(json.dumps({"root": arg, "error": f"{type(error).__name__}: {error}"}))
