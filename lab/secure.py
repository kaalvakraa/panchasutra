"""Broker keys at rest: on Windows they are encrypted with the Windows Data Protection API (DPAPI) before they are
written to settings.json, so the file alone (copied to another computer or another Windows account, or picked up
by a backup or a sync folder) does not give them away. Only the same Windows user on the same computer can read
them back.

Elsewhere (macOS, Linux) the file is kept readable only by you (mode 600) and the keys are stored as they are;
there is no built-in equivalent that works without extra packages.

An encrypted value is stored as the text "dpapi:" followed by base64."""
import base64
import sys

PREFIX = "dpapi:"
_ENTROPY = b"Panchasutra broker settings v1"
STATE = {"unreadable": 0}          # values that could not be decrypted (another user or computer): asked for again


def available():
    return sys.platform == "win32"


def _blob_type():
    import ctypes
    from ctypes import wintypes

    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    return DATA_BLOB


def _blob(b):
    import ctypes
    DB = _blob_type()
    buf = ctypes.create_string_buffer(b, len(b))
    return DB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _take(out):
    import ctypes
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _protect_bytes(raw):
    import ctypes
    src, _keep1 = _blob(raw)
    ent, _keep2 = _blob(_ENTROPY)
    out = _blob_type()()
    # CRYPTPROTECT_UI_FORBIDDEN (0x1): never show a prompt
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), "Panchasutra", ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):
        raise OSError("CryptProtectData failed")
    return _take(out)


def _unprotect_bytes(raw):
    import ctypes
    src, _keep1 = _blob(raw)
    ent, _keep2 = _blob(_ENTROPY)
    out = _blob_type()()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):
        raise OSError("CryptUnprotectData failed")
    return _take(out)


# swapped out in tests (they run on Linux)
PROTECT = {"fn": _protect_bytes, "unfn": _unprotect_bytes, "on": available}


def is_sealed(v):
    return isinstance(v, str) and v.startswith(PREFIX)


def seal(text):
    """Encrypt one value (when encryption is available; otherwise return it as it is)."""
    if not PROTECT["on"]() or not isinstance(text, str) or not text or is_sealed(text):
        return text
    return PREFIX + base64.b64encode(PROTECT["fn"](text.encode("utf-8"))).decode("ascii")


def open_(value):
    """Decrypt one value. A value that cannot be decrypted comes back empty, so the app asks for it again."""
    if not is_sealed(value):
        return value
    try:
        return PROTECT["unfn"](base64.b64decode(value[len(PREFIX):])).decode("utf-8")
    except Exception:
        STATE["unreadable"] += 1
        return ""
