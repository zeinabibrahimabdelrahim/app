"""Copyright and code-integrity protection.

The copyright notice is defined here as an immutable constant and is verified
against the sealed integrity manifest on every start. Source modules and static
UI files are hashed into src/integrity.py (generated only by tools/rebuild.py);
if any protected file is edited without regenerating the manifest and rebuilding
the program, the application refuses to start.
"""
import hashlib
import importlib
import json
import os
import sys
import threading
import types

COPYRIGHT = "\u00a9 Abdo"
COPYRIGHT_NAME = "Abdo"
COPYRIGHT_NOTICE = "Copyright \u00a9 Abdo \u2014 All rights reserved."
EXE_LEGAL_COPYRIGHT = "\u00a9 Abdo - All rights reserved."
EXE_COMPANY_NAME = "Abdo"

_SEAL_SALT = "974df93835e5309f62f945c68f81fe81-fpwf-seal-v1"
FROZEN = getattr(sys, "frozen", False)

PROTECTED_MODULES = (
    "admin",
    "backup",
    "chat",
    "core",
    "db",
    "paths",
    "perms",
    "protect",
    "reports",
    "samples",
    "security",
    "validation",
)

_SNAP_LOCK = threading.Lock()
_STATIC_SNAP = {}


class IntegrityError(RuntimeError):
    pass


def copyright_text():
    return COPYRIGHT


def _hash_parts(tag, parts):
    h = hashlib.sha256()
    h.update(tag)
    for p in parts:
        h.update(len(p).to_bytes(8, "big"))
        h.update(p)
    return h.digest()


def _const_digest(c):
    if isinstance(c, types.CodeType):
        return _hash_parts(b"C", [_code_digest(c)])
    if isinstance(c, tuple):
        return _hash_parts(b"T", [_const_digest(x) for x in c])
    if isinstance(c, frozenset):
        return _hash_parts(b"F", sorted(_const_digest(x) for x in c))
    raw = (type(c).__name__ + ":" + repr(c)).encode("utf-8", "surrogatepass")
    return _hash_parts(b"V", [raw])


def _code_digest(code):
    meta = "%d,%d,%d,%d,%d,%d" % (
        code.co_argcount,
        code.co_posonlyargcount,
        code.co_kwonlyargcount,
        code.co_nlocals,
        code.co_stacksize,
        code.co_flags,
    )
    parts = [
        code.co_name.encode("utf-8"),
        code.co_code,
        meta.encode("ascii"),
        "\x00".join(code.co_names).encode("utf-8"),
        "\x00".join(code.co_varnames).encode("utf-8"),
        "\x00".join(code.co_freevars).encode("utf-8"),
        "\x00".join(code.co_cellvars).encode("utf-8"),
    ]
    for c in code.co_consts:
        parts.append(_const_digest(c))
    return _hash_parts(b"K", parts)


def module_code(modname):
    mod = importlib.import_module(modname)
    spec = getattr(mod, "__spec__", None)
    loader = getattr(spec, "loader", None)
    get_code = getattr(loader, "get_code", None)
    if get_code is not None:
        try:
            code = get_code(modname)
            if isinstance(code, types.CodeType):
                return code
        except Exception:
            pass
    path = getattr(mod, "__file__", "") or ""
    if path:
        src_path = path[:-4] + ".py" if path.endswith(".pyc") else path
        if os.path.isfile(src_path):
            with open(src_path, "r", encoding="utf-8") as fh:
                return compile(fh.read(), src_path, "exec")
    raise IntegrityError("No code object available for module '%s'" % modname)


def module_digest(modname):
    code = module_code(modname)
    return _hash_parts(b"M" + modname.encode("utf-8"), [_code_digest(code)]).hex()


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_seal(manifest):
    raw = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256((raw + _SEAL_SALT).encode("utf-8")).hexdigest()


def source_static_dir():
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def runtime_static_dir():
    if FROZEN:
        return os.path.join(sys._MEIPASS, "static")
    return source_static_dir()


def _safe_rel(rel):
    rel = str(rel or "").replace("\\", "/").strip("/")
    if not rel or rel.startswith("/") or ".." in rel.split("/"):
        return ""
    return rel


