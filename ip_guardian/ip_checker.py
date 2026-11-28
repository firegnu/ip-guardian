"""External IP checking with multi-source fallback."""

import logging
import re
import subprocess
import threading
import time
from urllib.parse import urlparse

from ip_guardian.config import resolve_ip_sources

log = logging.getLogger(__name__)

IPV4_RE = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}")


def system_proxy():
    """Return the system HTTP proxy URL, or None.

    curl only honours *_proxy environment variables, not the macOS network
    settings, so a proxy-only setup (no TUN) would make every source fail.
    """
    try:
        result = subprocess.run(
            ["scutil", "--proxy"], capture_output=True, text=True, timeout=5
        )
    except Exception:
        return None
    values = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            values[key.strip()] = value.strip()
    for enable, host, port in (
        ("HTTPSEnable", "HTTPSProxy", "HTTPSPort"),
        ("HTTPEnable", "HTTPProxy", "HTTPPort"),
    ):
        if values.get(enable) == "1" and values.get(host) and values.get(port):
            return f"http://{values[host]}:{values[port]}"
    return None


class IPChecker:
    """Checks and caches the external IP address."""

    def __init__(
        self,
        allowed_ips,
        interval=30,
        ip_sources=None,
        source_timeout=6,
        fetch_attempts=2,
        failure_threshold=3,
    ):
        self.allowed_ips = allowed_ips
        self.interval = interval
        self.ip_sources = resolve_ip_sources(ip_sources)
        self.source_timeout = source_timeout
        self.fetch_attempts = fetch_attempts
        self.failure_threshold = failure_threshold
        self.current_ip = None
        self.current_source = None
        self.last_check = 0
        self.consecutive_failures = 0
        self.status = "unknown"  # "allowed", "blocked", "error"
        self.proxy = None
        self._lock = threading.Lock()
        self._checking = threading.Lock()
        self._callbacks = []

    def fetch_ip(self):
        """Fetch external IP from configured sources with fallback."""
        self.proxy = system_proxy()
        for attempt in range(1, self.fetch_attempts + 1):
            ip, source = self._fetch_once()
            if ip:
                return ip, source
            log.debug("fetch attempt %d/%d failed", attempt, self.fetch_attempts)
        return None, None

    def _fetch_once(self):
        """Query all sources in parallel and take the first valid answer."""
        results = {}

        def fetch(source):
            results[source] = self._fetch_from_source(source)

        threads = [
            threading.Thread(target=fetch, args=(source,), daemon=True)
            for source in self.ip_sources
        ]
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + self.source_timeout + 1
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        for source in self.ip_sources:
            if results.get(source):
                return results[source], self._source_label(source)
        return None, None

    def _fetch_from_source(self, source):
        """Fetch and parse an IP from a single source."""
        label = self._source_label(source)
        cmd = [
            "curl",
            "-fsS",
            "--connect-timeout",
            "3",
            "--max-time",
            str(self.source_timeout),
        ]
        if self.proxy:
            cmd += ["--proxy", self.proxy]
        cmd.append(source)
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=self.source_timeout + 2,
            )
        except Exception as exc:
            log.warning("source %s failed: %s", label, exc)
            return None
        if result.returncode != 0:
            reason = result.stderr.decode("utf-8", "replace").strip()
            log.warning(
                "source %s failed: %s", label, reason or f"exit {result.returncode}"
            )
            return None
        ip = self._extract_ip(result.stdout.decode("utf-8", "replace"))
        if not ip:
            body = result.stdout.decode("utf-8", "replace").strip()
            log.warning("source %s returned no IP: %r", label, body[:60])
        return ip

    def check(self):
        """Check IP and update status. Returns (ip, status)."""
        if not self._checking.acquire(blocking=False):
            log.debug("check already running, skipping")
            return self.current_ip, self.status
        try:
            started = time.monotonic()
            ip, source = self.fetch_ip()
            elapsed = time.monotonic() - started
            previous_ip, previous_status = self.current_ip, self.status
            with self._lock:
                if ip is None:
                    self.consecutive_failures += 1
                    if previous_ip and self.consecutive_failures < self.failure_threshold:
                        log.warning(
                            "check failed (%d/%d) after %.1fs, keeping ip=%s status=%s",
                            self.consecutive_failures,
                            self.failure_threshold,
                            elapsed,
                            previous_ip,
                            previous_status,
                        )
                    else:
                        self.status = "error"
                        self.current_ip = None
                        self.current_source = None
                        log.error(
                            "check failed (%d/%d) after %.1fs, status=error",
                            self.consecutive_failures,
                            self.failure_threshold,
                            elapsed,
                        )
                else:
                    self.consecutive_failures = 0
                    self.current_ip = ip
                    self.current_source = source
                    self.status = "allowed" if ip in self.allowed_ips else "blocked"
                    log.info(
                        "ip=%s source=%s status=%s (%.1fs)",
                        ip,
                        source,
                        self.status,
                        elapsed,
                    )
                self.last_check = time.time()
            self._notify()
            return self.current_ip, self.status
        finally:
            self._checking.release()

    def is_allowed(self):
        """Return True if current IP is in allowed list."""
        with self._lock:
            return self.status == "allowed"

    def on_change(self, callback):
        """Register a callback for status changes."""
        self._callbacks.append(callback)

    def _notify(self):
        for cb in self._callbacks:
            try:
                cb(self.current_ip, self.status)
            except Exception:
                pass

    @staticmethod
    def _is_valid_ip(ip):
        parts = ip.split(".")
        if len(parts) != 4:
            return False
        return all(p.isdigit() and 0 <= int(p) <= 255 for p in parts)

    @classmethod
    def _extract_ip(cls, text):
        """Return the first valid IPv4 in text (some sources wrap it)."""
        text = text.strip()
        if cls._is_valid_ip(text):
            return text
        for match in IPV4_RE.finditer(text):
            if cls._is_valid_ip(match.group(0)):
                return match.group(0)
        return None

    @staticmethod
    def _source_label(source):
        parsed = urlparse(source)
        return parsed.netloc or source
