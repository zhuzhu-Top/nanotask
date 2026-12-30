"""Explicit, fail-closed SecretStore backends (keyring / env / encrypted_file) + SecretRedactor."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

SecretBackendKind = Literal["keyring", "env", "encrypted_file"]

SECRET_KEY_MARKERS = (
    "authorization",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "bearer_token",
    "session_token",
    "api_token",
    "id_token",
    "secret",
    "password",
    "passwd",
)

_BEARER_RE = re.compile(r"(?i)\b(bearer\s+)[^\s\"']+")
_KV_SECRET_RE = re.compile(
    r"(?i)\b(authorization|api[_-]?key|access[_-]?token|password|secret|token)"
    r"(\s*[:=]\s*)(?:bearer\s+)?[^\s,\"'}]+"
)


class SecretStoreError(RuntimeError):
    """Raised on any secret backend failure; never silently degrades to plaintext."""


class SecretStore(Protocol):
    def get(self, reference: str) -> str | None: ...

    def set(self, reference: str, value: str) -> None: ...

    def delete(self, reference: str) -> None: ...


class KeyringSecretStore:
    """OS credential store backend (Windows Credential Manager / macOS Keychain / SecretService)."""

    def __init__(self, service: str = "nanotask") -> None:
        self.service = service

    @staticmethod
    def _keyring() -> Any:
        try:
            import keyring
        except ImportError as exc:
            raise SecretStoreError(
                "keyring backend selected, but 'keyring' is not installed. "
                "Install nanotask[keyring] or choose secret_backend='env' / 'encrypted_file'."
            ) from exc
        return keyring

    def get(self, reference: str) -> str | None:
        try:
            value: str | None = self._keyring().get_password(self.service, reference)
            return value
        except Exception as exc:
            raise SecretStoreError(f"OS keyring read failed: {exc}") from exc

    def set(self, reference: str, value: str) -> None:
        if not value:
            raise SecretStoreError("secret value cannot be empty")
        try:
            self._keyring().set_password(self.service, reference, value)
        except Exception as exc:
            raise SecretStoreError(f"OS keyring write failed: {exc}") from exc

    def delete(self, reference: str) -> None:
        try:
            self._keyring().delete_password(self.service, reference)
        except Exception as exc:
            if exc.__class__.__name__ != "PasswordDeleteError":
                raise SecretStoreError(f"OS keyring delete failed: {exc}") from exc


class EnvSecretStore:
    """Read-only environment variable backend for CI, Docker, and headless SSH servers."""

    def __init__(self, prefix: str = "NANOTASK_SECRET_") -> None:
        self.prefix = prefix

    def _env_name(self, reference: str) -> str:
        normalized = re.sub(r"[^A-Za-z0-9]+", "_", reference.removeprefix("secret://")).upper()
        return f"{self.prefix}{normalized}"

    def get(self, reference: str) -> str | None:
        return os.environ.get(self._env_name(reference))

    def set(self, reference: str, value: str) -> None:
        raise SecretStoreError(
            f"env secret backend is read-only; set {self._env_name(reference)} in the environment"
        )

    def delete(self, reference: str) -> None:
        raise SecretStoreError("env secret backend is read-only")


class EncryptedFileSecretStore:
    """Authenticated-encryption file store (PBKDF2-HMAC-SHA256 + AES-256-GCM AEAD)."""

    _VERSION = 2
    _ALG = "aes-256-gcm"
    _KDF = "pbkdf2-sha256"
    _ITERATIONS = 600_000
    _SALT_BYTES = 16
    _NONCE_BYTES = 12
    _KEY_BYTES = 32

    def __init__(self, path: str | Path, *, passphrase: str, iterations: int = _ITERATIONS) -> None:
        if not passphrase:
            raise SecretStoreError("encrypted_file backend requires a non-empty passphrase")
        if iterations < 1:
            raise SecretStoreError("iterations must be positive")
        self.path = Path(path)
        self._passphrase = passphrase.encode("utf-8")
        self._iterations = iterations

    def get(self, reference: str) -> str | None:
        data = self._load_map()
        val = data.get(reference)
        return str(val) if isinstance(val, str) else None

    def set(self, reference: str, value: str) -> None:
        if not value:
            raise SecretStoreError("secret value cannot be empty")
        data = self._load_map()
        data[reference] = value
        self._save_map(data)

    def delete(self, reference: str) -> None:
        data = self._load_map()
        if reference in data:
            del data[reference]
            self._save_map(data)

    def _derive_key(self, salt: bytes, iterations: int) -> bytes:
        return hashlib.pbkdf2_hmac(
            "sha256",
            self._passphrase,
            salt,
            iterations,
            dklen=self._KEY_BYTES,
        )

    @classmethod
    def _build_aad(cls, *, version: int, alg: str, kdf: str, iterations: int) -> bytes:
        return json.dumps(
            {"alg": alg, "iter": iterations, "kdf": kdf, "v": version},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")

    def _load_map(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            envelope = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(envelope, dict):
                raise ValueError("envelope must be a JSON object")
            version = int(envelope["v"])
            alg = str(envelope["alg"])
            kdf = str(envelope["kdf"])
            iterations = int(envelope["iter"])
            if version != self._VERSION or alg != self._ALG or kdf != self._KDF or iterations < 1:
                raise ValueError("unsupported encrypted secret envelope")
            salt = base64.b64decode(envelope["salt"], validate=True)
            nonce = base64.b64decode(envelope["nonce"], validate=True)
            ct = base64.b64decode(envelope["ct"], validate=True)
            if len(salt) != self._SALT_BYTES or len(nonce) != self._NONCE_BYTES:
                raise ValueError("invalid salt or nonce length")
        except Exception as exc:
            raise SecretStoreError("corrupted encrypted secret file") from exc

        key = self._derive_key(salt, iterations)
        aad = self._build_aad(version=version, alg=alg, kdf=kdf, iterations=iterations)
        try:
            pt = AESGCM(key).decrypt(nonce, ct, aad)
        except InvalidTag as exc:
            raise SecretStoreError("invalid passphrase or tampered encrypted secret file") from exc
        except Exception as exc:
            raise SecretStoreError("corrupted encrypted secret file") from exc

        try:
            loaded = json.loads(pt.decode("utf-8"))
        except Exception as exc:
            raise SecretStoreError("invalid decrypted secret payload") from exc
        if not isinstance(loaded, dict):
            raise SecretStoreError("invalid decrypted secret payload")
        return {str(k): str(v) for k, v in loaded.items()}

    def _save_map(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        salt = secrets.token_bytes(self._SALT_BYTES)
        nonce = secrets.token_bytes(self._NONCE_BYTES)
        key = self._derive_key(salt, self._iterations)
        aad = self._build_aad(
            version=self._VERSION,
            alg=self._ALG,
            kdf=self._KDF,
            iterations=self._iterations,
        )
        pt = json.dumps(data, sort_keys=True).encode("utf-8")
        ct = AESGCM(key).encrypt(nonce, pt, aad)
        envelope = {
            "v": self._VERSION,
            "alg": self._ALG,
            "kdf": self._KDF,
            "iter": self._iterations,
            "salt": base64.b64encode(salt).decode("ascii"),
            "nonce": base64.b64encode(nonce).decode("ascii"),
            "ct": base64.b64encode(ct).decode("ascii"),
        }
        payload = json.dumps(envelope, indent=2).encode("utf-8")
        tmp = self.path.with_name(f".{self.path.name}.{secrets.token_hex(6)}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        fd = os.open(tmp, flags, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            if os.name != "nt":
                os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def read_os_generic_credential(target_name: str) -> bytes | None:
    """Read a raw generic credential blob from the OS credential store (Win32 CredReadW / macOS Keychain)."""
    if not target_name.strip():
        raise SecretStoreError("credential target_name cannot be empty")
    if sys.platform == "win32":
        import ctypes.wintypes as wt

        cred_type_generic = 1
        err_not_found = 1168

        class _CredentialW(ctypes.Structure):
            _fields_ = [
                ("Flags", wt.DWORD),
                ("Type", wt.DWORD),
                ("TargetName", wt.LPWSTR),
                ("Comment", wt.LPWSTR),
                ("LastWritten", wt.FILETIME),
                ("CredentialBlobSize", wt.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wt.DWORD),
                ("AttributeCount", wt.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wt.LPWSTR),
                ("UserName", wt.LPWSTR),
            ]

        advapi32: Any = ctypes.WinDLL("advapi32", use_last_error=True)
        advapi32.CredReadW.argtypes = [
            wt.LPCWSTR,
            wt.DWORD,
            wt.DWORD,
            ctypes.POINTER(ctypes.POINTER(_CredentialW)),
        ]
        advapi32.CredReadW.restype = wt.BOOL
        advapi32.CredFree.argtypes = [ctypes.c_void_p]

        pcred = ctypes.POINTER(_CredentialW)()
        if not advapi32.CredReadW(target_name, cred_type_generic, 0, ctypes.byref(pcred)):
            err = ctypes.get_last_error()
            if err == err_not_found:
                return None
            raise SecretStoreError(f"Win32 CredReadW({target_name!r}) failed with error {err}")
        try:
            cred = pcred.contents
            return bytes(ctypes.string_at(cred.CredentialBlob, int(cred.CredentialBlobSize)))
        finally:
            advapi32.CredFree(pcred)

    if sys.platform == "darwin":
        res = subprocess.run(
            ["security", "find-generic-password", "-s", target_name, "-w"],
            capture_output=True,
            check=False,
        )
        if res.returncode == 44:  # errSecItemNotFound
            return None
        if res.returncode != 0:
            raise SecretStoreError(
                f"macOS Keychain lookup for {target_name!r} failed: "
                f"{res.stderr.decode('utf-8', errors='replace').strip()}"
            )
        return res.stdout.rstrip(b"\r\n")

    try:
        import keyring
    except ImportError as exc:
        raise SecretStoreError(
            f"Reading OS credential {target_name!r} on {sys.platform} requires 'keyring'"
        ) from exc
    service, _, account = target_name.partition(":")
    val = keyring.get_password(service, account or target_name)
    return val.encode("utf-8") if isinstance(val, str) else None


def create_secret_store(
    backend: SecretBackendKind,
    *,
    service: str = "nanotask",
    env_prefix: str = "NANOTASK_SECRET_",
    file_path: str | Path | None = None,
    passphrase: str | None = None,
) -> SecretStore:
    if backend == "keyring":
        return KeyringSecretStore(service=service)
    if backend == "env":
        return EnvSecretStore(prefix=env_prefix)
    if backend == "encrypted_file":
        if file_path is None or not passphrase:
            raise SecretStoreError("encrypted_file backend requires file_path and passphrase")
        return EncryptedFileSecretStore(file_path, passphrase=passphrase)
    raise SecretStoreError(f"unsupported secret backend: {backend}")


class SecretRedactor:
    """Scrubs known literal secrets and common credential patterns from strings and nested dicts."""

    def __init__(self, known_secrets: tuple[str, ...] = ()) -> None:
        self._literals = tuple(s for s in known_secrets if len(s) >= 6)

    def redact_text(self, text: str) -> str:
        result = text
        for literal in self._literals:
            if literal in result:
                result = result.replace(literal, "[REDACTED]")
        result = _BEARER_RE.sub(r"\1[REDACTED]", result)
        result = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", result)
        return result

    def redact_value(self, value: Any, *, key: str = "", depth: int = 0) -> Any:
        if depth > 12:
            return "[DEPTH_LIMIT]"
        norm_key = key.casefold().replace("-", "_")
        is_secret_key = (
            norm_key == "token"
            or any(marker in norm_key for marker in SECRET_KEY_MARKERS)
        )
        if is_secret_key and isinstance(value, str):
            return "[REDACTED]"
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, dict):
            return {
                str(k): self.redact_value(v, key=str(k), depth=depth + 1)
                for k, v in value.items()
            }
        if isinstance(value, (list, tuple)):
            return [self.redact_value(item, depth=depth + 1) for item in value]
        return value
