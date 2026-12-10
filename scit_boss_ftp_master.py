#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
===============================================================================
 SC-IT BOSS FTP TRANSFER MASTER  v1.0.0
 Advanced Website-to-Website FTP / FTPS File Transfer Software
 Developer : CHOWDHURY-VAI
 GitHub    : https://github.com/chowdhuryvai
 Websites  : www.softkeybazar.com | www.crackybay.com | www.scitboss.com
-------------------------------------------------------------------------------
 HONEST CAPABILITY NOTES:
 1. Direct FXP needs BOTH servers to allow third-party data connections.
    Most shared cPanel hosts DISABLE FXP. The app ATTEMPTS FXP, detects
    refusal, and automatically falls back to a streaming relay.
 2. Streaming relay pipes SOURCE -> small memory buffer -> DESTINATION in
    chunks. Nothing is written to your disk. Whole files never fit in RAM.
 3. SFTP support needs the optional "paramiko" package. FTP and FTPS work
    with Python standard library alone.
 4. Credential encryption uses Windows DPAPI via ctypes. Off-Windows or if
    DPAPI is unavailable, passwords are OBFUSCATED, not encrypted; the
    Settings page says so plainly.
 5. FTP alone CANNOT migrate a MySQL database. The WordPress assistant
    copies files only and documents the database steps.

 RUN :   python scit_boss_ftp_master.py