def exe_version_string(exe_path, key):
    """Read one string from the Windows VERSIONINFO resource of an exe (Properties -> Details)."""
    import ctypes
    from ctypes import wintypes

    version = ctypes.WinDLL("version", use_last_error=True)
    version.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
    version.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    version.GetFileVersionInfoW.restype = wintypes.BOOL
    version.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint)]
    version.VerQueryValueW.restype = wintypes.BOOL
    size = version.GetFileVersionInfoSizeW(exe_path, None)
    if not size:
        return None
    buf = ctypes.create_string_buffer(size)
    if not version.GetFileVersionInfoW(exe_path, 0, size, buf):
        return None
    for lang in ("040904B0", "040904E4", "04090000"):
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        query = "\\StringFileInfo\\%s\\%s" % (lang, key)
        if version.VerQueryValueW(buf, query, ctypes.byref(ptr), ctypes.byref(length)) and ptr.value:
            return ctypes.wstring_at(ptr.value)
    return None


def _check_exe_properties():
    exe = sys.executable
    legal = (exe_version_string(exe, "LegalCopyright") or "").strip()
    company = (exe_version_string(exe, "CompanyName") or "").strip()
    if legal != EXE_LEGAL_COPYRIGHT or company != EXE_COMPANY_NAME:
        raise IntegrityError("The copyright information of the program file was changed")


def _check_debugger():
    if sys.gettrace() is not None:
        raise IntegrityError("Debugging is not permitted")
    if os.environ.get("PYTHONINSPECT") or os.environ.get("PYTHONSTARTUP"):
        raise IntegrityError("Debugger hooks are not permitted")
    if FROZEN:
        try:
            import ctypes

            k32 = ctypes.windll.kernel32
            if k32.IsDebuggerPresent():
                raise IntegrityError("Debugging is not permitted")
            present = ctypes.c_int(0)
            if k32.CheckRemoteDebuggerPresent(k32.GetCurrentProcess(), ctypes.byref(present)) and present.value:
                raise IntegrityError("Debugging is not permitted")
        except IntegrityError:
            raise
        except Exception:
            pass


def verify_integrity():
    try:
        import integrity
    except Exception:
        raise IntegrityError("The integrity manifest is missing or damaged")
    manifest = getattr(integrity, "MANIFEST", None)
    seal = getattr(integrity, "SEAL", "")
    if not isinstance(manifest, dict) or manifest_seal(manifest) != seal:
        raise IntegrityError("The integrity manifest seal is invalid")
    if manifest.get("copyright") != COPYRIGHT or manifest.get("copyright_name") != COPYRIGHT_NAME:
        raise IntegrityError("The copyright notice does not match the protected manifest")
    _check_debugger()
    if FROZEN:
        _check_exe_properties()
    expected_modules = manifest.get("modules") or {}
    for name in PROTECTED_MODULES:
        expected = expected_modules.get(name)
        try:
            actual = module_digest(name)
        except Exception as ex:
            raise IntegrityError("Protected module '%s' could not be loaded: %s" % (name, ex))
        if not expected or actual != expected:
            raise IntegrityError("Code integrity check failed for module '%s'" % name)
    static_dir = runtime_static_dir()
    expected_static = manifest.get("static") or {}
    if not expected_static:
        raise IntegrityError("The static file manifest is empty")
    snapshot = {}
    for rel, digest in expected_static.items():
        safe = _safe_rel(rel)
        if not safe or safe != rel:
            raise IntegrityError("Invalid static manifest entry: %s" % rel)
        path = os.path.join(static_dir, *safe.split("/"))
        if not os.path.isfile(path):
            raise IntegrityError("Required application file is missing: %s" % safe)
        if sha256_file(path) != digest:
            raise IntegrityError("Application file was modified: %s" % safe)
        st = os.stat(path)
        snapshot[safe] = {"dir": static_dir, "path": path, "sha": digest, "mtime": st.st_mtime_ns, "size": st.st_size}
    with _SNAP_LOCK:
        _STATIC_SNAP.clear()
        _STATIC_SNAP.update(snapshot)
    return True


def check_static(static_dir, relpath):
    """Return True when the requested UI file still matches the sealed manifest."""
    rel = _safe_rel(relpath)
    if rel == "":
        rel = "index.html"
    with _SNAP_LOCK:
        rec = _STATIC_SNAP.get(rel)
    if rec is None or os.path.normcase(os.path.abspath(static_dir)) != os.path.normcase(os.path.abspath(rec["dir"])):
        return False
    try:
        st = os.stat(rec["path"])
    except OSError:
        return False
    if st.st_mtime_ns == rec["mtime"] and st.st_size == rec["size"]:
        return True
    try:
        actual = sha256_file(rec["path"])
    except OSError:
        return False
    if actual != rec["sha"]:
        return False
    with _SNAP_LOCK:
        rec["mtime"] = st.st_mtime_ns
        rec["size"] = st.st_size
    return True
