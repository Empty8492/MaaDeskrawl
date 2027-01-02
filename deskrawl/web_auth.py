"""Local Windows credential storage for the web console's admin account."""
from __future__ import annotations

import base64
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from tempfile import NamedTemporaryFile
import time

if os.name == "nt":
    import msvcrt


USERNAME = "admin"
_FILENAME = "credentials.json"
_MAX_RECORD_SIZE = 4096
_VERSION = 1
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
_PASSWORD = re.compile(rf"[{_ALPHABET}]{{6}}(?:-[{_ALPHABET}]{{6}}){{3}}")
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class CredentialError(RuntimeError):
    """Credentials could not be safely loaded or saved."""


@dataclass(frozen=True, repr=False)
class _Credentials:
    generation: str
    salt: bytes
    verifier: bytes
    protected_password: bytes


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        raise CredentialError("网页控制台凭据需要 Windows 用户保护")

    crypt32 = ctypes.WinDLL("crypt32.dll", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    local_free = kernel32.LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p

    operation = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    blob_pointer = ctypes.POINTER(_DataBlob)
    # The optional description, entropy and prompt pointers are always null.
    operation.argtypes = (
        blob_pointer, ctypes.c_void_p, blob_pointer, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.DWORD, blob_pointer,
    )
    operation.restype = wintypes.BOOL
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(buffer), buffer)
    result = _DataBlob()
    try:
        # DPAPI uses the current Windows user's scope by default.
        if not operation(
            ctypes.byref(source), None, None, None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(result),
        ):
            raise CredentialError("Windows 无法处理网页控制台凭据")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            local_free(result.data)


def _hash_password(password: bytes, salt: bytes) -> bytes:
    # OWASP's 32 MiB scrypt configuration. OpenSSL needs a little extra space.
    return hashlib.scrypt(
        password, salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024 * 1024, dklen=32,
    )


def _serialize(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode("ascii")


def _read(path: Path) -> _Credentials:
    try:
        with path.open("rb") as source:
            raw = source.read(_MAX_RECORD_SIZE + 1)
    except FileNotFoundError:
        raise
    except OSError:
        raise CredentialError("无法读取网页控制台凭据") from None

    try:
        if len(raw) > _MAX_RECORD_SIZE:
            raise ValueError
        record = json.loads(raw)
        if not isinstance(record, dict) or set(record) != {
            "version", "generation", "salt", "verifier", "protected_password", "checksum",
        }:
            raise ValueError
        # Detect accidental changes even when the damaged JSON is still well formed.
        checksum = record.pop("checksum")
        if not secrets.compare_digest(checksum, hashlib.sha256(_serialize(record)).hexdigest()):
            raise ValueError
        if type(record["version"]) is not int or record["version"] != _VERSION:
            raise ValueError

        generation_id = record["generation"]
        salt = bytes.fromhex(record["salt"])
        verifier = bytes.fromhex(record["verifier"])
        protected_password = base64.b64decode(record["protected_password"], validate=True)
        if not re.fullmatch(r"[0-9a-f]{32}", generation_id):
            raise ValueError
        if len(salt) != 16 or len(verifier) != 32 or not protected_password:
            raise ValueError
    except (TypeError, ValueError, RecursionError):
        raise CredentialError("网页控制台凭据文件已损坏或版本不受支持") from None
    return _Credentials(generation_id, salt, verifier, protected_password)


def _require(directory: Path) -> _Credentials:
    try:
        return _read(directory / _FILENAME)
    except FileNotFoundError:
        raise CredentialError("网页控制台凭据尚未初始化") from None


@contextmanager
def _write_lock(directory: Path):
    if os.name != "nt":
        raise CredentialError("网页控制台凭据需要 Windows 用户保护")
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "credentials.lock").open("a+b") as lock:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            yield
    except OSError:
        raise CredentialError("无法写入网页控制台凭据") from None


def _write_new(path: Path) -> None:
    password = "-".join(
        "".join(secrets.choice(_ALPHABET) for _ in range(6)) for _ in range(4)
    ).encode("ascii")
    salt = secrets.token_bytes(16)
    record = {
        "version": _VERSION,
        "generation": secrets.token_hex(16),
        "salt": salt.hex(),
        "verifier": _hash_password(password, salt).hex(),
        "protected_password": base64.b64encode(_dpapi(password, protect=True)).decode("ascii"),
    }
    record["checksum"] = hashlib.sha256(_serialize(record)).hexdigest()

    temp_path = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".credentials-", suffix=".tmp", delete=False) as temp:
            temp_path = Path(temp.name)
            temp.write(_serialize(record))
            temp.flush()
            os.fsync(temp.fileno())
        for attempt in range(6):
            try:
                temp_path.replace(path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.025)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def ensure(directory: Path) -> None:
    """Initialize the store once, preserving existing credentials."""
    path = directory / _FILENAME
    with _write_lock(directory):
        try:
            _read(path)
        except FileNotFoundError:
            _write_new(path)


def verify(directory: Path, password: str) -> bool:
    """Validate a login using its salted verifier."""
    credentials = _require(directory)
    if not isinstance(password, str) or not _PASSWORD.fullmatch(password):
        return False
    candidate = _hash_password(password.encode("ascii"), credentials.salt)
    return secrets.compare_digest(candidate, credentials.verifier)


def reveal(directory: Path) -> str:
    """Decrypt the current password for an explicit local operator request."""
    credentials = _require(directory)
    plaintext = _dpapi(credentials.protected_password, protect=False)
    try:
        password = plaintext.decode("ascii")
    except UnicodeDecodeError:
        raise CredentialError("保存的网页控制台密码无法校验") from None
    if not _PASSWORD.fullmatch(password) or not secrets.compare_digest(
        _hash_password(plaintext, credentials.salt), credentials.verifier,
    ):
        raise CredentialError("保存的网页控制台密码无法校验")
    return password


def rotate(directory: Path) -> None:
    """Replace valid credentials and invalidate their session generation."""
    with _write_lock(directory):
        _require(directory)
        _write_new(directory / _FILENAME)


def generation(directory: Path) -> str:
    """Read the nonsecret identifier that binds sessions to current credentials."""
    return _require(directory).generation