===============================================================================
"""

from __future__ import annotations

import base64
import csv
import ftplib
import hashlib
import io
import json
import logging
import os
import posixpath
import queue
import re
import socket
import ssl
import sys
import tempfile
import threading
import time
import traceback
import uuid
import webbrowser
from datetime import datetime

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

try:
    import paramiko  # type: ignore
    PARAMIKO_AVAILABLE = True
except Exception:
    paramiko = None  # type: ignore
    PARAMIKO_AVAILABLE = False


# =========================================================================== #
# 1. CONSTANTS
# =========================================================================== #

APP_NAME = "SC-IT BOSS FTP TRANSFER MASTER"
APP_SHORT = "SC-IT BOSS FTP"
APP_VERSION = "1.0.0"
DEVELOPER = "CHOWDHURY-VAI"
GITHUB_URL = "https://github.com/chowdhuryvai"
SITE_LINKS = [
    ("www.softkeybazar.com", "https://www.softkeybazar.com"),
    ("www.crackybay.com", "https://www.crackybay.com"),
    ("www.scitboss.com", "https://www.scitboss.com"),
]

CONN_FTP = "FTP"
CONN_FTPS_EXPLICIT = "Explicit FTPS"
CONN_FTPS_IMPLICIT = "Implicit FTPS"
CONN_SFTP = "SFTP"
CONN_TYPES = [CONN_FTP, CONN_FTPS_EXPLICIT, CONN_FTPS_IMPLICIT, CONN_SFTP]

DEFAULT_PORTS = {CONN_FTP: 21, CONN_FTPS_EXPLICIT: 21,
                 CONN_FTPS_IMPLICIT: 990, CONN_SFTP: 22}

MODE_AUTO = "auto"
MODE_FXP = "fxp"
MODE_RELAY = "relay"
MODE_LABELS = {
    MODE_AUTO: "Auto (try Direct FXP, fall back to Streaming Relay)",
    MODE_FXP: "Direct FXP only (fail if unsupported)",
    MODE_RELAY: "Streaming Relay only",
}

PRESETS = {
    "Entire website": {"sub": "", "exts": None},
    "Selected folders / files (use File Manager)": {"sub": "", "exts": None},
    "WordPress website (all files)": {"sub": "", "exts": None},
    "WordPress: wp-content": {"sub": "wp-content", "exts": None},
    "WordPress: themes": {"sub": "wp-content/themes", "exts": None},
    "WordPress: plugins": {"sub": "wp-content/plugins", "exts": None},
    "WordPress: uploads": {"sub": "wp-content/uploads", "exts": None},
    "Images only": {"sub": "", "exts": [".jpg", ".jpeg", ".png", ".gif", ".webp",
                                        ".svg", ".ico", ".bmp", ".avif", ".tiff"]},
    "HTML / PHP / CSS / JS only": {"sub": "", "exts": [".html", ".htm", ".php",
                                                       ".css", ".js", ".json",
                                                       ".xml", ".txt"]},
    "ZIP / archive files only": {"sub": "", "exts": [".zip", ".tar", ".gz",
                                                     ".tgz", ".bz2", ".7z", ".rar"]},
}

EXISTING_SKIP = "skip"
EXISTING_OVERWRITE = "overwrite"
EXISTING_RESUME = "resume"

DEFAULT_SETTINGS = {
    "default_port": 21,
    "chunk_size": 65536,
    "max_retries": 3,
    "timeout": 30,
    "fxp_timeout": 900,
    "passive": True,
    "verify_tls": True,
    "theme": "dark",
    "existing_action": EXISTING_SKIP,
    "transfer_mode": MODE_AUTO,
    "verify_transfer": True,
    "save_passwords": True,
    "exclude": "*.log,*.tmp,*.lock,.git/*,.svn/*,wp-content/cache/*",
}

CHUNK_CHOICES = [("32 KB", 32768), ("64 KB", 65536), ("128 KB", 131072),
                 ("256 KB", 262144), ("512 KB", 524288), ("1 MB", 1048576)]

MAX_SCAN_DEPTH = 40


# =========================================================================== #
# 2. THEME
# =========================================================================== #

DARK = {
    "bg": "#121821", "panel": "#1a2230", "card": "#202b3c", "card2": "#26334a",
    "border": "#2e3d55", "text": "#e9eef7", "muted": "#93a3ba",
    "blue": "#2d81f7", "blue_dark": "#1f66cc",
    "orange": "#ff8c1a", "orange_dark": "#d9740f",
    "white": "#ffffff", "ok": "#2ecc71", "warn": "#f1c40f", "err": "#e74c3c",
    "row_alt": "#1e2838", "sel": "#2d81f7",
}
LIGHT = {
    "bg": "#f2f5fa", "panel": "#ffffff", "card": "#ffffff", "card2": "#eef2f8",
    "border": "#d4dce8", "text": "#17202e", "muted": "#5d6b80",
    "blue": "#1f66cc", "blue_dark": "#174f9e",
    "orange": "#e07b0d", "orange_dark": "#b86208",
    "white": "#ffffff", "ok": "#1e9e58", "warn": "#c89a06", "err": "#c0392b",
    "row_alt": "#f6f8fc", "sel": "#1f66cc",
}

FONT = "Segoe UI" if sys.platform == "win32" else "DejaVu Sans"
FONT_MONO = "Consolas" if sys.platform == "win32" else "DejaVu Sans Mono"


# =========================================================================== #
# 3. PATHS, LOGGING, SECRET REDACTION
# =========================================================================== #

def app_data_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    path = os.path.join(base, "SCITBossFTPMaster")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        path = os.path.join(tempfile.gettempdir(), "SCITBossFTPMaster")
        os.makedirs(path, exist_ok=True)
    return path


DATA_DIR = app_data_dir()
CONN_FILE = os.path.join(DATA_DIR, "connections.json")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
LOG_FILE = os.path.join(DATA_DIR, "application.log")


class SecretRedactor(logging.Filter):
    _secrets = set()
    _lock = threading.Lock()

    @classmethod
    def register(cls, secret):
        if secret and isinstance(secret, str) and len(secret) >= 3:
            with cls._lock:
                cls._secrets.add(secret)

    def filter(self, record):
        try:
            msg = record.getMessage()
        except Exception:
            return True
        with SecretRedactor._lock:
            secrets = list(SecretRedactor._secrets)
        changed = False
        for s in secrets:
            if s in msg:
                msg = msg.replace(s, "********")
                changed = True
        if changed:
            record.msg = msg
            record.args = ()
        return True


def setup_logging():
    logger = logging.getLogger("scitboss")
    logger.setLevel(logging.INFO)
    logger.handlers = []
    try:
        handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    except Exception:
        handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    handler.addFilter(SecretRedactor())
    logger.addHandler(handler)
    return logger


LOG = setup_logging()


# =========================================================================== #
# 4. CREDENTIAL VAULT
# =========================================================================== #

_DPAPI_READY = False
_ENTROPY = b"SC-IT-BOSS-FTP-TRANSFER-MASTER-v1"

if sys.platform == "win32":
    try:
        import ctypes
        from ctypes import wintypes

        class _DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]

        _crypt32 = ctypes.windll.crypt32
        _kernel32 = ctypes.windll.kernel32
        _crypt32.CryptProtectData.restype = wintypes.BOOL
        _crypt32.CryptUnprotectData.restype = wintypes.BOOL
        _DPAPI_READY = True
    except Exception:
        _DPAPI_READY = False


def _blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def dpapi_protect(raw: bytes) -> bytes:
    bin_in, _k1 = _blob(raw)
    ent, _k2 = _blob(_ENTROPY)
    out = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(ctypes.byref(bin_in), "SCITBOSS",
                                   ctypes.byref(ent), None, None, 0,
                                   ctypes.byref(out))
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kernel32.LocalFree(out.pbData)


def dpapi_unprotect(raw: bytes) -> bytes:
    bin_in, _k1 = _blob(raw)
    ent, _k2 = _blob(_ENTROPY)
    out = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(ctypes.byref(bin_in), None,
                                     ctypes.byref(ent), None, None, 0,
                                     ctypes.byref(out))
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        _kernel32.LocalFree(out.pbData)


class CredentialVault:
    def __init__(self):
        self.dpapi = False
        if _DPAPI_READY:
            try:
                probe = dpapi_protect(b"probe")
                self.dpapi = dpapi_unprotect(probe) == b"probe"
            except Exception:
                self.dpapi = False
        seed = (os.environ.get("COMPUTERNAME", "") + "|" +
                os.environ.get("USERNAME", "") + "|SCITBOSS").encode("utf-8")
        self._key = hashlib.sha256(seed).digest()

    @property
    def mode(self) -> str:
        return "Windows DPAPI encryption (per user account)" if self.dpapi \
            else "Local obfuscation only (NOT encryption)"

    @property
    def is_strong(self) -> bool:
        return self.dpapi

    def _xor(self, data: bytes) -> bytes:
        k = self._key
        return bytes(b ^ k[i % len(k)] for i, b in enumerate(data))

    def protect(self, plaintext: str) -> str:
        if not plaintext:
            return ""
        raw = plaintext.encode("utf-8")
        if self.dpapi:
            try:
                return "dpapi:" + base64.b64encode(dpapi_protect(raw)).decode("ascii")
            except Exception as exc:
                LOG.warning("DPAPI protect failed, using obfuscation: %s", exc)
        return "obf:" + base64.b64encode(self._xor(raw)).decode("ascii")

    def unprotect(self, token: str) -> str:
        if not token:
            return ""
        try:
            if token.startswith("dpapi:"):
                return dpapi_unprotect(base64.b64decode(token[6:])).decode("utf-8")
            if token.startswith("obf:"):
                return self._xor(base64.b64decode(token[4:])).decode("utf-8")
        except Exception as exc:
            LOG.warning("Could not read stored credential: %s", exc)
            return ""
        return ""


# =========================================================================== #
# 5. PROFILES, SETTINGS, HISTORY
# =========================================================================== #

class ConnectionProfile:
    def __init__(self, **kw):
        self.id = kw.get("id") or uuid.uuid4().hex[:12]
        self.name = kw.get("name", "")
        self.domain = kw.get("domain", "")
        self.host = kw.get("host", "")
        self.username = kw.get("username", "")
        self.password = kw.get("password", "")
        self.port = int(kw.get("port") or 21)
        self.conn_type = kw.get("conn_type", CONN_FTP)
        self.remote_dir = kw.get("remote_dir", "/public_html/")
        self.passive = bool(kw.get("passive", True))
        self.timeout = int(kw.get("timeout") or 30)
        self.verify_tls = bool(kw.get("verify_tls", True))
        self.save_password = bool(kw.get("save_password", True))

    @property
    def label(self) -> str:
        return "%s  (%s)" % (self.name or self.host, self.host)

    def to_dict(self, vault: CredentialVault) -> dict:
        return {
            "id": self.id, "name": self.name, "domain": self.domain,
            "host": self.host, "username": self.username,
            "password": vault.protect(self.password) if self.save_password else "",
            "port": self.port, "conn_type": self.conn_type,
            "remote_dir": self.remote_dir, "passive": self.passive,
            "timeout": self.timeout, "verify_tls": self.verify_tls,
            "save_password": self.save_password,
        }

    @staticmethod
    def from_dict(d: dict, vault: CredentialVault) -> "ConnectionProfile":
        p = ConnectionProfile(**{k: v for k, v in d.items() if k != "password"})
        p.password = vault.unprotect(d.get("password", ""))
        SecretRedactor.register(p.password)
        return p


class ProfileStore:
    def __init__(self, vault: CredentialVault):
        self.vault = vault
        self.profiles = []
        self.load()

    def load(self):
        self.profiles = []
        if not os.path.exists(CONN_FILE):
            return
        try:
            with open(CONN_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            for item in data.get("connections", []):
                self.profiles.append(ConnectionProfile.from_dict(item, self.vault))
        except Exception as exc:
            LOG.error("Failed to load connections: %s", exc)

    def save(self):
        try:
            payload = {"version": APP_VERSION,
                       "connections": [p.to_dict(self.vault) for p in self.profiles]}
            tmp = CONN_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2)
            os.replace(tmp, CONN_FILE)
        except Exception as exc:
            LOG.error("Failed to save connections: %s", exc)
            raise

    def upsert(self, profile: ConnectionProfile):
        for i, p in enumerate(self.profiles):
            if p.id == profile.id:
                self.profiles[i] = profile
                break
        else:
            self.profiles.append(profile)
        self.save()

    def delete(self, pid: str):
        self.profiles = [p for p in self.profiles if p.id != pid]
        self.save()

    def get(self, pid: str):
        for p in self.profiles:
            if p.id == pid:
                return p
        return None

    def by_label(self, label: str):
        for p in self.profiles:
            if p.label == label:
                return p
        return None

    def labels(self):
        return [p.label for p in self.profiles]


class SettingsStore:
    def __init__(self):
        self.data = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self):
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
                    stored = json.load(fh)
                for k, v in stored.items():
                    if k in self.data:
                        self.data[k] = v
            except Exception as exc:
                LOG.error("Failed to load settings: %s", exc)

    def save(self):
        try:
            with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.data, fh, indent=2)
        except Exception as exc:
            LOG.error("Failed to save settings: %s", exc)
            raise

    def get(self, key, default=None):
        return self.data.get(key, DEFAULT_SETTINGS.get(key, default))

    def set(self, key, value):
        self.data[key] = value


class HistoryStore:
    def __init__(self):
        self.records = []
        self.load()

    def load(self):
        if os.path.exists(HISTORY_FILE):
            try:
                with open(HISTORY_FILE, "r", encoding="utf-8") as fh:
                    self.records = json.load(fh).get("records", [])
            except Exception as exc:
                LOG.error("Failed to load history: %s", exc)
                self.records = []

    def save(self):
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as fh:
                json.dump({"records": self.records[-500:]}, fh, indent=2)
        except Exception as exc:
            LOG.error("Failed to save history: %s", exc)

    def add(self, record: dict):
        self.records.append(record)
        self.save()

    def clear(self):
        self.records = []
        self.save()


# =========================================================================== #
# 6. HELPERS
# =========================================================================== #

def human_bytes(num) -> str:
    try:
        num = float(num or 0)
    except Exception:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(num) < 1024.0:
            return ("%.0f %s" % (num, unit)) if unit == "B" else ("%.2f %s" % (num, unit))
        num /= 1024.0
    return "%.2f PB" % num


def human_time(seconds) -> str:
    try:
        seconds = int(max(0, seconds))
    except Exception:
        return "--:--"
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return "%dh %02dm %02ds" % (h, m, s)
    if m:
        return "%dm %02ds" % (m, s)
    return "%ds" % s


def now_stamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def norm_remote(path: str) -> str:
    if not path:
        return "/"
    path = path.replace("\\", "/").strip()
    absolute = path.startswith("/")
    parts = []
    for seg in path.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    out = "/".join(parts)
    return ("/" + out) if absolute else (out or "/")


def safe_join(root: str, relative: str) -> str:
    rel = (relative or "").replace("\\", "/")
    parts = []
    for seg in rel.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            raise ValueError("Unsafe path rejected (contains '..'): %s" % relative)
        parts.append(seg)
    root = norm_remote(root)
    if not parts:
        return root
    if root.endswith("/"):
        return root + "/".join(parts)
    return root + "/" + "/".join(parts)


def friendly_error(exc: Exception) -> str:
    if isinstance(exc, TransferAbort):
        return "Transfer cancelled by user."
    if isinstance(exc, FXPUnsupported):
        return "Direct FXP is not supported or not permitted: %s" % exc
    if isinstance(exc, socket.gaierror):
        return ("DNS resolution failed. The FTP host name could not be found. "
                "Check the host spelling, or use the server IP address.")
    if isinstance(exc, ConnectionRefusedError):
        return ("Connection refused. The server rejected the connection on that "
                "port. Check the port number and whether FTP is enabled.")
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return ("Connection timed out. The server did not answer in time. "
                "Try a longer timeout, or switch Passive Mode on/off.")
    if isinstance(exc, ssl.SSLCertVerificationError):
        return ("TLS certificate verification failed. Most shared hosts use a "
                "certificate that does not match the FTP host name. Either use "
                "the correct certificate host name, or untick 'Verify TLS "
                "certificate' for this connection (less secure).")
    if isinstance(exc, ssl.SSLError):
        return ("TLS error: %s. The server may not support FTPS on this port, or "
                "may need Implicit FTPS on port 990." % exc)
    if isinstance(exc, ftplib.error_perm):
        text = str(exc)
        code = text[:3]
        if code == "530":
            return ("Login failed (530). The FTP username or password is wrong, "
                    "or the account is not allowed to log in from your IP.")
        if code == "550":
            return "Permission denied or path not found (550): %s" % text
        if code == "552":
            return ("Disk quota or storage limit exceeded on the server (552): %s" % text)
        if code == "553":
            return "The server refused the file name or write location (553): %s" % text
        return "Server refused the command: %s" % text
    if isinstance(exc, ftplib.error_temp):
        text = str(exc)
        if text[:3] == "421":
            return ("Server closed the connection (421). Too many sessions, or the "
                    "connection was idle too long. Reconnect and try again.")
        if text[:3] == "452":
            return ("Not enough storage space on the server (452). Free disk space "
                    "on the destination hosting account.")
        return "Temporary server error: %s" % text
    if isinstance(exc, ftplib.error_proto):
        return "The server sent an unexpected protocol reply: %s" % exc
    if isinstance(exc, EOFError):
        return "Connection interrupted. The server closed the control connection."
    if isinstance(exc, FileNotFoundError):
        return "File not found: %s" % exc
    if isinstance(exc, PermissionError):
        return "Permission denied: %s" % exc
    if isinstance(exc, OSError):
        return "Network or file system error: %s" % exc
    return str(exc) or exc.__class__.__name__


def match_exclude(relpath: str, patterns) -> bool:
    import fnmatch
    rel = relpath.replace("\\", "/")
    base = posixpath.basename(rel)
    for pat in patterns:
        pat = pat.strip()
        if not pat:
            continue
        if fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(base, pat):
            return True
        if pat.endswith("/*") and rel.startswith(pat[:-2] + "/"):
            return True
    return False


# =========================================================================== #
# 7. EXCEPTIONS AND TRANSFER CONTROL
# =========================================================================== #

class TransferAbort(Exception):
    pass


class FXPUnsupported(Exception):
    pass


class BackendError(Exception):
    pass


class TransferControl:
    def __init__(self):
        self.pause_event = threading.Event()
        self.pause_event.set()
        self.cancel_event = threading.Event()

    def pause(self):
        self.pause_event.clear()

    def resume(self):
        self.pause_event.set()

    def cancel(self):
        self.cancel_event.set()
        self.pause_event.set()

    @property
    def paused(self) -> bool:
        return not self.pause_event.is_set()

    def checkpoint(self):
        while not self.pause_event.wait(0.2):
            if self.cancel_event.is_set():
                raise TransferAbort("Cancelled")
        if self.cancel_event.is_set():
            raise TransferAbort("Cancelled")


# =========================================================================== #
# 8. REMOTE ENTRY + LIST PARSING
# =========================================================================== #

class RemoteEntry:
    __slots__ = ("name", "is_dir", "size", "mtime", "is_link")

    def __init__(self, name, is_dir=False, size=0, mtime="", is_link=False):
        self.name = name
        self.is_dir = bool(is_dir)
        self.size = int(size or 0)
        self.mtime = mtime or ""
        self.is_link = bool(is_link)


_DOS_RE = re.compile(
    r"^(\d{2}-\d{2}-\d{2,4})\s+(\d{1,2}:\d{2}(?:\s*[AaPp][Mm])?)\s+(<DIR>|\d+)\s+(.+)$")


def parse_list_line(line: str):
    line = line.rstrip("\r\n")
    if not line.strip():
        return None
    m = _DOS_RE.match(line.strip())
    if m:
        date, tm, size, name = m.groups()
        is_dir = size.upper() == "<DIR>"
        return RemoteEntry(name.strip(), is_dir, 0 if is_dir else int(size),
                           "%s %s" % (date, tm), False)
    if line[0] in "-dlbcps":
        parts = line.split(None, 8)
        if len(parts) >= 9:
            perm = parts[0]
            try:
                size = int(parts[4])
            except Exception:
                size = 0
            name = parts[8]
            is_link = perm.startswith("l")
            if is_link and " -> " in name:
                name = name.split(" -> ")[0]
            mtime = " ".join(parts[5:8])
            return RemoteEntry(name.strip(), perm.startswith("d"), size, mtime, is_link)
    return None


# =========================================================================== #
# 9. IMPLICIT FTPS SUPPORT
# =========================================================================== #

class ImplicitFTP_TLS(ftplib.FTP_TLS):
    def __init__(self, *args, **kwargs):
        self._sock = None
        super().__init__(*args, **kwargs)

    @property
    def sock(self):
        return self._sock

    @sock.setter
    def sock(self, value):
        if value is not None and not isinstance(value, ssl.SSLSocket):
            value = self.context.wrap_socket(value, server_hostname=self.host)
        self._sock = value


def build_ssl_context(verify: bool) -> ssl.SSLContext:
    if verify:
        ctx = ssl.create_default_context()
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
    else:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    try:
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    except Exception:
        pass
    return ctx


# =========================================================================== #
# 10. STREAMING PIPE
# =========================================================================== #

class FTPReadStream:
    def __init__(self, backend, remote_path, offset=0, chunk=65536,
                 control: TransferControl = None, max_chunks=24):
        self.backend = backend
        self.path = remote_path
        self.offset = int(offset or 0)
        self.chunk = int(chunk)
        self.control = control
        self._q = queue.Queue(maxsize=max_chunks)
        self._buf = b""
        self._error = None
        self._eof = False
        self._closed = False
        self.bytes_read = 0
        self._thread = threading.Thread(target=self._pump, daemon=True,
                                        name="relay-read")
        self._thread.start()

    def _pump(self):
        try:
            self.backend.ftp.voidcmd("TYPE I")
            self.backend.ftp.retrbinary(
                "RETR " + self.path, self._feed, blocksize=self.chunk,
                rest=self.offset if self.offset > 0 else None)
        except Exception as exc:
            self._error = exc
        finally:
            try:
                self._q.put(None, timeout=30)
            except Exception:
                pass

    def _feed(self, data: bytes):
        if self._closed:
            raise TransferAbort("Reader closed")
        if self.control:
            self.control.checkpoint()
        while True:
            try:
                self._q.put(data, timeout=1)
                return
            except queue.Full:
                if self._closed:
                    raise TransferAbort("Reader closed")
                if self.control and self.control.cancel_event.is_set():
                    raise TransferAbort("Cancelled")

    def read(self, size=-1):
        if size is None or size < 0:
            size = 1 << 30
        while not self._buf and not self._eof:
            item = self._q.get()
            if item is None:
                self._eof = True
                if self._error:
                    raise self._error
                break
            self._buf += item
        if not self._buf:
            if self._error:
                raise self._error
            return b""
        out, self._buf = self._buf[:size], self._buf[size:]
        self.bytes_read += len(out)
        return out

    def close(self):
        self._closed = True
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        if self._thread.is_alive():
            self._thread.join(timeout=5)


class LocalFileStream:
    def __init__(self, path, control=None, progress=None):
        self.fh = open(path, "rb")
        self.control = control
        self.progress = progress

    def read(self, size=-1):
        if self.control:
            self.control.checkpoint()
        data = self.fh.read(size)
        if data and self.progress:
            self.progress(len(data))
        return data

    def close(self):
        try:
            self.fh.close()
        except Exception:
            pass


# =========================================================================== #
# 11. BACKENDS
# =========================================================================== #

class RemoteBackend:
    kind = "base"

    def __init__(self, profile: ConnectionProfile, label=""):
        self.profile = profile
        self.label = label or profile.name or profile.host
        self.connected = False
        self.server_banner = ""
        self.features = set()

    def connect(self): raise NotImplementedError
    def close(self): raise NotImplementedError
    def pwd(self): raise NotImplementedError
    def listdir(self, path): raise NotImplementedError
    def size(self, path): raise NotImplementedError
    def isdir(self, path): raise NotImplementedError
    def makedirs(self, path): raise NotImplementedError
    def rename(self, src, dst): raise NotImplementedError
    def delete_file(self, path): raise NotImplementedError
    def remove_dir(self, path): raise NotImplementedError

    def open_read_stream(self, path, offset=0, chunk=65536, control=None):
        raise NotImplementedError

    def write_stream(self, path, stream, chunk=65536, control=None, offset=0, progress=None):
        raise NotImplementedError

    def read_small_file(self, path, max_bytes=262144): raise NotImplementedError

    def exists(self, path):
        try:
            if self.size(path) is not None:
                return True
        except Exception:
            pass
        try:
            return self.isdir(path)
        except Exception:
            return False

    def describe(self):
        return "%s @ %s:%s (%s)" % (self.profile.username, self.profile.host,
                                    self.profile.port, self.profile.conn_type)

    def keepalive(self):
        return True

    def reconnect(self):
        self.close()
        self.connect()


class FTPBackend(RemoteBackend):
    kind = "ftp"

    def __init__(self, profile: ConnectionProfile, label=""):
        super().__init__(profile, label)
        self.ftp = None
        self.lock = threading.RLock()
        self.use_mlsd = False
        self._dir_cache = set()
        self.tls = profile.conn_type in (CONN_FTPS_EXPLICIT, CONN_FTPS_IMPLICIT)

    def connect(self):
        p = self.profile
        SecretRedactor.register(p.password)
        timeout = max(5, int(p.timeout or 30))
        port = int(p.port or DEFAULT_PORTS.get(p.conn_type, 21))
        LOG.info("Connecting %s to %s:%s as %s (%s)", self.label, p.host, port,
                 p.username, p.conn_type)
        if p.conn_type == CONN_FTPS_IMPLICIT:
            ctx = build_ssl_context(p.verify_tls)
            self.ftp = ImplicitFTP_TLS(context=ctx, timeout=timeout)
            self.ftp.connect(p.host, port)
            self.ftp.login(p.username, p.password)
            self.ftp.prot_p()
        elif p.conn_type == CONN_FTPS_EXPLICIT:
            ctx = build_ssl_context(p.verify_tls)
            self.ftp = ftplib.FTP_TLS(context=ctx, timeout=timeout)
            self.ftp.connect(p.host, port)
            self.ftp.auth()
            self.ftp.login(p.username, p.password)
            self.ftp.prot_p()
        else:
            self.ftp = ftplib.FTP(timeout=timeout)
            self.ftp.connect(p.host, port)
            self.ftp.login(p.username, p.password)
        self.ftp.set_pasv(bool(p.passive))
        self.server_banner = (self.ftp.getwelcome() or "").strip()
        self._load_features()
        if "UTF8" in self.features:
            try:
                self.ftp.sendcmd("OPTS UTF8 ON")
                self.ftp.encoding = "utf-8"
            except Exception:
                pass
        self.connected = True
        LOG.info("%s connected. Banner: %s", self.label, self.server_banner[:120])
        return True

    def _load_features(self):
        self.features = set()
        try:
            resp = self.ftp.sendcmd("FEAT")
            for line in resp.splitlines()[1:]:
                token = line.strip().split(" ")[0].upper()
                if token and not token.startswith("211"):
                    self.features.add(token)
        except Exception:
            pass
        self.use_mlsd = "MLSD" in self.features

    def close(self):
        if not self.ftp:
            return
        try:
            self.ftp.quit()
        except Exception:
            try:
                self.ftp.close()
            except Exception:
                pass
        self.connected = False
        self.ftp = None

    def reconnect(self):
        self.close()
        self._dir_cache = set()
        self.connect()

    def keepalive(self):
        try:
            with self.lock:
                self.ftp.voidcmd("NOOP")
            return True
        except Exception:
            return False

    def pwd(self):
        with self.lock:
            return self.ftp.pwd()

    def _cwd(self, path):
        self.ftp.cwd(norm_remote(path))

    def chdir(self, path):
        with self.lock:
            self._cwd(path)
            return self.ftp.pwd()

    def listdir(self, path):
        path = norm_remote(path)
        entries = []
        lines = []
        with self.lock:
            self._cwd(path)
            if self.use_mlsd:
                try:
                    for name, facts in self.ftp.mlsd("."):
                        if name in (".", ".."):
                            continue
                        ftype = (facts.get("type") or "").lower()
                        if ftype in ("cdir", "pdir"):
                            continue
                        is_dir = ftype == "dir"
                        is_link = "slink" in ftype or ftype == "link"
                        raw = facts.get("modify", "")
                        mtime = raw
                        if len(raw) >= 14 and raw.isdigit():
                            mtime = "%s-%s-%s %s:%s" % (raw[0:4], raw[4:6], raw[6:8],
                                                        raw[8:10], raw[10:12])
                        size = 0
                        try:
                            size = int(facts.get("size", 0) or 0)
                        except Exception:
                            size = 0
                        entries.append(RemoteEntry(name, is_dir, size, mtime, is_link))
                    entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
                    return entries
                except Exception as exc:
                    LOG.info("MLSD failed on %s, falling back to LIST: %s", self.label, exc)
                    self.use_mlsd = False
                    entries = []
            self.ftp.retrlines("LIST", lines.append)
        for line in lines:
            entry = parse_list_line(line)
            if entry and entry.name not in (".", ".."):
                entries.append(entry)
        entries.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return entries

    def size(self, path):
        path = norm_remote(path)
        try:
            with self.lock:
                self.ftp.voidcmd("TYPE I")
                return self.ftp.size(path)
        except ftplib.error_perm:
            return None
        except Exception:
            return None

    def isdir(self, path):
        path = norm_remote(path)
        with self.lock:
            try:
                current = self.ftp.pwd()
            except Exception:
                current = None
            try:
                self.ftp.cwd(path)
                ok = True
            except Exception:
                ok = False
            if current:
                try:
                    self.ftp.cwd(current)
                except Exception:
                    pass
        return ok

    def makedirs(self, path):
        path = norm_remote(path)
        if path in ("/", ""):
            return
        parts = [p for p in path.split("/") if p]
        built = "/" if path.startswith("/") else ""
        with self.lock:
            for part in parts:
                built = (built + part) if built.endswith("/") else (built + "/" + part)
                if not built.startswith("/") and built == part:
                    built = part
                if built in self._dir_cache:
                    continue
                try:
                    self.ftp.mkd(built)
                    LOG.info("%s created directory %s", self.label, built)
                except ftplib.error_perm as exc:
                    text = str(exc)
                    if text[:3] not in ("550", "521", "553"):
                        raise
                self._dir_cache.add(built)

    def mkdir(self, path):
        with self.lock:
            self.ftp.mkd(norm_remote(path))

    def rename(self, src, dst):
        with self.lock:
            self.ftp.rename(norm_remote(src), norm_remote(dst))

    def delete_file(self, path):
        with self.lock:
            self.ftp.delete(norm_remote(path))

    def remove_dir(self, path):
        with self.lock:
            self.ftp.rmd(norm_remote(path))

    def open_read_stream(self, path, offset=0, chunk=65536, control=None):
        return FTPReadStream(self, norm_remote(path), offset=offset, chunk=chunk,
                             control=control)

    def write_stream(self, path, stream, chunk=65536, control=None, offset=0, progress=None):
        path = norm_remote(path)
        sent = [0]

        def cb(buf):
            sent[0] += len(buf)
            if progress:
                progress(len(buf))
            if control:
                control.checkpoint()

        with self.lock:
            self.ftp.voidcmd("TYPE I")
            self.ftp.storbinary("STOR " + path, stream, blocksize=chunk,
                                callback=cb, rest=(offset or None))
        return sent[0]

    def read_small_file(self, path, max_bytes=262144):
        path = norm_remote(path)
        buf = io.BytesIO()

        def cb(data):
            if buf.tell() < max_bytes:
                buf.write(data)

        with self.lock:
            self.ftp.voidcmd("TYPE I")
            self.ftp.retrbinary("RETR " + path, cb, blocksize=32768)
        return buf.getvalue()[:max_bytes]


class SFTPReadStream:
    def __init__(self, backend, path, offset=0, chunk=65536, control=None):
        self.control = control
        self.fh = backend.sftp.open(path, "rb")
        try:
            self.fh.set_pipelined(True)
        except Exception:
            pass
        if offset:
            self.fh.seek(offset)
        else:
            try:
                self.fh.prefetch()
            except Exception:
                pass
        self.chunk = chunk

    def read(self, size=-1):
        if self.control:
            self.control.checkpoint()
        if size is None or size < 0:
            size = self.chunk
        return self.fh.read(size)

    def close(self):
        try:
            self.fh.close()
        except Exception:
            pass


class SFTPBackend(RemoteBackend):
    kind = "sftp"

    def __init__(self, profile: ConnectionProfile, label=""):
        super().__init__(profile, label)
        self.client = None
        self.sftp = None
        self.lock = threading.RLock()

    def connect(self):
        if not PARAMIKO_AVAILABLE:
            raise BackendError(
                "SFTP is not available. Install the optional package with:\n"
                "    pip install paramiko\n"
                "FTP and FTPS work without it.")
        p = self.profile
        SecretRedactor.register(p.password)
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(hostname=p.host, port=int(p.port or 22),
                            username=p.username, password=p.password,
                            timeout=max(5, int(p.timeout or 30)),
                            allow_agent=False, look_for_keys=False)
        self.sftp = self.client.open_sftp()
        try:
            self.sftp.get_channel().settimeout(max(5, int(p.timeout or 30)))
        except Exception:
            pass
        self.server_banner = "SFTP (SSH) connection established"
        self.connected = True
        return True

    def close(self):
        for obj in (self.sftp, self.client):
            try:
                if obj:
                    obj.close()
            except Exception:
                pass
        self.sftp = None
        self.client = None
        self.connected = False

    def keepalive(self):
        try:
            with self.lock:
                self.sftp.listdir(".")
            return True
        except Exception:
            return False

    def pwd(self):
        with self.lock:
            try:
                return self.sftp.normalize(".")
            except Exception:
                return "/"

    def listdir(self, path):
        import stat as stat_mod
        path = norm_remote(path)
        out = []
        with self.lock:
            for attr in self.sftp.listdir_attr(path):
                mode = attr.st_mode or 0
                is_dir = stat_mod.S_ISDIR(mode)
                is_link = stat_mod.S_ISLNK(mode)
                mtime = ""
                if attr.st_mtime:
                    mtime = datetime.fromtimestamp(attr.st_mtime).strftime("%Y-%m-%d %H:%M")
                out.append(RemoteEntry(attr.filename, is_dir, attr.st_size or 0,
                                       mtime, is_link))
        out.sort(key=lambda e: (not e.is_dir, e.name.lower()))
        return out

    def size(self, path):
        try:
            with self.lock:
                return self.sftp.stat(norm_remote(path)).st_size
        except Exception:
            return None

    def isdir(self, path):
        import stat as stat_mod
        try:
            with self.lock:
                return stat_mod.S_ISDIR(self.sftp.stat(norm_remote(path)).st_mode)
        except Exception:
            return False

    def makedirs(self, path):
        path = norm_remote(path)
        parts = [p for p in path.split("/") if p]
        built = "/" if path.startswith("/") else ""
        with self.lock:
            for part in parts:
                built = (built + part) if built.endswith("/") else (built + "/" + part)
                try:
                    self.sftp.stat(built)
                except Exception:
                    try:
                        self.sftp.mkdir(built)
                    except Exception as exc:
                        LOG.info("mkdir %s: %s", built, exc)

    def mkdir(self, path):
        with self.lock:
            self.sftp.mkdir(norm_remote(path))

    def rename(self, src, dst):
        with self.lock:
            self.sftp.rename(norm_remote(src), norm_remote(dst))

    def delete_file(self, path):
        with self.lock:
            self.sftp.remove(norm_remote(path))

    def remove_dir(self, path):
        with self.lock:
            self.sftp.rmdir(norm_remote(path))

    def open_read_stream(self, path, offset=0, chunk=65536, control=None):
        return SFTPReadStream(self, norm_remote(path), offset=offset, chunk=chunk,
                              control=control)

    def write_stream(self, path, stream, chunk=65536, control=None, offset=0, progress=None):
        path = norm_remote(path)
        sent = 0
        with self.lock:
            mode = "r+b" if offset else "wb"
            fh = self.sftp.open(path, mode)
            try:
                fh.set_pipelined(True)
            except Exception:
                pass
            try:
                if offset:
                    fh.seek(offset)
                while True:
                    if control:
                        control.checkpoint()
                    data = stream.read(chunk)
                    if not data:
                        break
                    fh.write(data)
                    sent += len(data)
                    if progress:
                        progress(len(data))
            finally:
                try:
                    fh.close()
                except Exception:
                    pass
        return sent

    def read_small_file(self, path, max_bytes=262144):
        with self.lock:
            with self.sftp.open(norm_remote(path), "rb") as fh:
                return fh.read(max_bytes)


def make_backend(profile: ConnectionProfile, label="") -> RemoteBackend:
    if profile.conn_type == CONN_SFTP:
        return SFTPBackend(profile, label)
    return FTPBackend(profile, label)


# =========================================================================== #
# 12. FXP ENGINE
# =========================================================================== #

def _is_private_ip(host: str) -> bool:
    try:
        parts = [int(x) for x in host.split(".")]
    except Exception:
        return False
    if len(parts) != 4:
        return False
    if parts[0] == 10:
        return True
    if parts[0] == 192 and parts[1] == 168:
        return True
    if parts[0] == 172 and 16 <= parts[1] <= 31:
        return True
    if parts[0] == 127:
        return True
    return False


def _port_command(host: str, port: int) -> str:
    try:
        socket.inet_pton(socket.AF_INET, host)
        h = host.replace(".", ",")
        return "PORT %s,%d,%d" % (h, port >> 8, port & 0xFF)
    except Exception:
        return "EPRT |2|%s|%d|" % (host, port)


def fxp_copy(src: FTPBackend, dst: FTPBackend, src_path: str, dst_path: str,
             timeout: int = 900, control: TransferControl = None) -> None:
    if not isinstance(src, FTPBackend) or not isinstance(dst, FTPBackend):
        raise FXPUnsupported("Direct FXP works only between two FTP/FTPS servers "
                             "(SFTP cannot do server-to-server transfers).")
    if src.tls != dst.tls:
        raise FXPUnsupported("One side is FTPS and the other is plain FTP. "
                             "Direct FXP needs both sides to match.")
    if control:
        control.checkpoint()

    src_path = norm_remote(src_path)
    dst_path = norm_remote(dst_path)

    with src.lock, dst.lock:
        if src.tls and dst.tls:
            try:
                src.ftp.sendcmd("SSCN ON")
                dst.ftp.sendcmd("SSCN ON")
            except Exception as exc:
                raise FXPUnsupported(
                    "FTPS to FTPS direct transfer needs SSCN support on both "
                    "servers: %s" % exc)
        try:
            src.ftp.voidcmd("TYPE I")
            dst.ftp.voidcmd("TYPE I")
        except ftplib.all_errors as exc:
            raise FXPUnsupported("Binary mode was refused: %s" % exc)

        try:
            host, port = src.ftp.makepasv()
        except ftplib.all_errors as exc:
            raise FXPUnsupported("Source server refused passive mode: %s" % exc)

        if _is_private_ip(host):
            raise FXPUnsupported(
                "Source server advertised a private address (%s) that the "
                "destination server cannot reach." % host)

        try:
            dst.ftp.sendcmd(_port_command(host, port))
        except ftplib.all_errors as exc:
            raise FXPUnsupported(
                "Destination server rejected a third-party data connection "
                "(FXP disabled): %s" % exc)

        src_sock_to = dst_sock_to = None
        try:
            src_sock_to = src.ftp.sock.gettimeout()
            dst_sock_to = dst.ftp.sock.gettimeout()
            src.ftp.sock.settimeout(timeout)
            dst.ftp.sock.settimeout(timeout)
        except Exception:
            pass

        started_retr = False
        try:
            try:
                resp = src.ftp.sendcmd("RETR " + src_path)
            except ftplib.error_perm as exc:
                raise BackendError("Source refused RETR: %s" % friendly_error(exc))
            if not resp.startswith("1"):
                raise FXPUnsupported("Unexpected source reply to RETR: %s" % resp)
            started_retr = True

            try:
                resp2 = dst.ftp.sendcmd("STOR " + dst_path)
            except ftplib.error_perm as exc:
                text = str(exc)
                if text[:3] in ("500", "501", "502", "504", "520", "425", "426"):
                    raise FXPUnsupported("Destination refused FXP STOR: %s" % text)
                raise BackendError("Destination refused STOR: %s" % friendly_error(exc))
            except ftplib.error_temp as exc:
                raise FXPUnsupported("Destination could not open the FXP data "
                                     "connection: %s" % exc)
            if not resp2.startswith("1"):
                raise FXPUnsupported("Unexpected destination reply to STOR: %s" % resp2)

            src.ftp.voidresp()
            dst.ftp.voidresp()
            started_retr = False
        except (FXPUnsupported, BackendError):
            if started_retr:
                try:
                    src.ftp.abort()
                except Exception:
                    src.connected = False
            raise
        except ftplib.all_errors as exc:
            if started_retr:
                try:
                    src.ftp.abort()
                except Exception:
                    src.connected = False
            raise BackendError(friendly_error(exc))
        finally:
            try:
                if src_sock_to is not None:
                    src.ftp.sock.settimeout(src_sock_to)
                if dst_sock_to is not None:
                    dst.ftp.sock.settimeout(dst_sock_to)
            except Exception:
                pass


def relay_copy(src: RemoteBackend, dst: RemoteBackend, src_path: str, dst_path: str,
               chunk=65536, control: TransferControl = None, progress=None,
               offset=0) -> int:
    stream = src.open_read_stream(src_path, offset=offset, chunk=chunk, control=control)
    try:
        return dst.write_stream(dst_path, stream, chunk=chunk, control=control,
                                offset=offset, progress=progress)
    finally:
        stream.close()


# =========================================================================== #
# 13. TRANSFER ENGINE
# =========================================================================== #

class TransferEngine(threading.Thread):
    def __init__(self, src_profile, dst_profile, roots, dest_dir, options, emit):
        super().__init__(daemon=True, name="scitboss-transfer")
        self.src_profile = src_profile
        self.dst_profile = dst_profile
        self.roots = roots
        self.dest_dir = norm_remote(dest_dir)
        self.opt = options
        self.emit_cb = emit
        self.control = TransferControl()

        self.src = None
        self.dst = None
        self._dirs = set()
        self.fxp_blocked_reason = ""
        self.active_mode = "Not started"

        self.total_files = 0
        self.total_bytes = 0
        self.done_files = 0
        self.skipped_files = 0
        self.failed_files = 0
        self.sent_bytes = 0
        self.started_at = 0.0
        self.results = []
        self.failures = []
        self._last_emit = 0.0
        self._file_sent = 0
        self._file_size = 0
        self._file_name = ""

    def emit(self, kind, **data):
        data["type"] = kind
        try:
            self.emit_cb(data)
        except Exception:
            pass

    def log(self, message, level="info"):
        LOG.info("[engine] %s", message)
        self.emit("log", message=message, level=level)

    def _snapshot(self, force=False):
        now = time.time()
        if not force and (now - self._last_emit) < 0.15:
            return
        self._last_emit = now
        elapsed = max(0.001, now - self.started_at)
        speed = self.sent_bytes / elapsed
        remaining = max(0, self.total_bytes - self.sent_bytes)
        eta = remaining / speed if speed > 1 else 0
        self.emit("progress", file_name=self._file_name,
                  file_sent=self._file_sent, file_size=self._file_size,
                  done=self.done_files, skipped=self.skipped_files,
                  failed=self.failed_files, total_files=self.total_files,
                  sent_bytes=self.sent_bytes, total_bytes=self.total_bytes,
                  speed=speed, eta=eta, mode=self.active_mode,
                  paused=self.control.paused)

    def pause(self):
        self.control.pause()
        self.log("Transfer paused.", "warn")
        self._snapshot(force=True)

    def resume(self):
        self.control.resume()
        self.log("Transfer resumed.", "ok")
        self._snapshot(force=True)

    def cancel(self):
        self.control.cancel()
        self.log("Cancel requested ...", "warn")

    def _excluded(self, rel):
        patterns = self.opt.get("exclude") or []
        return match_exclude(rel, patterns) if patterns else False

    def _ext_ok(self, name):
        exts = self.opt.get("ext_filter")
        if not exts:
            return True
        lower = name.lower()
        return any(lower.endswith(e) for e in exts)

    def _walk(self, dirpath, relprefix, out, depth):
        self.control.checkpoint()
        if depth > MAX_SCAN_DEPTH:
            self.log("Max folder depth reached at %s." % dirpath, "warn")
            return
        try:
            entries = self.src.listdir(dirpath)
        except Exception as exc:
            self.log("Cannot list %s: %s" % (dirpath, friendly_error(exc)), "err")
            return
        for entry in entries:
            self.control.checkpoint()
            rel = (relprefix + "/" + entry.name).strip("/") if relprefix else entry.name
            child = safe_join(dirpath, entry.name)
            if entry.is_link:
                self.log("Skipping symbolic link: %s" % rel, "warn")
                continue
            if self._excluded(rel):
                continue
            if entry.is_dir:
                self._walk(child, rel, out, depth + 1)
            else:
                if not self._ext_ok(entry.name):
                    continue
                size = entry.size
                if not size:
                    probed = self.src.size(child)
                    size = probed if probed is not None else 0
                out.append({"rel": rel, "src": child, "size": int(size or 0)})
                if len(out) % 25 == 0:
                    self.emit("scan", files=len(out),
                              bytes=sum(i["size"] for i in out))

    def _scan(self):
        files = []
        for root in self.roots:
            self.control.checkpoint()
            base = norm_remote(root["path"])
            if root.get("is_dir"):
                prefix = "" if root.get("contents_only") else \
                    posixpath.basename(base.rstrip("/")) or ""
                self._walk(base, prefix, files, 0)
            else:
                name = posixpath.basename(base)
                if self._excluded(name) or not self._ext_ok(name):
                    continue
                size = self.src.size(base)
                files.append({"rel": name, "src": base, "size": int(size or 0)})
        return files

    def _dest_path(self, rel):
        return safe_join(self.dest_dir, rel)

    def _ensure_parent(self, dest_path):
        parent = posixpath.dirname(dest_path) or "/"
        if parent in self._dirs:
            return
        self.dst.makedirs(parent)
        self._dirs.add(parent)

    def _transfer_one(self, item):
        self.control.checkpoint()
        rel = item["rel"]
        src_path = item["src"]
        dst_path = self._dest_path(rel)
        size = item["size"]

        self._file_name = rel
        self._file_size = size
        self._file_sent = 0
        self.emit("file_start", rel=rel, size=size, dest=dst_path)

        existing = self.dst.size(dst_path)
        action = self.opt.get("existing", EXISTING_SKIP)
        offset = 0
        if existing is not None:
            if action == EXISTING_SKIP:
                self.skipped_files += 1
                self.sent_bytes += size
                self.results.append({"file": rel, "status": "skipped",
                                     "bytes": 0, "mode": "-",
                                     "note": "Already on destination (%s)" % human_bytes(existing)})
                self.emit("file_done", rel=rel, status="skipped", mode="-")
                self._snapshot(force=True)
                return
            if action == EXISTING_RESUME:
                if existing >= size and size > 0:
                    self.skipped_files += 1
                    self.sent_bytes += size
                    self.results.append({"file": rel, "status": "skipped", "bytes": 0,
                                         "mode": "-", "note": "Already complete"})
                    self.emit("file_done", rel=rel, status="skipped", mode="-")
                    self._snapshot(force=True)
                    return
                offset = int(existing or 0)

        attempts = int(self.opt.get("retries", 3)) + 1
        chunk = int(self.opt.get("chunk", 65536))
        last_error = None

        for attempt in range(1, attempts + 1):
            self.control.checkpoint()
            base_sent = self.sent_bytes
            self._file_sent = offset
            try:
                self._ensure_parent(dst_path)
                mode_used = self._do_copy(src_path, dst_path, size, chunk, offset, base_sent)
                if self.opt.get("verify", True):
                    self._verify(src_path, dst_path, size)
                self.done_files += 1
                self.sent_bytes = base_sent + max(0, size - offset)
                self.results.append({"file": rel, "status": "ok",
                                     "bytes": max(0, size - offset),
                                     "mode": mode_used, "note": ""})
                self.emit("file_done", rel=rel, status="ok", mode=mode_used)
                self._snapshot(force=True)
                return
            except TransferAbort:
                raise
            except Exception as exc:
                last_error = exc
                self.sent_bytes = base_sent
                msg = friendly_error(exc)
                if attempt < attempts:
                    self.log("Attempt %d/%d failed for %s: %s. Retrying ..."
                             % (attempt, attempts, rel, msg), "warn")
                    self._recover()
                    offset = 0
                    time.sleep(min(5, attempt * 1.5))
                else:
                    self.log("Giving up on %s: %s" % (rel, msg), "err")

        self.failed_files += 1
        self.sent_bytes += size
        note = friendly_error(last_error) if last_error else "Unknown error"
        self.failures.append({"rel": rel, "src": src_path, "size": size, "error": note})
        self.results.append({"file": rel, "status": "failed", "bytes": 0,
                             "mode": self.active_mode, "note": note})
        self.emit("file_fail", rel=rel, error=note)
        self._snapshot(force=True)

    def _do_copy(self, src_path, dst_path, size, chunk, offset, base_sent):
        mode = self.opt.get("mode", MODE_AUTO)
        want_fxp = mode in (MODE_AUTO, MODE_FXP) and not self.fxp_blocked_reason \
            and isinstance(self.src, FTPBackend) and isinstance(self.dst, FTPBackend)

        if want_fxp and offset == 0:
            try:
                self.active_mode = "Direct FXP"
                self._snapshot(force=True)
                fxp_copy(self.src, self.dst, src_path, dst_path,
                         timeout=int(self.opt.get("fxp_timeout", 900)),
                         control=self.control)
                self._file_sent = size
                self.sent_bytes = base_sent + size
                self._snapshot(force=True)
                return "Direct FXP"
            except FXPUnsupported as exc:
                self.fxp_blocked_reason = str(exc)
                self.log("Direct FXP not available: %s" % exc, "warn")
                self.log("Switching to Streaming Relay for the rest of this job.", "info")
                self.emit("mode", mode="Streaming Relay", reason=str(exc))
                if mode == MODE_FXP:
                    self.active_mode = "Unsupported"
                    raise BackendError(
                        "Direct FXP only mode was selected but refused: %s" % exc)
                if not self.src.keepalive():
                    self.src.reconnect()
                if not self.dst.keepalive():
                    self.dst.reconnect()
        elif mode == MODE_FXP and not isinstance(self.src, FTPBackend):
            self.active_mode = "Unsupported"
            raise BackendError("Direct FXP cannot be used with an SFTP endpoint.")

        self.active_mode = "Streaming Relay"
        self._snapshot()

        def progress(n):
            self._file_sent += n
            self.sent_bytes += n
            self._snapshot()

        relay_copy(self.src, self.dst, src_path, dst_path, chunk=chunk,
                   control=self.control, progress=progress, offset=offset)
        return "Streaming Relay"

    def _verify(self, src_path, dst_path, size):
        dest_size = self.dst.size(dst_path)
        if dest_size is None:
            raise BackendError("Verification failed: destination does not report the file.")
        if size and int(dest_size) != int(size):
            raise BackendError("Verification failed: size mismatch (source %s, dest %s)."
                               % (size, dest_size))

    def _recover(self):
        for backend, name in ((self.src, "source"), (self.dst, "destination")):
            try:
                if not backend.keepalive():
                    self.log("Reconnecting %s server ..." % name, "warn")
                    backend.reconnect()
                    if name == "destination":
                        self._dirs = set()
            except Exception as exc:
                self.log("Could not reconnect %s: %s" % (name, friendly_error(exc)), "err")

    def run(self):
        self.started_at = time.time()
        status = "completed"
        error_text = ""
        try:
            self.emit("status", text="Connecting to source server ...")
            self.src = make_backend(self.src_profile, "SOURCE")
            self.src.connect()
            self.log("Source connected: %s" % self.src.describe(), "ok")

            self.emit("status", text="Connecting to destination server ...")
            self.dst = make_backend(self.dst_profile, "DESTINATION")
            self.dst.connect()
            self.log("Destination connected: %s" % self.dst.describe(), "ok")

            if self.opt.get("mode") == MODE_RELAY:
                self.fxp_blocked_reason = "Streaming Relay selected by user"
                self.active_mode = "Streaming Relay"
            self.emit("status", text="Scanning source directory ...")
            files = self._scan()
            self.total_files = len(files)
            self.total_bytes = sum(f["size"] for f in files)
            self.emit("scan_done", files=self.total_files, bytes=self.total_bytes)
            self.log("Found %d files, %s to transfer."
                     % (self.total_files, human_bytes(self.total_bytes)), "ok")

            if not files:
                self.log("Nothing to transfer with the current filters.", "warn")
            self.started_at = time.time()
            for item in files:
                self._transfer_one(item)

            if self.failed_files:
                status = "completed with errors"
        except TransferAbort:
            status = "cancelled"
            self.log("Transfer cancelled by user.", "warn")
        except Exception as exc:
            status = "error"
            error_text = friendly_error(exc)
            LOG.error("Engine error: %s\n%s", error_text, traceback.format_exc())
            self.log("Transfer stopped: %s" % error_text, "err")
        finally:
            for backend in (self.src, self.dst):
                try:
                    if backend:
                        backend.close()
                except Exception:
                    pass
            duration = time.time() - self.started_at
            summary = {
                "time": now_stamp(),
                "source": self.src_profile.name or self.src_profile.host,
                "source_host": self.src_profile.host,
                "destination": self.dst_profile.name or self.dst_profile.host,
                "destination_host": self.dst_profile.host,
                "dest_dir": self.dest_dir,
                "files_total": self.total_files,
                "files_ok": self.done_files,
                "files_skipped": self.skipped_files,
                "files_failed": self.failed_files,
                "bytes": self.sent_bytes,
                "mode": self.active_mode,
                "fxp_note": self.fxp_blocked_reason,
                "duration": duration,
                "status": status,
                "error": error_text,
            }
            self._snapshot(force=True)
            self.emit("done", summary=summary, results=self.results,
                      failures=self.failures)


# =========================================================================== #
# 14. THEME MANAGER
# =========================================================================== #

class ThemeManager:
    def __init__(self, root, name="dark"):
        self.root = root
        self.style = ttk.Style(root)
        try:
            self.style.theme_use("clam")
        except Exception:
            pass
        self.plain = []
        self.name = name
        self.c = DARK if name == "dark" else LIGHT
        self.apply(name)

    def register(self, widget, role="bg"):
        self.plain.append((widget, role))
        self._paint(widget, role)

    def _paint(self, widget, role):
        c = self.c
        try:
            if role == "text":
                widget.configure(bg=c["card"], fg=c["text"], insertbackground=c["text"],
                                 selectbackground=c["sel"], selectforeground="#ffffff",
                                 highlightthickness=1, highlightbackground=c["border"],
                                 highlightcolor=c["border"], relief="flat",
                                 font=(FONT_MONO, 9))
            elif role == "canvas":
                widget.configure(bg=c["bg"], highlightthickness=0)
            elif role == "panel":
                widget.configure(bg=c["panel"])
            elif role == "card":
                widget.configure(bg=c["card"])
            else:
                widget.configure(bg=c["bg"])
        except tk.TclError:
            pass

    def apply(self, name):
        self.name = "light" if name == "light" else "dark"
        c = DARK if self.name == "dark" else LIGHT
        self.c = c
        s = self.style
        try:
            self.root.configure(bg=c["bg"])
        except Exception:
            pass

        s.configure(".", background=c["bg"], foreground=c["text"], font=(FONT, 10),
                    borderwidth=0, focuscolor=c["blue"])
        s.configure("TFrame", background=c["bg"])
        s.configure("Panel.TFrame", background=c["panel"])
        s.configure("Card.TFrame", background=c["card"])
        s.configure("Card2.TFrame", background=c["card2"])
        s.configure("Accent.TFrame", background=c["blue"])
        s.configure("Orange.TFrame", background=c["orange"])

        s.configure("TLabel", background=c["bg"], foreground=c["text"])
        s.configure("H1.TLabel", background=c["bg"], foreground=c["text"],
                    font=(FONT, 19, "bold"))
        s.configure("H2.TLabel", background=c["bg"], foreground=c["text"],
                    font=(FONT, 13, "bold"))
        s.configure("Muted.TLabel", background=c["bg"], foreground=c["muted"],
                    font=(FONT, 9))
        s.configure("Orange.TLabel", background=c["bg"], foreground=c["orange"],
                    font=(FONT, 10, "bold"))
        s.configure("Card.TLabel", background=c["card"], foreground=c["text"])
        s.configure("CardMuted.TLabel", background=c["card"], foreground=c["muted"],
                    font=(FONT, 9))
        s.configure("CardHead.TLabel", background=c["card"], foreground=c["orange"],
                    font=(FONT, 10, "bold"))
        s.configure("CardValue.TLabel", background=c["card"], foreground=c["text"],
                    font=(FONT, 20, "bold"))
        s.configure("Ok.TLabel", background=c["bg"], foreground=c["ok"], font=(FONT, 9, "bold"))
        s.configure("Warn.TLabel", background=c["card"], foreground=c["warn"], font=(FONT, 9, "bold"))
        s.configure("Err.TLabel", background=c["bg"], foreground=c["err"], font=(FONT, 9, "bold"))
        s.configure("Status.TLabel", background=c["panel"], foreground=c["muted"],
                    font=(FONT, 9))
        s.configure("Brand.TLabel", background=c["panel"],
                    foreground=c["white"] if self.name == "dark" else c["text"],
                    font=(FONT, 13, "bold"))
        s.configure("BrandSub.TLabel", background=c["panel"], foreground=c["orange"],
                    font=(FONT, 8, "bold"))
        s.configure("Side.TLabel", background=c["panel"], foreground=c["muted"],
                    font=(FONT, 8, "bold"))

        for style_name, bg, fg, hover in (
                ("Accent.TButton", c["blue"], "#ffffff", c["blue_dark"]),
                ("Orange.TButton", c["orange"], "#20150a", c["orange_dark"]),
                ("Ghost.TButton", c["card2"], c["text"], c["border"]),
                ("Danger.TButton", c["err"], "#ffffff", "#a93226")):
            s.configure(style_name, background=bg, foreground=fg, borderwidth=0,
                        padding=(14, 8), font=(FONT, 9, "bold"), relief="flat")
            s.map(style_name, background=[("active", hover), ("pressed", hover)])

        s.configure("Nav.TButton", background=c["panel"], foreground=c["text"],
                    borderwidth=0, padding=(14, 10), font=(FONT, 10), relief="flat",
                    anchor="w")
        s.map("Nav.TButton", background=[("active", c["card2"])])
        s.configure("NavActive.TButton", background=c["blue"], foreground="#ffffff",
                    borderwidth=0, padding=(14, 10), font=(FONT, 10, "bold"),
                    relief="flat", anchor="w")
        s.map("NavActive.TButton", background=[("active", c["blue_dark"])])

        s.configure("TEntry", fieldbackground=c["card2"], foreground=c["text"],
                    insertcolor=c["text"], borderwidth=1, relief="flat", padding=5)
        s.map("TEntry", fieldbackground=[("focus", c["card"])])
        s.configure("TCombobox", fieldbackground=c["card2"], foreground=c["text"],
                    selectbackground=c["sel"], selectforeground="#ffffff",
                    arrowcolor=c["text"], borderwidth=1, padding=4)
        s.map("TCombobox", fieldbackground=[("readonly", c["card2"])])
        s.configure("TCheckbutton", background=c["bg"], foreground=c["text"])
        s.map("TCheckbutton", background=[("active", c["bg"])])
        s.configure("Card.TCheckbutton", background=c["card"], foreground=c["text"])
        s.map("Card.TCheckbutton", background=[("active", c["card"])])
        s.configure("TRadiobutton", background=c["bg"], foreground=c["text"])
        s.configure("TSpinbox", fieldbackground=c["card2"], foreground=c["text"],
                    arrowcolor=c["text"], borderwidth=1, padding=4)
        s.configure("Treeview", background=c["card"], foreground=c["text"],
                    fieldbackground=c["card"], rowheight=24, font=(FONT, 9))
        s.configure("Treeview.Heading", background=c["card2"],
                    foreground=c["muted"], font=(FONT, 9, "bold"), relief="flat")
        s.map("Treeview", background=[("selected", c["sel"])],
              foreground=[("selected", "#ffffff")])
        s.configure("TNotebook", background=c["bg"], borderwidth=0)
        s.configure("TNotebook.Tab", background=c["card2"], foreground=c["muted"],
                    padding=(14, 7), font=(FONT, 9))
        s.map("TNotebook.Tab", background=[("selected", c["blue"])],
              foreground=[("selected", "#ffffff")])
        s.configure("Horizontal.TProgressbar", troughcolor=c["card2"],
                    background=c["blue"], borderwidth=0, thickness=12)
        s.configure("TSeparator", background=c["border"])
        s.configure("TScrollbar", background=c["card2"], troughcolor=c["card"],
                    arrowcolor=c["muted"], borderwidth=0, arrowsize=12)
        s.map("TScrollbar", background=[("active", c["muted"])])

        for w, role in self.plain:
            self._paint(w, role)

    def toggle(self):
        self.apply("light" if self.name == "dark" else "dark")
        return self.name


# =========================================================================== #
# 15. REUSABLE WIDGETS
# =========================================================================== #

class PasswordEntry(ttk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self._var = tk.StringVar()
        self._show = False
        self._entry = ttk.Entry(self, textvariable=self._var, show="●", width=28)
        self._entry.pack(side="left", fill="x", expand=True)
        self._btn = ttk.Button(self, text="👁", width=3, style="Ghost.TButton",
                               command=self._toggle)
        self._btn.pack(side="left", padx=(2, 0))

    def _toggle(self):
        self._show = not self._show
        self._entry.configure(show="" if self._show else "●")

    def get(self):
        return self._var.get()

    def set(self, val):
        self._var.set(val or "")


class StatusBar(ttk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, **kw)
        self._var = tk.StringVar(value="Ready.")
        self._mode_var = tk.StringVar(value="")
        self._label = ttk.Label(self, textvariable=self._var, style="Status.TLabel")
        self._label.pack(side="left", padx=6)
        self._mode_lbl = ttk.Label(self, textvariable=self._mode_var, style="Status.TLabel")
        self._mode_lbl.pack(side="right", padx=10)

    def set(self, text):
        self._var.set(str(text or ""))

    def set_mode(self, text):
        self._mode_var.set(str(text or ""))


class LogWidget(ttk.Frame):
    def __init__(self, parent, height=12, **kw):
        super().__init__(parent, **kw)
        self.text = tk.Text(self, height=height, wrap="none",
                            font=(FONT_MONO, 8), state="disabled",
                            relief="flat", borderwidth=0)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        hsb = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        c = DARK
        self.text.configure(bg=c["card"], fg=c["text"], insertbackground=c["text"])
        self.text.tag_configure("ok", foreground=c["ok"])
        self.text.tag_configure("warn", foreground=c["warn"])
        self.text.tag_configure("err", foreground=c["err"])
        self.text.tag_configure("info", foreground=c["muted"])
        self.text.tag_configure("time", foreground=c["blue"])

    def append(self, text, level="info"):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.text.configure(state="normal")
        self.text.insert("end", "[%s]" % stamp, "time")
        self.text.insert("end", " " + text.rstrip() + "\n",
                         level if level in ("ok", "warn", "err") else "info")
        self.text.see("end")
        self.text.configure(state="disabled")

    def clear(self):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")


class FileBrowserPanel(ttk.Frame):
    def __init__(self, parent, side_label, theme, **kw):
        super().__init__(parent, **kw)
        self.theme = theme
        self.backend = None
        self.cwd = "/"
        self.entries = []
        self._path_var = tk.StringVar(value="Not connected")
        self._status_var = tk.StringVar(value="")
        self._build_ui(side_label)

    def _build_ui(self, side_label):
        head = ttk.Frame(self, style="Card.TFrame")
        head.pack(fill="x")
        ttk.Label(head, text=side_label, style="CardHead.TLabel",
                  font=(FONT, 10, "bold")).pack(side="left", padx=8, pady=6)
        btn_frame = ttk.Frame(head, style="Card.TFrame")
        btn_frame.pack(side="right", padx=4, pady=4)
        for text, cmd in (("↑ Up", self.go_up), ("⟳ Refresh", self.refresh),
                          ("+ Dir", self.mkdir_dialog)):
            ttk.Button(btn_frame, text=text, style="Ghost.TButton",
                       command=cmd).pack(side="left", padx=2)
        path_bar = ttk.Frame(self, style="Card2.TFrame")
        path_bar.pack(fill="x")
        ttk.Label(path_bar, textvariable=self._path_var, style="CardMuted.TLabel",
                  font=(FONT_MONO, 8)).pack(side="left", padx=8, pady=3)
        tree_frame = ttk.Frame(self)
        tree_frame.pack(fill="both", expand=True)
        cols = ("size", "mtime", "type")
        self.tree = ttk.Treeview(tree_frame, columns=cols,
                                 selectmode="extended", show="tree headings")
        self.tree.heading("#0", text="Name")
        self.tree.heading("size", text="Size")
        self.tree.heading("mtime", text="Modified")
        self.tree.heading("type", text="Type")
        self.tree.column("#0", width=220, minwidth=140, stretch=True)
        self.tree.column("size", width=80, anchor="e", stretch=False)
        self.tree.column("mtime", width=130, stretch=False)
        self.tree.column("type", width=55, anchor="center", stretch=False)
        self.tree.tag_configure("dir", foreground=DARK["orange"])
        self.tree.tag_configure("file", foreground=DARK["text"])
        self.tree.tag_configure("link", foreground=DARK["muted"])
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self._on_dbl_click)
        self.tree.bind("<Return>", self._on_dbl_click)
        status_bar = ttk.Frame(self, style="Card.TFrame")
        status_bar.pack(fill="x")
        ttk.Label(status_bar, textvariable=self._status_var,
                  style="CardMuted.TLabel").pack(side="left", padx=6, pady=2)

    def set_backend(self, backend):
        self.backend = backend
        self.cwd = backend.profile.remote_dir or "/"
        self.refresh()

    def refresh(self):
        if not self.backend or not self.backend.connected:
            self._status_var.set("Not connected.")
            return
        self._path_var.set(self.cwd)
        self.tree.delete(*self.tree.get_children())
        try:
            self.entries = self.backend.listdir(self.cwd)
        except Exception as exc:
            self._status_var.set("Error: %s" % friendly_error(exc))
            return
        for entry in self.entries:
            tag = "dir" if entry.is_dir else ("link" if entry.is_link else "file")
            icon = "📁 " if entry.is_dir else "🔗 " if entry.is_link else "📄 "
            size_str = human_bytes(entry.size) if not entry.is_dir else "--"
            type_str = "DIR" if entry.is_dir else "LINK" if entry.is_link \
                else (entry.name.rsplit(".", 1)[-1].upper()[:6] if "." in entry.name else "FILE")
            self.tree.insert("", "end", iid=entry.name,
                             text=icon + entry.name,
                             values=(size_str, entry.mtime, type_str),
                             tags=(tag,))
        dirs = sum(1 for e in self.entries if e.is_dir)
        files = sum(1 for e in self.entries if not e.is_dir)
        total_size = sum(e.size for e in self.entries if not e.is_dir)
        self._status_var.set("%d folders, %d files, %s" % (dirs, files, human_bytes(total_size)))

    def go_up(self):
        if not self.backend:
            return
        new = posixpath.dirname(self.cwd.rstrip("/")) or "/"
        self.cwd = new
        self.refresh()

    def _on_dbl_click(self, event=None):
        sel = self.tree.selection()
        if not sel:
            return
        name = sel[0]
        entry = self._find_entry(name)
        if entry and entry.is_dir:
            self.cwd = safe_join(self.cwd, name)
            self.refresh()

    def _find_entry(self, name):
        for e in self.entries:
            if e.name == name:
                return e
        return None

    def get_selected_entries(self):
        out = []
        for iid in self.tree.selection():
            e = self._find_entry(iid)
            if e:
                out.append((e, safe_join(self.cwd, e.name)))
        return out

    def mkdir_dialog(self):
        if not self.backend or not self.backend.connected:
            messagebox.showerror("Not Connected", "Connect first.")
            return
        name = simpledialog.askstring("New Directory", "Directory name:", parent=self)
        if not name:
            return
        name = name.strip().replace("/", "").replace("\\", "")
        if not name:
            return
        path = safe_join(self.cwd, name)
        try:
            self.backend.makedirs(path)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("Error", friendly_error(exc))

    def delete_selected(self):
        entries = self.get_selected_entries()
        if not entries:
            return
        names = [e.name for e, _ in entries[:5]]
        if not messagebox.askyesno("Confirm Delete",
                                   "Permanently delete:\n%s\n\nCannot be undone." % ", ".join(names)):
            return
        for entry, path in entries:
            try:
                if entry.is_dir:
                    self.backend.remove_dir(path)
                else:
                    self.backend.delete_file(path)
            except Exception as exc:
                messagebox.showerror("Delete Error", "%s:\n%s" % (entry.name, friendly_error(exc)))
        self.refresh()

    def rename_selected(self):
        entries = self.get_selected_entries()
        if len(entries) != 1:
            messagebox.showinfo("Rename", "Select exactly one item.")
            return
        entry, path = entries[0]
        new_name = simpledialog.askstring("Rename", "New name:",
                                          initialvalue=entry.name, parent=self)
        if not new_name or new_name == entry.name:
            return
        new_name = new_name.strip().replace("/", "").replace("\\", "")
        if not new_name:
            return
        new_path = safe_join(self.cwd, new_name)
        try:
            self.backend.rename(path, new_path)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("Rename Error", friendly_error(exc))


class DashCard(ttk.Frame):
    def __init__(self, parent, label, value="--", **kw):
        super().__init__(parent, style="Card.TFrame", padding=(16, 12), **kw)
        self._value = tk.StringVar(value=str(value))
        ttk.Label(self, text=label.upper(), style="CardHead.TLabel").pack(anchor="w")
        ttk.Label(self, textvariable=self._value,
                  style="CardValue.TLabel").pack(anchor="w", pady=(4, 0))

    def update_value(self, value):
        self._value.set(str(value))


# =========================================================================== #
# 16. APPLICATION PAGES
# =========================================================================== #

class BasePage(ttk.Frame):
    page_name = ""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

    def on_show(self):
        pass


class DashboardPage(BasePage):
    page_name = "Dashboard"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text=APP_NAME, style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Advanced Website-to-Website FTP, FTPS and optional SFTP transfer",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        cards = ttk.Frame(self)
        cards.pack(fill="x", padx=24)

        self.connections_card = DashCard(cards, "Saved Connections", "0")
        self.transfers_card = DashCard(cards, "Transfer Jobs", "0")
        self.files_card = DashCard(cards, "Files Completed", "0")
        self.data_card = DashCard(cards, "Data Transferred", "0 B")

        for card in (
            self.connections_card,
            self.transfers_card,
            self.files_card,
            self.data_card,
        ):
            card.pack(side="left", fill="x", expand=True, padx=(0, 10))

        details = ttk.Frame(self, style="Card.TFrame")
        details.pack(fill="both", expand=True, padx=24, pady=18)

        ttk.Label(details, text="SYSTEM CAPABILITIES",
                  style="CardHead.TLabel").pack(anchor="w", padx=16, pady=(14, 8))

        notes = [
            (
                "Direct FXP",
                "Attempted only between compatible FTP/FTPS servers. "
                "Most shared hosting providers disable FXP."
            ),
            (
                "Streaming Relay",
                "Transfers SOURCE → bounded memory buffer → DESTINATION without "
                "saving complete website archives to the local disk."
            ),
            (
                "SFTP",
                "Available" if PARAMIKO_AVAILABLE
                else "Optional backend not installed. Run: pip install paramiko"
            ),
            (
                "Credential Protection",
                self.app.vault.mode
            ),
            (
                "WordPress",
                "Files can be transferred, but the MySQL database must be "
                "exported and imported separately."
            ),
        ]

        for title, text in notes:
            row = ttk.Frame(details, style="Card.TFrame")
            row.pack(fill="x", padx=16, pady=5)
            ttk.Label(row, text=title + ":", width=22, anchor="e",
                      style="CardHead.TLabel").pack(side="left")
            ttk.Label(row, text=text, style="Card.TLabel",
                      wraplength=680, justify="left").pack(
                side="left", fill="x", expand=True, padx=(10, 0))

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=24, pady=(0, 18))

        ttk.Button(
            actions, text="+ New Connection", style="Accent.TButton",
            command=lambda: self.app.show_page("New Connection")
        ).pack(side="left", padx=(0, 8))

        ttk.Button(
            actions, text="⇄ Start Website Transfer", style="Orange.TButton",
            command=lambda: self.app.show_page("Website Transfer")
        ).pack(side="left", padx=(0, 8))

        ttk.Button(
            actions, text="Open File Manager", style="Ghost.TButton",
            command=lambda: self.app.show_page("File Manager")
        ).pack(side="left")

    def on_show(self):
        records = self.app.history.records
        self.connections_card.update_value(len(self.app.profile_store.profiles))
        self.transfers_card.update_value(len(records))
        self.files_card.update_value(
            sum(int(r.get("files_ok", 0) or 0) for r in records)
        )
        self.data_card.update_value(
            human_bytes(sum(int(r.get("bytes", 0) or 0) for r in records))
        )


class NewConnectionPage(BasePage):
    page_name = "New Connection"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.editing_id = None

        ttk.Label(self, text="Connection Manager", style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Add, test and securely save hosting account connections.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        outer = ttk.Frame(self)
        outer.pack(fill="both", expand=True, padx=24, pady=(0, 16))

        left = ttk.Frame(outer, style="Card.TFrame", padding=12)
        left.pack(side="left", fill="both", expand=False, padx=(0, 10))

        ttk.Label(left, text="SAVED CONNECTIONS",
                  style="CardHead.TLabel").pack(anchor="w", pady=(0, 6))

        self.profile_list = tk.Listbox(
            left, width=34, height=24, relief="flat",
            font=(FONT, 9), activestyle="none", exportselection=False
        )
        self.profile_list.pack(fill="both", expand=True)
        self.profile_list.bind("<Double-1>", lambda _e: self.edit_selected())

        left_buttons = ttk.Frame(left, style="Card.TFrame")
        left_buttons.pack(fill="x", pady=(8, 0))

        ttk.Button(left_buttons, text="Edit", style="Ghost.TButton",
                   command=self.edit_selected).pack(side="left", padx=(0, 4))
        ttk.Button(left_buttons, text="Delete", style="Danger.TButton",
                   command=self.delete_selected).pack(side="left")

        right = ttk.Frame(outer, style="Card.TFrame", padding=16)
        right.pack(side="left", fill="both", expand=True)

        self.form_title = tk.StringVar(value="ADD NEW CONNECTION")
        ttk.Label(right, textvariable=self.form_title,
                  style="CardHead.TLabel").pack(anchor="w", pady=(0, 8))

        self.name_var = tk.StringVar()
        self.domain_var = tk.StringVar()
        self.host_var = tk.StringVar()
        self.username_var = tk.StringVar()
        self.type_var = tk.StringVar(value=CONN_FTP)
        self.port_var = tk.StringVar(value="21")
        self.remote_dir_var = tk.StringVar(value="/public_html/")
        self.timeout_var = tk.StringVar(value="30")
        self.passive_var = tk.BooleanVar(value=True)
        self.verify_tls_var = tk.BooleanVar(value=True)
        self.save_password_var = tk.BooleanVar(value=True)

        form = ttk.Frame(right, style="Card.TFrame")
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        def entry_row(row, label, variable):
            ttk.Label(form, text=label, style="CardMuted.TLabel").grid(
                row=row, column=0, sticky="e", padx=(0, 10), pady=4)
            entry = ttk.Entry(form, textvariable=variable)
            entry.grid(row=row, column=1, sticky="ew", pady=4)
            return entry

        entry_row(0, "Website Name *", self.name_var)
        entry_row(1, "Domain", self.domain_var)
        entry_row(2, "FTP/SFTP Host *", self.host_var)
        entry_row(3, "Username *", self.username_var)

        ttk.Label(form, text="Password *",
                  style="CardMuted.TLabel").grid(
            row=4, column=0, sticky="e", padx=(0, 10), pady=4)
        self.password_entry = PasswordEntry(form)
        self.password_entry.grid(row=4, column=1, sticky="ew", pady=4)

        ttk.Label(form, text="Connection Type",
                  style="CardMuted.TLabel").grid(
            row=5, column=0, sticky="e", padx=(0, 10), pady=4)
        type_combo = ttk.Combobox(
            form, textvariable=self.type_var, values=CONN_TYPES,
            state="readonly"
        )
        type_combo.grid(row=5, column=1, sticky="ew", pady=4)
        type_combo.bind("<<ComboboxSelected>>", self.on_type_changed)

        entry_row(6, "Port *", self.port_var)
        entry_row(7, "Remote Directory", self.remote_dir_var)
        entry_row(8, "Timeout (seconds)", self.timeout_var)

        checks = ttk.Frame(form, style="Card.TFrame")
        checks.grid(row=9, column=0, columnspan=2, sticky="w", pady=(8, 4))

        ttk.Checkbutton(
            checks, text="Passive Mode", variable=self.passive_var,
            style="Card.TCheckbutton"
        ).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(
            checks, text="Verify TLS Certificate", variable=self.verify_tls_var,
            style="Card.TCheckbutton"
        ).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(
            checks, text="Save Password", variable=self.save_password_var,
            style="Card.TCheckbutton"
        ).pack(side="left")

        buttons = ttk.Frame(right, style="Card.TFrame")
        buttons.pack(fill="x", pady=(14, 0))

        self.test_button = ttk.Button(
            buttons, text="Test Connection", style="Ghost.TButton",
            command=self.test_current
        )
        self.test_button.pack(side="left", padx=(0, 6))

        ttk.Button(
            buttons, text="Save Connection", style="Accent.TButton",
            command=self.save_current
        ).pack(side="left", padx=(0, 6))

        ttk.Button(
            buttons, text="Clear Form", style="Ghost.TButton",
            command=self.clear_form
        ).pack(side="left")

        self.result_var = tk.StringVar()
        self.result_label = ttk.Label(
            right, textvariable=self.result_var, style="Card.TLabel",
            wraplength=620, justify="left"
        )
        self.result_label.pack(anchor="w", fill="x", pady=(12, 0))

    def on_show(self):
        self.refresh_profiles()

    def refresh_profiles(self):
        self.profile_list.delete(0, "end")
        for profile in self.app.profile_store.profiles:
            self.profile_list.insert("end", profile.label)

        c = self.app.theme.c
        self.profile_list.configure(
            bg=c["card2"], fg=c["text"],
            selectbackground=c["sel"], selectforeground="#ffffff",
            highlightthickness=0
        )

    def selected_profile(self):
        selection = self.profile_list.curselection()
        if not selection:
            return None
        return self.app.profile_store.by_label(
            self.profile_list.get(selection[0])
        )

    def on_type_changed(self, _event=None):
        conn_type = self.type_var.get()
        self.port_var.set(str(DEFAULT_PORTS.get(conn_type, 21)))

        if conn_type == CONN_SFTP and not PARAMIKO_AVAILABLE:
            self.result_var.set(
                "SFTP requires the optional package: pip install paramiko"
            )
        else:
            self.result_var.set("")

    def build_profile(self):
        try:
            port = int(self.port_var.get().strip())
        except Exception:
            raise ValueError("Port must be a number.")

        try:
            timeout = int(self.timeout_var.get().strip())
        except Exception:
            raise ValueError("Timeout must be a number.")

        profile = ConnectionProfile(
            id=self.editing_id,
            name=self.name_var.get().strip(),
            domain=self.domain_var.get().strip(),
            host=self.host_var.get().strip(),
            username=self.username_var.get().strip(),
            password=self.password_entry.get(),
            port=port,
            conn_type=self.type_var.get(),
            remote_dir=self.remote_dir_var.get().strip() or "/",
            passive=self.passive_var.get(),
            timeout=timeout,
            verify_tls=self.verify_tls_var.get(),
            save_password=self.save_password_var.get(),
        )

        errors = []
        if not profile.name:
            errors.append("Website Name is required.")
        if not profile.host:
            errors.append("Host is required.")
        if not profile.username:
            errors.append("Username is required.")
        if not profile.password:
            errors.append("Password is required.")
        if not 1 <= profile.port <= 65535:
            errors.append("Port must be between 1 and 65535.")
        if profile.timeout < 5:
            errors.append("Timeout must be at least 5 seconds.")
        if profile.conn_type == CONN_SFTP and not PARAMIKO_AVAILABLE:
            errors.append(
                "SFTP backend is unavailable. Install it with: pip install paramiko"
            )

        if errors:
            raise ValueError("\n".join(errors))

        return profile

    def save_current(self):
        try:
            profile = self.build_profile()
            SecretRedactor.register(profile.password)
            self.app.profile_store.upsert(profile)
        except Exception as exc:
            messagebox.showerror("Cannot Save Connection", str(exc))
            return

        messagebox.showinfo(
            "Connection Saved",
            "'%s' was saved successfully." % profile.name
        )
        self.clear_form()
        self.refresh_profiles()
        self.app.refresh_profile_choices()
        self.app.status_bar.set("Connection saved: %s" % profile.name)

    def test_current(self):
        try:
            profile = self.build_profile()
        except Exception as exc:
            messagebox.showerror("Invalid Connection", str(exc))
            return

        self.result_var.set("Connecting to %s ..." % profile.host)
        self.test_button.state(["disabled"])

        def worker():
            backend = make_backend(profile, "TEST")
            try:
                backend.connect()
                current = backend.pwd()
                entries = backend.listdir(current)
                message = (
                    "Connected successfully.\n"
                    "Server: %s\nCurrent directory: %s\nItems visible: %d"
                    % (
                        backend.server_banner or profile.host,
                        current,
                        len(entries),
                    )
                )
                success = True
            except Exception as exc:
                message = friendly_error(exc)
                success = False
            finally:
                try:
                    backend.close()
                except Exception:
                    pass

            self.after(0, lambda: self._finish_test(message, success))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_test(self, message, success):
        self.test_button.state(["!disabled"])
        self.result_var.set(("✓ " if success else "✗ ") + message)
        self.result_label.configure(
            foreground=self.app.theme.c["ok"] if success
            else self.app.theme.c["err"]
        )

    def edit_profile(self, profile):
        self.editing_id = profile.id
        self.form_title.set("EDIT CONNECTION: %s" % profile.name)
        self.name_var.set(profile.name)
        self.domain_var.set(profile.domain)
        self.host_var.set(profile.host)
        self.username_var.set(profile.username)
        self.password_entry.set(profile.password)
        self.type_var.set(profile.conn_type)
        self.port_var.set(str(profile.port))
        self.remote_dir_var.set(profile.remote_dir)
        self.timeout_var.set(str(profile.timeout))
        self.passive_var.set(profile.passive)
        self.verify_tls_var.set(profile.verify_tls)
        self.save_password_var.set(profile.save_password)
        self.result_var.set("")

    def edit_selected(self):
        profile = self.selected_profile()
        if not profile:
            messagebox.showinfo(
                "Select Connection",
                "Select a saved connection first."
            )
            return
        self.edit_profile(profile)

    def delete_selected(self):
        profile = self.selected_profile()
        if not profile:
            messagebox.showinfo(
                "Select Connection",
                "Select a saved connection first."
            )
            return

        if not messagebox.askyesno(
            "Delete Connection",
            "Delete '%s'?\n\nThis cannot be undone." % profile.name
        ):
            return

        self.app.profile_store.delete(profile.id)
        self.refresh_profiles()
        self.app.refresh_profile_choices()
        self.clear_form()

    def clear_form(self):
        self.editing_id = None
        self.form_title.set("ADD NEW CONNECTION")
        self.name_var.set("")
        self.domain_var.set("")
        self.host_var.set("")
        self.username_var.set("")
        self.password_entry.set("")
        self.type_var.set(CONN_FTP)
        self.port_var.set("21")
        self.remote_dir_var.set("/public_html/")
        self.timeout_var.set(str(self.app.settings.get("timeout", 30)))
        self.passive_var.set(bool(self.app.settings.get("passive", True)))
        self.verify_tls_var.set(
            bool(self.app.settings.get("verify_tls", True))
        )
        self.save_password_var.set(
            bool(self.app.settings.get("save_passwords", True))
        )
        self.result_var.set("")


class WebsiteManagerPage(BasePage):
    page_name = "Website Manager"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text="Website Manager", style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="View and manage saved hosting accounts.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", padx=24, pady=(0, 8))

        ttk.Button(
            toolbar, text="+ New Connection", style="Accent.TButton",
            command=lambda: self.app.show_page("New Connection")
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            toolbar, text="Refresh", style="Ghost.TButton",
            command=self.on_show
        ).pack(side="left")

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=24, pady=(0, 8))

        columns = ("name", "domain", "host", "username", "type", "port", "directory")
        self.tree = ttk.Treeview(frame, columns=columns, show="headings")

        headings = {
            "name": ("Website", 150),
            "domain": ("Domain", 150),
            "host": ("FTP Host", 180),
            "username": ("Username", 130),
            "type": ("Type", 110),
            "port": ("Port", 55),
            "directory": ("Remote Directory", 160),
        }

        for column in columns:
            title, width = headings[column]
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=50)

        scrollbar = ttk.Scrollbar(
            frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", lambda _e: self.edit_selected())

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=24, pady=(0, 16))

        ttk.Button(
            actions, text="Edit", style="Ghost.TButton",
            command=self.edit_selected
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            actions, text="Test Connection", style="Ghost.TButton",
            command=self.test_selected
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            actions, text="Delete", style="Danger.TButton",
            command=self.delete_selected
        ).pack(side="left")

    def on_show(self):
        self.tree.delete(*self.tree.get_children())
        for profile in self.app.profile_store.profiles:
            self.tree.insert(
                "", "end", iid=profile.id,
                values=(
                    profile.name,
                    profile.domain,
                    profile.host,
                    profile.username,
                    profile.conn_type,
                    profile.port,
                    profile.remote_dir,
                )
            )

    def selected_profile(self):
        selection = self.tree.selection()
        if not selection:
            return None
        return self.app.profile_store.get(selection[0])

    def edit_selected(self):
        profile = self.selected_profile()
        if not profile:
            messagebox.showinfo("Select Connection", "Select a connection first.")
            return

        self.app.show_page("New Connection")
        self.app.pages["New Connection"].edit_profile(profile)

    def test_selected(self):
        profile = self.selected_profile()
        if not profile:
            messagebox.showinfo("Select Connection", "Select a connection first.")
            return

        self.app.status_bar.set("Testing connection to %s ..." % profile.host)

        def worker():
            backend = make_backend(profile, "TEST")
            try:
                backend.connect()
                current = backend.pwd()
                backend.close()
                message = "Connected successfully.\nCurrent directory: %s" % current
                success = True
            except Exception as exc:
                message = friendly_error(exc)
                success = False
                try:
                    backend.close()
                except Exception:
                    pass

            self.after(
                0,
                lambda: self._show_test_result(profile, message, success)
            )

        threading.Thread(target=worker, daemon=True).start()

    def _show_test_result(self, profile, message, success):
        self.app.status_bar.set(
            "Connection test completed: %s" % profile.name
        )
        if success:
            messagebox.showinfo("Connection Successful", message)
        else:
            messagebox.showerror("Connection Failed", message)

    def delete_selected(self):
        profile = self.selected_profile()
        if not profile:
            messagebox.showinfo("Select Connection", "Select a connection first.")
            return

        if messagebox.askyesno(
            "Delete Connection",
            "Delete '%s' permanently?" % profile.name
        ):
            self.app.profile_store.delete(profile.id)
            self.app.refresh_profile_choices()
            self.on_show()


class FileManagerPage(BasePage):
    page_name = "File Manager"

    def __init__(self, parent, app):
        super().__init__(parent, app)
        self.left_backend = None
        self.right_backend = None

        ttk.Label(self, text="Dual-Panel File Manager", style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Browse and transfer files between two hosting accounts.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        connection_bar = ttk.Frame(self, style="Card.TFrame", padding=10)
        connection_bar.pack(fill="x", padx=24, pady=(0, 8))

        self.left_var = tk.StringVar()
        self.right_var = tk.StringVar()

        ttk.Label(connection_bar, text="Left:",
                  style="CardMuted.TLabel").pack(side="left")
        self.left_combo = ttk.Combobox(
            connection_bar, textvariable=self.left_var,
            state="readonly", width=28
        )
        self.left_combo.pack(side="left", padx=(5, 5))
        ttk.Button(
            connection_bar, text="Connect Left", style="Accent.TButton",
            command=lambda: self.connect_side("left")
        ).pack(side="left", padx=(0, 16))

        ttk.Label(connection_bar, text="Right:",
                  style="CardMuted.TLabel").pack(side="left")
        self.right_combo = ttk.Combobox(
            connection_bar, textvariable=self.right_var,
            state="readonly", width=28
        )
        self.right_combo.pack(side="left", padx=(5, 5))
        ttk.Button(
            connection_bar, text="Connect Right", style="Accent.TButton",
            command=lambda: self.connect_side("right")
        ).pack(side="left")

        panels = ttk.Frame(self)
        panels.pack(fill="both", expand=True, padx=24, pady=(0, 6))

        self.left_panel = FileBrowserPanel(
            panels, "LEFT — SOURCE", self.app.theme
        )
        self.left_panel.pack(side="left", fill="both", expand=True, padx=(0, 5))

        middle = ttk.Frame(panels)
        middle.pack(side="left", fill="y", padx=4)

        ttk.Button(
            middle, text="Copy →", style="Orange.TButton",
            command=self.copy_left_to_right
        ).pack(pady=(90, 5))
        ttk.Button(
            middle, text="← Copy", style="Orange.TButton",
            command=self.copy_right_to_left
        ).pack(pady=5)
        ttk.Separator(middle).pack(fill="x", pady=10)
        ttk.Button(
            middle, text="Rename Left", style="Ghost.TButton",
            command=self.left_panel.rename_selected
        ).pack(fill="x", pady=3)
        ttk.Button(
            middle, text="Delete Left", style="Danger.TButton",
            command=self.left_panel.delete_selected
        ).pack(fill="x", pady=3)
        ttk.Button(
            middle, text="Rename Right", style="Ghost.TButton",
            command=lambda: self.right_panel.rename_selected()
        ).pack(fill="x", pady=(14, 3))
        ttk.Button(
            middle, text="Delete Right", style="Danger.TButton",
            command=lambda: self.right_panel.delete_selected()
        ).pack(fill="x", pady=3)

        self.right_panel = FileBrowserPanel(
            panels, "RIGHT — DESTINATION", self.app.theme
        )
        self.right_panel.pack(side="left", fill="both", expand=True, padx=(5, 0))

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", padx=24, pady=(0, 14))

        ttk.Button(
            bottom, text="Download Selected Left File", style="Ghost.TButton",
            command=self.download_selected
        ).pack(side="left", padx=(0, 5))
        ttk.Button(
            bottom, text="Upload Local File to Right", style="Ghost.TButton",
            command=self.upload_local
        ).pack(side="left")

    def on_show(self):
        choices = self.app.profile_store.labels()
        self.left_combo.configure(values=choices)
        self.right_combo.configure(values=choices)

        if choices and self.left_var.get() not in choices:
            self.left_var.set(choices[0])
        if len(choices) > 1 and self.right_var.get() not in choices:
            self.right_var.set(choices[1])
        elif choices and self.right_var.get() not in choices:
            self.right_var.set(choices[0])

    def connect_side(self, side):
        label = self.left_var.get() if side == "left" else self.right_var.get()
        profile = self.app.profile_store.by_label(label)

        if not profile:
            messagebox.showerror("No Connection", "Select a saved connection.")
            return

        self.app.status_bar.set(
            "Connecting %s panel to %s ..." % (side, profile.host)
        )

        def worker():
            backend = make_backend(profile, side.upper())
            try:
                backend.connect()
                error = None
            except Exception as exc:
                error = friendly_error(exc)

            self.after(
                0,
                lambda: self._finish_connect_side(side, backend, error)
            )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_connect_side(self, side, backend, error):
        if error:
            messagebox.showerror("Connection Failed", error)
            self.app.status_bar.set("Connection failed.")
            return

        if side == "left":
            if self.left_backend:
                try:
                    self.left_backend.close()
                except Exception:
                    pass
            self.left_backend = backend
            self.left_panel.set_backend(backend)
        else:
            if self.right_backend:
                try:
                    self.right_backend.close()
                except Exception:
                    pass
            self.right_backend = backend
            self.right_panel.set_backend(backend)

        self.app.status_bar.set(
            "%s panel connected to %s."
            % (side.title(), backend.profile.host)
        )

    def copy_left_to_right(self):
        self.copy_selected(
            self.left_panel, self.left_backend,
            self.right_panel, self.right_backend
        )

    def copy_right_to_left(self):
        self.copy_selected(
            self.right_panel, self.right_backend,
            self.left_panel, self.left_backend
        )

    def copy_selected(self, source_panel, source_backend,
                      destination_panel, destination_backend):
        if not source_backend or not source_backend.connected:
            messagebox.showerror("Not Connected", "Connect the source panel first.")
            return
        if not destination_backend or not destination_backend.connected:
            messagebox.showerror(
                "Not Connected", "Connect the destination panel first."
            )
            return

        selected = source_panel.get_selected_entries()
        if not selected:
            messagebox.showinfo(
                "Select Items", "Select one or more files or folders."
            )
            return

        if not messagebox.askyesno(
            "Confirm Transfer",
            "Copy %d selected item(s) to:\n%s"
            % (len(selected), destination_panel.cwd)
        ):
            return

        roots = [
            {
                "path": path,
                "is_dir": entry.is_dir,
                "contents_only": False,
            }
            for entry, path in selected
        ]

        options = {
            "mode": self.app.settings.get("transfer_mode", MODE_AUTO),
            "existing": self.app.settings.get(
                "existing_action", EXISTING_SKIP
            ),
            "retries": int(self.app.settings.get("max_retries", 3)),
            "chunk": int(self.app.settings.get("chunk_size", 65536)),
            "verify": bool(self.app.settings.get("verify_transfer", True)),
            "exclude": [],
            "ext_filter": None,
            "fxp_timeout": int(self.app.settings.get("fxp_timeout", 900)),
        }

        dialog = TransferDialog(
            self,
            source_backend.profile,
            destination_backend.profile,
            roots,
            destination_panel.cwd,
            options,
            on_complete=destination_panel.refresh
        )
        dialog.grab_set()

    def download_selected(self):
        if not self.left_backend or not self.left_backend.connected:
            messagebox.showerror("Not Connected", "Connect the left panel first.")
            return

        selected = self.left_panel.get_selected_entries()
        if len(selected) != 1 or selected[0][0].is_dir:
            messagebox.showinfo(
                "Select File", "Select exactly one file on the left."
            )
            return

        entry, remote_path = selected[0]
        local_path = filedialog.asksaveasfilename(
            title="Save Downloaded File",
            initialfile=entry.name
        )
        if not local_path:
            return

        self.app.status_bar.set("Downloading %s ..." % entry.name)

        def worker():
            stream = None
            try:
                stream = self.left_backend.open_read_stream(
                    remote_path,
                    chunk=int(self.app.settings.get("chunk_size", 65536))
                )
                with open(local_path, "wb") as handle:
                    while True:
                        block = stream.read(
                            int(self.app.settings.get("chunk_size", 65536))
                        )
                        if not block:
                            break
                        handle.write(block)
                error = None
            except Exception as exc:
                error = friendly_error(exc)
            finally:
                if stream:
                    try:
                        stream.close()
                    except Exception:
                        pass

            self.after(
                0,
                lambda: self._finish_local_operation(
                    "Download", local_path, error
                )
            )

        threading.Thread(target=worker, daemon=True).start()

    def upload_local(self):
        if not self.right_backend or not self.right_backend.connected:
            messagebox.showerror("Not Connected", "Connect the right panel first.")
            return

        local_path = filedialog.askopenfilename(title="Select File to Upload")
        if not local_path:
            return

        remote_path = safe_join(
            self.right_panel.cwd,
            os.path.basename(local_path)
        )
        self.app.status_bar.set("Uploading %s ..." % os.path.basename(local_path))

        def worker():
            stream = LocalFileStream(local_path)
            try:
                self.right_backend.write_stream(
                    remote_path,
                    stream,
                    chunk=int(self.app.settings.get("chunk_size", 65536))
                )
                error = None
            except Exception as exc:
                error = friendly_error(exc)
            finally:
                stream.close()

            self.after(
                0,
                lambda: self._finish_local_operation(
                    "Upload", remote_path, error,
                    refresh=self.right_panel.refresh
                )
            )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_local_operation(self, action, path, error, refresh=None):
        if refresh:
            refresh()

        if error:
            self.app.status_bar.set("%s failed." % action)
            messagebox.showerror("%s Failed" % action, error)
        else:
            self.app.status_bar.set("%s completed." % action)
            messagebox.showinfo(
                "%s Completed" % action,
                "%s completed successfully:\n%s" % (action, path)
            )


class TransferDialog(tk.Toplevel):
    def __init__(self, parent, source_profile, destination_profile,
                 roots, destination_directory, options, on_complete=None):
        super().__init__(parent)
        self.title("File Transfer")
        self.geometry("760x520")
        self.minsize(640, 420)
        self.transient(parent.winfo_toplevel())
        self.protocol("WM_DELETE_WINDOW", self.request_close)
        self.on_complete = on_complete
        self.engine = None
        self.finished = False

        self.configure(bg=parent.app.theme.c["bg"])

        wrapper = ttk.Frame(self, padding=16)
        wrapper.pack(fill="both", expand=True)

        ttk.Label(wrapper, text="Transfer Monitor",
                  style="H1.TLabel").pack(anchor="w")

        self.status_var = tk.StringVar(value="Starting ...")
        self.file_var = tk.StringVar(value="--")
        self.mode_var = tk.StringVar(value="--")
        self.stats_var = tk.StringVar(value="0 files")
        self.speed_var = tk.StringVar(value="0 B/s")
        self.percent_var = tk.StringVar(value="0%")

        info = ttk.Frame(wrapper, style="Card.TFrame", padding=12)
        info.pack(fill="x", pady=10)

        for label, variable in (
            ("Status:", self.status_var),
            ("Current File:", self.file_var),
            ("Mode:", self.mode_var),
            ("Progress:", self.stats_var),
            ("Speed / ETA:", self.speed_var),
        ):
            row = ttk.Frame(info, style="Card.TFrame")
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label, width=16, anchor="e",
                      style="CardMuted.TLabel").pack(side="left")
            ttk.Label(row, textvariable=variable, style="Card.TLabel",
                      wraplength=550).pack(side="left", padx=(8, 0))

        progress_row = ttk.Frame(wrapper)
        progress_row.pack(fill="x")
        ttk.Label(progress_row, textvariable=self.percent_var,
                  width=6).pack(side="left")
        self.progress = ttk.Progressbar(
            progress_row, orient="horizontal",
            mode="determinate", maximum=100
        )
        self.progress.pack(side="left", fill="x", expand=True)

        self.log = LogWidget(wrapper, height=13)
        self.log.pack(fill="both", expand=True, pady=10)

        buttons = ttk.Frame(wrapper)
        buttons.pack(fill="x")

        self.pause_button = ttk.Button(
            buttons, text="Pause", style="Ghost.TButton",
            command=self.toggle_pause
        )
        self.pause_button.pack(side="left", padx=(0, 5))

        self.cancel_button = ttk.Button(
            buttons, text="Cancel", style="Danger.TButton",
            command=self.cancel
        )
        self.cancel_button.pack(side="left")

        self.close_button = ttk.Button(
            buttons, text="Close", style="Accent.TButton",
            command=self.destroy, state="disabled"
        )
        self.close_button.pack(side="right")

        self.engine = TransferEngine(
            source_profile,
            destination_profile,
            roots,
            destination_directory,
            options,
            self.receive_event
        )
        self.engine.start()

    def receive_event(self, event):
        try:
            self.after(0, self.handle_event, event)
        except Exception:
            pass

    def handle_event(self, event):
        kind = event.get("type")

        if kind == "log":
            self.log.append(
                event.get("message", ""),
                event.get("level", "info")
            )
        elif kind == "status":
            self.status_var.set(event.get("text", ""))
        elif kind == "scan":
            self.status_var.set(
                "Scanning: %d files, %s"
                % (
                    event.get("files", 0),
                    human_bytes(event.get("bytes", 0)),
                )
            )
        elif kind == "scan_done":
            self.status_var.set(
                "Scan complete: %d files, %s"
                % (
                    event.get("files", 0),
                    human_bytes(event.get("bytes", 0)),
                )
            )
        elif kind == "mode":
            self.mode_var.set(event.get("mode", "--"))
        elif kind == "progress":
            total_bytes = int(event.get("total_bytes", 0) or 0)
            sent_bytes = int(event.get("sent_bytes", 0) or 0)
            percentage = (
                sent_bytes * 100.0 / total_bytes if total_bytes else 0
            )
            self.progress["value"] = min(100, percentage)
            self.percent_var.set("%.1f%%" % percentage)
            self.file_var.set(event.get("file_name", "--") or "--")
            self.mode_var.set(event.get("mode", "--"))
            self.stats_var.set(
                "%d completed, %d skipped, %d failed of %d • %s / %s"
                % (
                    event.get("done", 0),
                    event.get("skipped", 0),
                    event.get("failed", 0),
                    event.get("total_files", 0),
                    human_bytes(sent_bytes),
                    human_bytes(total_bytes),
                )
            )
            self.speed_var.set(
                "%s/s • ETA %s"
                % (
                    human_bytes(event.get("speed", 0)),
                    human_time(event.get("eta", 0)),
                )
            )
        elif kind == "done":
            self.finished = True
            summary = event.get("summary", {})
            self.status_var.set(
                "Transfer %s: %d completed, %d skipped, %d failed"
                % (
                    summary.get("status", "finished"),
                    summary.get("files_ok", 0),
                    summary.get("files_skipped", 0),
                    summary.get("files_failed", 0),
                )
            )
            self.pause_button.state(["disabled"])
            self.cancel_button.state(["disabled"])
            self.close_button.state(["!disabled"])
            self.progress["value"] = (
                100 if summary.get("status") == "completed"
                else self.progress["value"]
            )
            self.master.app.history.add(summary)
            self.master.app.status_bar.set(self.status_var.get())

            if self.on_complete:
                try:
                    self.on_complete()
                except Exception:
                    pass

    def toggle_pause(self):
        if not self.engine or self.finished:
            return

        if self.engine.control.paused:
            self.engine.resume()
            self.pause_button.configure(text="Pause")
        else:
            self.engine.pause()
            self.pause_button.configure(text="Resume")

    def cancel(self):
        if not self.engine or self.finished:
            return

        if messagebox.askyesno(
            "Cancel Transfer",
            "Cancel the running transfer?",
            parent=self
        ):
            self.engine.cancel()

    def request_close(self):
        if self.engine and self.engine.is_alive() and not self.finished:
            if not messagebox.askyesno(
                "Transfer Running",
                "Cancel the transfer and close this window?",
                parent=self
            ):
                return
            self.engine.cancel()
        self.destroy()


class WebsiteTransferPage(BasePage):
    page_name = "Website Transfer"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text="Website-to-Website Transfer",
                  style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Transfer complete websites or selected file types between "
                 "independent hosting accounts.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        body = ttk.Frame(self)
        body.pack(fill="both", expand=True, padx=24, pady=(0, 16))

        source_card = ttk.Frame(body, style="Card.TFrame", padding=16)
        source_card.pack(fill="x", pady=(0, 8))

        self.source_var = tk.StringVar()
        self.destination_var = tk.StringVar()
        self.source_dir_var = tk.StringVar(value="/public_html/")
        self.destination_dir_var = tk.StringVar(value="/public_html/")

        ttk.Label(source_card, text="SOURCE",
                  style="CardHead.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(source_card, text="Hosting Account",
                  style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 8), pady=4)
        self.source_combo = ttk.Combobox(
            source_card, textvariable=self.source_var,
            state="readonly", width=48
        )
        self.source_combo.grid(row=1, column=1, sticky="ew", pady=4)
        self.source_combo.bind(
            "<<ComboboxSelected>>", self.source_changed
        )

        ttk.Label(source_card, text="Source Directory",
                  style="CardMuted.TLabel").grid(
            row=2, column=0, sticky="e", padx=(0, 8), pady=4)
        ttk.Entry(
            source_card, textvariable=self.source_dir_var
        ).grid(row=2, column=1, sticky="ew", pady=4)
        source_card.columnconfigure(1, weight=1)

        destination_card = ttk.Frame(body, style="Card.TFrame", padding=16)
        destination_card.pack(fill="x", pady=(0, 8))

        ttk.Label(destination_card, text="DESTINATION",
                  style="CardHead.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Label(destination_card, text="Hosting Account",
                  style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 8), pady=4)
        self.destination_combo = ttk.Combobox(
            destination_card, textvariable=self.destination_var,
            state="readonly", width=48
        )
        self.destination_combo.grid(row=1, column=1, sticky="ew", pady=4)
        self.destination_combo.bind(
            "<<ComboboxSelected>>", self.destination_changed
        )

        ttk.Label(destination_card, text="Destination Directory",
                  style="CardMuted.TLabel").grid(
            row=2, column=0, sticky="e", padx=(0, 8), pady=4)
        ttk.Entry(
            destination_card, textvariable=self.destination_dir_var
        ).grid(row=2, column=1, sticky="ew", pady=4)
        destination_card.columnconfigure(1, weight=1)

        options_card = ttk.Frame(body, style="Card.TFrame", padding=16)
        options_card.pack(fill="both", expand=True)

        ttk.Label(options_card, text="TRANSFER OPTIONS",
                  style="CardHead.TLabel").grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))

        self.preset_var = tk.StringVar(value="Entire website")
        self.mode_var = tk.StringVar(
            value=self.app.settings.get("transfer_mode", MODE_AUTO)
        )
        self.existing_var = tk.StringVar(
            value=self.app.settings.get(
                "existing_action", EXISTING_SKIP
            )
        )
        self.retry_var = tk.IntVar(
            value=int(self.app.settings.get("max_retries", 3))
        )
        self.verify_var = tk.BooleanVar(
            value=bool(self.app.settings.get("verify_transfer", True))
        )
        self.exclude_var = tk.StringVar(
            value=self.app.settings.get("exclude", "")
        )

        ttk.Label(options_card, text="Preset",
                  style="CardMuted.TLabel").grid(
            row=1, column=0, sticky="e", padx=(0, 8), pady=4)
        self.preset_combo = ttk.Combobox(
            options_card, textvariable=self.preset_var,
            values=list(PRESETS.keys()), state="readonly", width=40
        )
        self.preset_combo.grid(
            row=1, column=1, columnspan=3, sticky="ew", pady=4
        )
        self.preset_combo.bind(
            "<<ComboboxSelected>>", self.preset_changed
        )

        ttk.Label(options_card, text="Transfer Mode",
                  style="CardMuted.TLabel").grid(
            row=2, column=0, sticky="ne", padx=(0, 8), pady=4)

        mode_area = ttk.Frame(options_card, style="Card.TFrame")
        mode_area.grid(row=2, column=1, columnspan=3, sticky="w", pady=4)

        for key in (MODE_AUTO, MODE_FXP, MODE_RELAY):
            ttk.Radiobutton(
                mode_area, text=MODE_LABELS[key],
                variable=self.mode_var, value=key,
                style="Card.TCheckbutton"
            ).pack(anchor="w")

        ttk.Label(options_card, text="Existing Files",
                  style="CardMuted.TLabel").grid(
            row=3, column=0, sticky="e", padx=(0, 8), pady=4)

        existing_area = ttk.Frame(options_card, style="Card.TFrame")
        existing_area.grid(row=3, column=1, columnspan=3, sticky="w")

        for text, value in (
            ("Skip", EXISTING_SKIP),
            ("Overwrite", EXISTING_OVERWRITE),
            ("Resume when supported", EXISTING_RESUME),
        ):
            ttk.Radiobutton(
                existing_area, text=text,
                variable=self.existing_var, value=value,
                style="Card.TCheckbutton"
            ).pack(side="left", padx=(0, 14))

        ttk.Label(options_card, text="Retry Attempts",
                  style="CardMuted.TLabel").grid(
            row=4, column=0, sticky="e", padx=(0, 8), pady=4)
        ttk.Spinbox(
            options_card, from_=0, to=10,
            textvariable=self.retry_var, width=8
        ).grid(row=4, column=1, sticky="w", pady=4)

        ttk.Checkbutton(
            options_card, text="Verify destination file size",
            variable=self.verify_var, style="Card.TCheckbutton"
        ).grid(row=4, column=2, columnspan=2, sticky="w", padx=12)

        ttk.Label(options_card, text="Exclude Patterns",
                  style="CardMuted.TLabel").grid(
            row=5, column=0, sticky="e", padx=(0, 8), pady=4)
        ttk.Entry(
            options_card, textvariable=self.exclude_var
        ).grid(row=5, column=1, columnspan=3, sticky="ew", pady=4)

        ttk.Label(
            options_card,
            text="Comma-separated patterns, for example: "
                 "*.log,*.tmp,.git/*,wp-content/cache/*",
            style="CardMuted.TLabel"
        ).grid(row=6, column=1, columnspan=3, sticky="w")

        options_card.columnconfigure(1, weight=1)
        options_card.columnconfigure(2, weight=1)

        action_bar = ttk.Frame(self)
        action_bar.pack(fill="x", padx=24, pady=(0, 18))

        ttk.Button(
            action_bar, text="Analyse Transfer", style="Ghost.TButton",
            command=self.analyse
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            action_bar, text="Start Website Transfer",
            style="Orange.TButton", command=self.start_transfer
        ).pack(side="left")

    def on_show(self):
        choices = self.app.profile_store.labels()
        self.source_combo.configure(values=choices)
        self.destination_combo.configure(values=choices)

        if choices and self.source_var.get() not in choices:
            self.source_var.set(choices[0])
            self.source_changed()

        if len(choices) > 1 and self.destination_var.get() not in choices:
            self.destination_var.set(choices[1])
            self.destination_changed()
        elif choices and self.destination_var.get() not in choices:
            self.destination_var.set(choices[0])
            self.destination_changed()

    def source_changed(self, _event=None):
        profile = self.app.profile_store.by_label(self.source_var.get())
        if profile:
            self.source_dir_var.set(profile.remote_dir or "/")

    def destination_changed(self, _event=None):
        profile = self.app.profile_store.by_label(
            self.destination_var.get()
        )
        if profile:
            self.destination_dir_var.set(profile.remote_dir or "/")

    def preset_changed(self, _event=None):
        profile = self.app.profile_store.by_label(self.source_var.get())
        if not profile:
            return

        base = profile.remote_dir or "/"
        subdirectory = PRESETS[self.preset_var.get()].get("sub", "")
        self.source_dir_var.set(
            safe_join(base, subdirectory) if subdirectory else base
        )

    def validate_selection(self):
        source = self.app.profile_store.by_label(self.source_var.get())
        destination = self.app.profile_store.by_label(
            self.destination_var.get()
        )

        if not source:
            raise ValueError("Select a source connection.")
        if not destination:
            raise ValueError("Select a destination connection.")
        if source.id == destination.id:
            raise ValueError(
                "Source and destination must be different saved connections."
            )

        source_directory = norm_remote(
            self.source_dir_var.get().strip() or source.remote_dir
        )
        destination_directory = norm_remote(
            self.destination_dir_var.get().strip()
            or destination.remote_dir
        )

        return source, destination, source_directory, destination_directory

    def build_options(self):
        preset = PRESETS[self.preset_var.get()]
        return {
            "mode": self.mode_var.get(),
            "existing": self.existing_var.get(),
            "retries": int(self.retry_var.get()),
            "chunk": int(self.app.settings.get("chunk_size", 65536)),
            "verify": self.verify_var.get(),
            "exclude": [
                p.strip()
                for p in self.exclude_var.get().split(",")
                if p.strip()
            ],
            "ext_filter": preset.get("exts"),
            "fxp_timeout": int(
                self.app.settings.get("fxp_timeout", 900)
            ),
        }

    def analyse(self):
        try:
            source, destination, source_directory, destination_directory = \
                self.validate_selection()
        except Exception as exc:
            messagebox.showerror("Invalid Transfer", str(exc))
            return

        mode = MODE_LABELS[self.mode_var.get()]
        text = (
            "Source:\n  %s\n  %s\n\n"
            "Destination:\n  %s\n  %s\n\n"
            "Preset: %s\n"
            "Mode: %s\n"
            "Existing files: %s\n"
            "Verification: %s\n\n"
            "The source directory will be recursively scanned after "
            "connections are established."
            % (
                source.host,
                source_directory,
                destination.host,
                destination_directory,
                self.preset_var.get(),
                mode,
                self.existing_var.get(),
                "Enabled" if self.verify_var.get() else "Disabled",
            )
        )
        messagebox.showinfo("Transfer Analysis", text)

    def start_transfer(self):
        try:
            source, destination, source_directory, destination_directory = \
                self.validate_selection()
        except Exception as exc:
            messagebox.showerror("Invalid Transfer", str(exc))
            return

        if self.existing_var.get() == EXISTING_OVERWRITE:
            overwrite_text = (
                "\n\nWARNING: Existing destination files may be overwritten."
            )
        else:
            overwrite_text = ""

        if not messagebox.askyesno(
            "Confirm Website Transfer",
            "Transfer files from:\n%s:%s\n\nTo:\n%s:%s%s"
            % (
                source.host,
                source_directory,
                destination.host,
                destination_directory,
                overwrite_text,
            )
        ):
            return

        roots = [{
            "path": source_directory,
            "is_dir": True,
            "contents_only": True,
        }]

        dialog = TransferDialog(
            self,
            source,
            destination,
            roots,
            destination_directory,
            self.build_options(),
            on_complete=lambda: self.app.pages[
                "Transfer History"
            ].on_show()
        )
        dialog.grab_set()


class WordPressPage(BasePage):
    page_name = "WordPress Migration"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text="WordPress Migration Assistant",
                  style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Detect WordPress files and review the separate database "
                 "migration requirements.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        warning = ttk.Frame(self, style="Card.TFrame", padding=14)
        warning.pack(fill="x", padx=24, pady=(0, 10))

        ttk.Label(
            warning,
            text="FTP DOES NOT MIGRATE MYSQL DATABASES",
            style="CardHead.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            warning,
            text="A WordPress migration is incomplete until both the website "
                 "files and the MySQL database have been migrated.",
            style="Card.TLabel", wraplength=760
        ).pack(anchor="w", pady=(4, 0))

        detect = ttk.Frame(self, style="Card.TFrame", padding=14)
        detect.pack(fill="x", padx=24, pady=(0, 10))

        self.connection_var = tk.StringVar()
        self.directory_var = tk.StringVar(value="/public_html/")
        self.result_var = tk.StringVar(value="No scan performed.")

        row = ttk.Frame(detect, style="Card.TFrame")
        row.pack(fill="x")

        ttk.Label(row, text="Connection:",
                  style="CardMuted.TLabel").pack(side="left")
        self.connection_combo = ttk.Combobox(
            row, textvariable=self.connection_var,
            state="readonly", width=32
        )
        self.connection_combo.pack(side="left", padx=(6, 12))
        self.connection_combo.bind(
            "<<ComboboxSelected>>", self.connection_changed
        )

        ttk.Label(row, text="WordPress Root:",
                  style="CardMuted.TLabel").pack(side="left")
        ttk.Entry(
            row, textvariable=self.directory_var, width=30
        ).pack(side="left", padx=6)

        self.detect_button = ttk.Button(
            row, text="Detect WordPress", style="Accent.TButton",
            command=self.detect_wordpress
        )
        self.detect_button.pack(side="left")

        ttk.Label(
            detect, textvariable=self.result_var,
            style="Card.TLabel", wraplength=800, justify="left"
        ).pack(anchor="w", fill="x", pady=(12, 0))

        database = ttk.Frame(self, style="Card.TFrame", padding=14)
        database.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        ttk.Label(database, text="DATABASE MIGRATION STEPS",
                  style="CardHead.TLabel").pack(anchor="w")

        instructions = (
            "1. Open phpMyAdmin on the source cPanel account.\n"
            "2. Select the WordPress database and export it as SQL.\n"
            "3. Create a new MySQL database and database user on the destination.\n"
            "4. Assign the user to the database with all required privileges.\n"
            "5. Import the SQL file into the destination database using phpMyAdmin.\n"
            "6. Update DB_NAME, DB_USER, DB_PASSWORD and DB_HOST in wp-config.php.\n"
            "7. If the domain changed, update the WordPress siteurl and home values.\n"
            "8. Clear caches and test the destination website before changing DNS.\n\n"
            "Passwords detected in wp-config.php are never displayed or logged."
        )

        ttk.Label(
            database, text=instructions,
            style="Card.TLabel", justify="left",
            font=(FONT_MONO, 9)
        ).pack(anchor="w", pady=(8, 0))

        buttons = ttk.Frame(self)
        buttons.pack(fill="x", padx=24, pady=(0, 16))

        ttk.Button(
            buttons, text="Open Website Transfer",
            style="Orange.TButton",
            command=self.open_transfer
        ).pack(side="left")

    def on_show(self):
        choices = self.app.profile_store.labels()
        self.connection_combo.configure(values=choices)

        if choices and self.connection_var.get() not in choices:
            self.connection_var.set(choices[0])
            self.connection_changed()

    def connection_changed(self, _event=None):
        profile = self.app.profile_store.by_label(
            self.connection_var.get()
        )
        if profile:
            self.directory_var.set(profile.remote_dir or "/")

    def detect_wordpress(self):
        profile = self.app.profile_store.by_label(
            self.connection_var.get()
        )
        if not profile:
            messagebox.showerror(
                "No Connection", "Select a saved connection."
            )
            return

        root = norm_remote(self.directory_var.get().strip() or "/")
        self.detect_button.state(["disabled"])
        self.result_var.set("Connecting and checking WordPress files ...")

        def worker():
            backend = make_backend(profile, "WORDPRESS")
            try:
                backend.connect()
                entries = backend.listdir(root)
                names = {e.name for e in entries}

                required = {
                    "wp-admin",
                    "wp-content",
                    "wp-includes",
                    "wp-config.php",
                }
                found = sorted(required.intersection(names))
                missing = sorted(required.difference(names))
                is_wordpress = len(found) >= 3

                config_data = {}
                if "wp-config.php" in names:
                    raw = backend.read_small_file(
                        safe_join(root, "wp-config.php"),
                        max_bytes=262144
                    )
                    text = raw.decode("utf-8", errors="replace")

                    for key in ("DB_NAME", "DB_USER", "DB_HOST"):
                        match = re.search(
                            r"define\s*\(\s*['\"]%s['\"]\s*,\s*['\"]([^'\"]*)"
                            % re.escape(key),
                            text,
                            re.I
                        )
                        if match:
                            config_data[key] = match.group(1)

                    if re.search(
                        r"define\s*\(\s*['\"]DB_PASSWORD['\"]",
                        text,
                        re.I
                    ):
                        config_data["DB_PASSWORD"] = "******** (hidden)"

                backend.close()

                lines = [
                    "WordPress installation detected."
                    if is_wordpress else
                    "A complete WordPress installation was not confirmed.",
                    "",
                    "Found: %s" % (
                        ", ".join(found) if found else "None"
                    ),
                    "Missing: %s" % (
                        ", ".join(missing) if missing else "None"
                    ),
                ]

                if config_data:
                    lines.extend(["", "Database configuration:"])
                    for key, value in config_data.items():
                        lines.append("  %s = %s" % (key, value))

                lines.extend([
                    "",
                    "The MySQL database has NOT been migrated by this scan."
                ])
                result = "\n".join(lines)
                error = None
            except Exception as exc:
                result = ""
                error = friendly_error(exc)
                try:
                    backend.close()
                except Exception:
                    pass

            self.after(
                0,
                lambda: self._finish_detection(result, error)
            )

        threading.Thread(target=worker, daemon=True).start()

    def _finish_detection(self, result, error):
        self.detect_button.state(["!disabled"])
        if error:
            self.result_var.set("Detection failed:\n" + error)
        else:
            self.result_var.set(result)

    def open_transfer(self):
        profile = self.app.profile_store.by_label(
            self.connection_var.get()
        )
        self.app.show_page("Website Transfer")

        transfer_page = self.app.pages["Website Transfer"]
        if profile:
            transfer_page.source_var.set(profile.label)
            transfer_page.source_dir_var.set(
                self.directory_var.get().strip() or profile.remote_dir
            )
        transfer_page.preset_var.set(
            "WordPress website (all files)"
        )


class TransferHistoryPage(BasePage):
    page_name = "Transfer History"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text="Transfer History", style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Review and export completed transfer job summaries.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=24)

        columns = (
            "time", "source", "destination", "status",
            "files", "failed", "bytes", "mode", "duration"
        )
        self.tree = ttk.Treeview(frame, columns=columns, show="headings")

        configuration = {
            "time": ("Time", 135),
            "source": ("Source", 125),
            "destination": ("Destination", 125),
            "status": ("Status", 120),
            "files": ("Completed", 75),
            "failed": ("Failed", 60),
            "bytes": ("Data", 90),
            "mode": ("Mode", 110),
            "duration": ("Duration", 80),
        }

        for column in columns:
            title, width = configuration[column]
            self.tree.heading(column, text=title)
            self.tree.column(column, width=width, minwidth=50)

        scrollbar = ttk.Scrollbar(
            frame, orient="vertical", command=self.tree.yview
        )
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=24, pady=12)

        ttk.Button(
            actions, text="Export CSV", style="Ghost.TButton",
            command=self.export_csv
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            actions, text="Clear History", style="Danger.TButton",
            command=self.clear_history
        ).pack(side="left")

    def on_show(self):
        self.tree.delete(*self.tree.get_children())

        for index, record in enumerate(reversed(self.app.history.records)):
            self.tree.insert(
                "", "end", iid="record_%d" % index,
                values=(
                    record.get("time", ""),
                    record.get("source", ""),
                    record.get("destination", ""),
                    record.get("status", ""),
                    record.get("files_ok", 0),
                    record.get("files_failed", 0),
                    human_bytes(record.get("bytes", 0)),
                    record.get("mode", ""),
                    human_time(record.get("duration", 0)),
                )
            )

    def export_csv(self):
        path = filedialog.asksaveasfilename(
            title="Export Transfer History",
            defaultextension=".csv",
            filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")]
        )
        if not path:
            return

        fields = [
            "time", "source", "source_host",
            "destination", "destination_host", "dest_dir",
            "files_total", "files_ok", "files_skipped",
            "files_failed", "bytes", "mode",
            "fxp_note", "duration", "status", "error",
        ]

        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fields)
                writer.writeheader()
                for record in self.app.history.records:
                    writer.writerow({
                        key: record.get(key, "") for key in fields
                    })
        except Exception as exc:
            messagebox.showerror("Export Failed", str(exc))
            return

        messagebox.showinfo(
            "History Exported",
            "Transfer history saved to:\n%s" % path
        )

    def clear_history(self):
        if not self.app.history.records:
            return

        if messagebox.askyesno(
            "Clear Transfer History",
            "Delete all transfer history records?"
        ):
            self.app.history.clear()
            self.on_show()
            self.app.status_bar.set("Transfer history cleared.")


class SettingsPage(BasePage):
    page_name = "Settings"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        ttk.Label(self, text="Settings", style="H1.TLabel").pack(
            anchor="w", padx=24, pady=(24, 0))
        ttk.Label(
            self,
            text="Configure default connection and transfer behaviour.",
            style="Muted.TLabel"
        ).pack(anchor="w", padx=24)
        ttk.Separator(self).pack(fill="x", padx=24, pady=12)

        card = ttk.Frame(self, style="Card.TFrame", padding=16)
        card.pack(fill="both", expand=True, padx=24, pady=(0, 10))
        card.columnconfigure(1, weight=1)

        self.default_port_var = tk.IntVar()
        self.chunk_label_var = tk.StringVar()
        self.retry_var = tk.IntVar()
        self.timeout_var = tk.IntVar()
        self.fxp_timeout_var = tk.IntVar()
        self.passive_var = tk.BooleanVar()
        self.verify_tls_var = tk.BooleanVar()
        self.verify_transfer_var = tk.BooleanVar()
        self.save_passwords_var = tk.BooleanVar()
        self.theme_var = tk.StringVar()
        self.existing_var = tk.StringVar()
        self.mode_var = tk.StringVar()
        self.exclude_var = tk.StringVar()

        row = 0

        def label(text, current_row):
            ttk.Label(
                card, text=text, style="CardMuted.TLabel"
            ).grid(
                row=current_row, column=0,
                sticky="e", padx=(0, 10), pady=5
            )

        label("Default FTP Port", row)
        ttk.Spinbox(
            card, from_=1, to=65535,
            textvariable=self.default_port_var, width=12
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Transfer Chunk Size", row)
        self.chunk_combo = ttk.Combobox(
            card, textvariable=self.chunk_label_var,
            values=[name for name, _value in CHUNK_CHOICES],
            state="readonly", width=18
        )
        self.chunk_combo.grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Maximum Retry Attempts", row)
        ttk.Spinbox(
            card, from_=0, to=10,
            textvariable=self.retry_var, width=12
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Connection Timeout", row)
        ttk.Spinbox(
            card, from_=5, to=300,
            textvariable=self.timeout_var, width=12
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("FXP Completion Timeout", row)
        ttk.Spinbox(
            card, from_=30, to=7200,
            textvariable=self.fxp_timeout_var, width=12
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Default Existing-file Action", row)
        ttk.Combobox(
            card, textvariable=self.existing_var,
            values=[EXISTING_SKIP, EXISTING_OVERWRITE, EXISTING_RESUME],
            state="readonly", width=18
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Default Transfer Mode", row)
        ttk.Combobox(
            card, textvariable=self.mode_var,
            values=[MODE_AUTO, MODE_FXP, MODE_RELAY],
            state="readonly", width=18
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Theme", row)
        ttk.Combobox(
            card, textvariable=self.theme_var,
            values=["dark", "light"], state="readonly", width=18
        ).grid(row=row, column=1, sticky="w", pady=5)
        row += 1

        label("Default Exclude Patterns", row)
        ttk.Entry(
            card, textvariable=self.exclude_var
        ).grid(row=row, column=1, sticky="ew", pady=5)
        row += 1

        checks = ttk.Frame(card, style="Card.TFrame")
        checks.grid(
            row=row, column=0, columnspan=2,
            sticky="w", pady=(10, 5)
        )

        for text, variable in (
            ("Passive Mode", self.passive_var),
            ("Verify TLS Certificates", self.verify_tls_var),
            ("Verify Transferred File Sizes", self.verify_transfer_var),
            ("Save Passwords", self.save_passwords_var),
        ):
            ttk.Checkbutton(
                checks, text=text, variable=variable,
                style="Card.TCheckbutton"
            ).pack(anchor="w", pady=2)

        row += 1

        vault_style = "Ok.TLabel" if self.app.vault.is_strong else "Warn.TLabel"
        ttk.Label(
            card,
            text="Credential storage: %s" % self.app.vault.mode,
            style=vault_style
        ).grid(
            row=row, column=0, columnspan=2,
            sticky="w", pady=(12, 4)
        )

        actions = ttk.Frame(self)
        actions.pack(fill="x", padx=24, pady=(0, 16))

        ttk.Button(
            actions, text="Save Settings", style="Accent.TButton",
            command=self.save_settings
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            actions, text="Restore Defaults", style="Ghost.TButton",
            command=self.restore_defaults
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            actions, text="Open Data Folder", style="Ghost.TButton",
            command=self.open_data_folder
        ).pack(side="left")

    def on_show(self):
        settings = self.app.settings
        self.default_port_var.set(
            int(settings.get("default_port", 21))
        )
        chunk = int(settings.get("chunk_size", 65536))
        self.chunk_label_var.set(
            next(
                (name for name, value in CHUNK_CHOICES if value == chunk),
                "64 KB"
            )
        )
        self.retry_var.set(int(settings.get("max_retries", 3)))
        self.timeout_var.set(int(settings.get("timeout", 30)))
        self.fxp_timeout_var.set(
            int(settings.get("fxp_timeout", 900))
        )
        self.passive_var.set(
            bool(settings.get("passive", True))
        )
        self.verify_tls_var.set(
            bool(settings.get("verify_tls", True))
        )
        self.verify_transfer_var.set(
            bool(settings.get("verify_transfer", True))
        )
        self.save_passwords_var.set(
            bool(settings.get("save_passwords", True))
        )
        self.theme_var.set(settings.get("theme", "dark"))
        self.existing_var.set(
            settings.get("existing_action", EXISTING_SKIP)
        )
        self.mode_var.set(
            settings.get("transfer_mode", MODE_AUTO)
        )
        self.exclude_var.set(settings.get("exclude", ""))

    def save_settings(self):
        chunk_map = dict(CHUNK_CHOICES)
        settings = self.app.settings

        settings.set("default_port", int(self.default_port_var.get()))
        settings.set(
            "chunk_size",
            int(chunk_map.get(self.chunk_label_var.get(), 65536))
        )
        settings.set("max_retries", int(self.retry_var.get()))
        settings.set("timeout", int(self.timeout_var.get()))
        settings.set("fxp_timeout", int(self.fxp_timeout_var.get()))
        settings.set("passive", bool(self.passive_var.get()))
        settings.set("verify_tls", bool(self.verify_tls_var.get()))
        settings.set(
            "verify_transfer",
            bool(self.verify_transfer_var.get())
        )
        settings.set(
            "save_passwords",
            bool(self.save_passwords_var.get())
        )
        settings.set("theme", self.theme_var.get())
        settings.set("existing_action", self.existing_var.get())
        settings.set("transfer_mode", self.mode_var.get())
        settings.set("exclude", self.exclude_var.get().strip())

        try:
            settings.save()
        except Exception as exc:
            messagebox.showerror("Cannot Save Settings", str(exc))
            return

        self.app.apply_theme(self.theme_var.get())
        self.app.status_bar.set("Settings saved.")
        messagebox.showinfo("Settings Saved", "Settings saved successfully.")

    def restore_defaults(self):
        if not messagebox.askyesno(
            "Restore Defaults",
            "Restore all application settings to their defaults?"
        ):
            return

        self.app.settings.data = dict(DEFAULT_SETTINGS)
        self.app.settings.save()
        self.on_show()
        self.app.apply_theme(DEFAULT_SETTINGS["theme"])

    def open_data_folder(self):
        try:
            if sys.platform == "win32":
                os.startfile(DATA_DIR)
            elif sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", DATA_DIR])
            else:
                import subprocess
                subprocess.Popen(["xdg-open", DATA_DIR])
        except Exception as exc:
            messagebox.showerror("Cannot Open Folder", str(exc))


class AboutPage(BasePage):
    page_name = "About Developer"

    def __init__(self, parent, app):
        super().__init__(parent, app)

        wrapper = ttk.Frame(self, style="Card.TFrame", padding=28)
        wrapper.pack(fill="both", expand=True, padx=60, pady=50)

        ttk.Label(
            wrapper, text=APP_NAME,
            style="CardHead.TLabel",
            font=(FONT, 20, "bold")
        ).pack(pady=(20, 4))

        ttk.Label(
            wrapper, text="Version " + APP_VERSION,
            style="CardMuted.TLabel"
        ).pack()

        ttk.Separator(wrapper).pack(fill="x", pady=20)

        ttk.Label(
            wrapper, text="DEVELOPED BY",
            style="CardMuted.TLabel",
            font=(FONT, 11, "bold")
        ).pack()
        ttk.Label(
            wrapper, text="CHOWDHURY-VAI",
            style="Card.TLabel",
            font=(FONT, 21, "bold")
        ).pack(pady=(4, 20))

        self.add_link(wrapper, "GitHub:", GITHUB_URL, GITHUB_URL)

        ttk.Label(
            wrapper, text="Websites:",
            style="CardMuted.TLabel"
        ).pack(pady=(16, 4))

        for label, url in SITE_LINKS:
            self.add_link(wrapper, "", label, url)

        ttk.Separator(wrapper).pack(fill="x", pady=20)

        ttk.Label(
            wrapper,
            text="Built for authorised website administrators on Windows 10/11.\n"
                 "Only connect to hosting accounts that you are permitted to manage.",
            style="Card.TLabel", justify="center"
        ).pack()

    def add_link(self, parent, prefix, label, url):
        row = ttk.Frame(parent, style="Card.TFrame")
        row.pack()

        if prefix:
            ttk.Label(
                row, text=prefix, style="CardMuted.TLabel"
            ).pack(side="left", padx=(0, 5))

        link = tk.Label(
            row, text=label, cursor="hand2",
            fg=self.app.theme.c["blue"],
            bg=self.app.theme.c["card"],
            font=(FONT, 10, "underline")
        )
        link.pack(side="left", pady=2)
        link.bind("<Button-1>", lambda _event, u=url: webbrowser.open(u))


# =========================================================================== #
# 17. MAIN APPLICATION
# =========================================================================== #

class SCITBossFTPApp(tk.Tk):
    def __init__(self):
        super().__init__()

        self.title("%s v%s" % (APP_NAME, APP_VERSION))
        self.geometry("1240x760")
        self.minsize(1020, 650)

        try:
            self.state("zoomed")
        except Exception:
            pass

        self.vault = CredentialVault()
        self.settings = SettingsStore()
        self.profile_store = ProfileStore(self.vault)
        self.history = HistoryStore()
        self.theme = ThemeManager(
            self, self.settings.get("theme", "dark")
        )

        self.pages = {}
        self.nav_buttons = {}

        self.protocol("WM_DELETE_WINDOW", self.close_application)
        self.build_layout()
        self.show_page("Dashboard")

    def build_layout(self):
        self.main = ttk.Frame(self)
        self.main.pack(fill="both", expand=True)

        self.sidebar = ttk.Frame(
            self.main, style="Panel.TFrame", width=225
        )
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = ttk.Frame(self.sidebar, style="Panel.TFrame")
        brand.pack(fill="x", padx=14, pady=(20, 18))

        ttk.Label(
            brand, text="SC-IT BOSS",
            style="Brand.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            brand, text="FTP TRANSFER MASTER",
            style="BrandSub.TLabel"
        ).pack(anchor="w")

        ttk.Separator(self.sidebar).pack(fill="x", padx=12, pady=(0, 10))

        navigation = [
            ("Dashboard", "⌂  Dashboard"),
            ("New Connection", "+  New Connection"),
            ("Website Manager", "●  Website Manager"),
            ("File Manager", "▣  File Manager"),
            ("Website Transfer", "⇄  Website Transfer"),
            ("WordPress Migration", "W  WordPress Migration"),
            ("Transfer History", "◷  Transfer History"),
            ("Settings", "⚙  Settings"),
            ("About Developer", "ⓘ  About Developer"),
        ]

        for page_name, button_text in navigation:
            button = ttk.Button(
                self.sidebar,
                text=button_text,
                style="Nav.TButton",
                command=lambda name=page_name: self.show_page(name)
            )
            button.pack(fill="x", padx=8, pady=2)
            self.nav_buttons[page_name] = button

        ttk.Frame(
            self.sidebar, style="Panel.TFrame"
        ).pack(fill="both", expand=True)

        ttk.Label(
            self.sidebar,
            text="v%s\n%s" % (APP_VERSION, DEVELOPER),
            style="BrandSub.TLabel",
            justify="center"
        ).pack(pady=14)

        right = ttk.Frame(self.main)
        right.pack(side="left", fill="both", expand=True)

        self.page_container = ttk.Frame(right)
        self.page_container.pack(fill="both", expand=True)

        self.status_bar = StatusBar(right, style="Panel.TFrame")
        self.status_bar.pack(fill="x", side="bottom")

        page_classes = [
            DashboardPage,
            NewConnectionPage,
            WebsiteManagerPage,
            FileManagerPage,
            WebsiteTransferPage,
            WordPressPage,
            TransferHistoryPage,
            SettingsPage,
            AboutPage,
        ]

        for page_class in page_classes:
            page = page_class(self.page_container, self)
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
            self.pages[page.page_name] = page

    def show_page(self, name):
        page = self.pages.get(name)
        if not page:
            return

        for page_name, button in self.nav_buttons.items():
            button.configure(
                style="NavActive.TButton"
                if page_name == name else "Nav.TButton"
            )

        page.lift()
        try:
            page.on_show()
        except Exception as exc:
            LOG.error(
                "Page refresh failed for %s: %s\n%s",
                name, exc, traceback.format_exc()
            )
            messagebox.showerror(
                "Page Error",
                "Could not refresh %s:\n%s" % (name, exc)
            )

        self.status_bar.set(name)

    def refresh_profile_choices(self):
        for name in (
            "Website Manager",
            "File Manager",
            "Website Transfer",
            "WordPress Migration",
            "Dashboard",
        ):
            page = self.pages.get(name)
            if page:
                try:
                    page.on_show()
                except Exception:
                    pass

    def apply_theme(self, name):
        self.theme.apply(name)
        self.settings.set("theme", name)

        try:
            self.settings.save()
        except Exception:
            pass

        for page in self.pages.values():
            self.recolor_plain_widgets(page)

        self.status_bar.set(
            "Theme changed to %s." % name
        )

    def recolor_plain_widgets(self, root_widget):
        c = self.theme.c

        def walk(widget):
            for child in widget.winfo_children():
                try:
                    if isinstance(child, tk.Listbox):
                        child.configure(
                            bg=c["card2"],
                            fg=c["text"],
                            selectbackground=c["sel"],
                            selectforeground="#ffffff",
                            highlightthickness=0
                        )
                    elif isinstance(child, tk.Text):
                        child.configure(
                            bg=c["card"],
                            fg=c["text"],
                            insertbackground=c["text"],
                            selectbackground=c["sel"]
                        )
                    elif isinstance(child, tk.Canvas):
                        child.configure(
                            bg=c["bg"],
                            highlightthickness=0
                        )
                    elif isinstance(child, tk.Label):
                        if child.cget("cursor") == "hand2":
                            child.configure(
                                bg=c["card"],
                                fg=c["blue"]
                            )
                except Exception:
                    pass
                walk(child)

        walk(root_widget)

    def close_application(self):
        running = []

        transfer_page = self.pages.get("Website Transfer")
        if transfer_page:
            for child in self.winfo_children():
                _ = child

        file_manager = self.pages.get("File Manager")
        if file_manager:
            for backend in (
                file_manager.left_backend,
                file_manager.right_backend,
            ):
                if backend:
                    try:
                        backend.close()
                    except Exception:
                        pass

        for window in self.winfo_children():
            if isinstance(window, TransferDialog):
                if window.engine and window.engine.is_alive():
                    running.append(window)

        if running:
            if not messagebox.askyesno(
                "Transfers Running",
                "One or more transfers are still running.\n"
                "Cancel them and close the application?"
            ):
                return

            for dialog in running:
                try:
                    dialog.engine.cancel()
                except Exception:
                    pass

        self.destroy()


# =========================================================================== #
# 18. STARTUP
# =========================================================================== #

def show_startup_error(exc):
    try:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            "SC-IT BOSS FTP TRANSFER MASTER",
            "The application could not start:\n\n%s\n\n"
            "See the log file for details:\n%s"
            % (friendly_error(exc), LOG_FILE)
        )
        root.destroy()
    except Exception:
        print("Application startup failed:", exc, file=sys.stderr)
        print("Log file:", LOG_FILE, file=sys.stderr)


def main():
    try:
        app = SCITBossFTPApp()
        app.mainloop()
    except Exception as exc:
        LOG.error(
            "Fatal application error: %s\n%s",
            exc, traceback.format_exc()
        )
        show_startup_error(exc)


if __name__ == "__main__":
    main()
