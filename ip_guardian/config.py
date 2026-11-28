"""Configuration management for IP Guardian."""

import json
import logging
import logging.handlers
import os
import shutil
import sys

CONFIG_DIR = os.path.expanduser("~/.ip_guardian")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LOG_PATH = os.path.join(CONFIG_DIR, "ip_guardian.log")
DEFAULT_IP_SOURCES = (
    "https://ifconfig.me/ip",
    "https://api.ipify.org",
    "https://myip.ipip.net",
    "https://ipv4.icanhazip.com",
    "https://checkip.amazonaws.com",
)


def _get_bundled_config():
    """Get path to bundled default config (for first-run copy)."""
    if getattr(sys, "frozen", False):
        # Running as py2app bundle
        return os.path.join(os.path.dirname(sys.executable), "..", "Resources", "config.json")
    # Running as script
    return os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "config.json",
    )


def _ensure_config():
    """Copy default config to ~/.ip_guardian/ if not exists."""
    if os.path.exists(CONFIG_PATH):
        return
    os.makedirs(CONFIG_DIR, exist_ok=True)
    bundled = _get_bundled_config()
    if os.path.exists(bundled):
        shutil.copy2(bundled, CONFIG_PATH)


def load_config(path=None):
    """Load configuration from JSON file."""
    _ensure_config()
    path = path or CONFIG_PATH
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(config, path=None):
    """Save configuration to JSON file."""
    path = path or CONFIG_PATH
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
        f.write("\n")


def get_config_path():
    """Return the config file path."""
    return CONFIG_PATH


def setup_logging(level=logging.INFO):
    """Log to ~/.ip_guardian/ip_guardian.log with rotation."""
    os.makedirs(CONFIG_DIR, exist_ok=True)
    root = logging.getLogger()
    if any(getattr(handler, "_ip_guardian", False) for handler in root.handlers):
        return LOG_PATH
    handler = logging.handlers.RotatingFileHandler(
        LOG_PATH, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    handler._ip_guardian = True
    root.setLevel(level)
    root.addHandler(handler)
    return LOG_PATH


def resolve_ip_sources(ip_sources):
    """Return cleaned sources from config, or fallback defaults."""
    if not ip_sources:
        return list(DEFAULT_IP_SOURCES)
    cleaned = [
        source.strip()
        for source in ip_sources
        if isinstance(source, str) and source.strip()
    ]
    return cleaned or list(DEFAULT_IP_SOURCES)
