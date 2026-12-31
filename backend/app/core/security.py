import base64
import hashlib
import ipaddress
import logging
import socket
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

import jwt
from cryptography.fernet import Fernet, InvalidToken
from passlib.context import CryptContext

from app.core.config import get_settings

logger = logging.getLogger(__name__)
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
ALGORITHM = "HS256"

ALLOWED_LLM_HOSTS = {
    "api.openai.com",
    "generativelanguage.googleapis.com",
    "api.groq.com",
    "openrouter.ai",
    "api.together.xyz",
    "api.mistral.ai",
    "api.deepseek.com",
}


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    return pwd_context.verify(password, hashed)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_access_token(subject: str, extra: dict[str, Any] | None = None) -> str:
    settings = get_settings()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, Any] = {
        "sub": subject,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "jti": uuid.uuid4().hex,
        "typ": "access",
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def create_refresh_token(subject: str) -> tuple[str, str, datetime]:
    """Return (encoded_jwt, jti, expires_at_utc)."""
    settings = get_settings()
    jti = uuid.uuid4().hex
    expire = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)
    payload: dict[str, Any] = {
        "sub": subject,
        "exp": expire,
        "iat": datetime.now(timezone.utc),
        "jti": jti,
        "typ": "refresh",
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM), jti, expire


def decode_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    return jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])


def _get_fernet() -> Fernet:
    settings = get_settings()
    if settings.encryption_key.strip():
        raw = settings.encryption_key.strip().encode("utf-8")
    else:
        if settings.is_production:
            raise RuntimeError("ENCRYPTION_KEY is required in production.")
        raw = (settings.secret_key or "dev-only-change-me").encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(plaintext: str | None) -> str | None:
    if not plaintext:
        return None
    clean = plaintext.strip()
    if not clean:
        return None
    if clean.startswith("enc::"):
        return clean
    token = _get_fernet().encrypt(clean.encode("utf-8")).decode("utf-8")
    return f"enc::{token}"


def decrypt_secret(stored: str | None) -> str:
    if not stored:
        return ""
    if not stored.startswith("enc::"):
        logger.warning("Encountered unencrypted legacy secret in database; re-saving will encrypt it.")
        return stored
    try:
        raw = stored[len("enc::") :].encode("utf-8")
        return _get_fernet().decrypt(raw).decode("utf-8")
    except (InvalidToken, ValueError):
        logger.error("Failed to decrypt stored secret (check ENCRYPTION_KEY stability).")
        return ""


def validate_llm_base_url(base_url: str) -> tuple[bool, str]:
    """Prevent SSRF by restricting LLM endpoints to allowlisted HTTPS hosts (or local dev Ollama)."""
    settings = get_settings()
    clean = (base_url or "").strip()
    if not clean:
        return True, ""

    parsed = urlparse(clean)
    if parsed.scheme not in {"https", "http"} or not parsed.hostname:
        return False, "Invalid URL format."

    host = parsed.hostname.lower()
    is_local = host in {"localhost", "127.0.0.1"}

    if is_local:
        if settings.is_production or not settings.allow_local_llm_urls:
            return False, "Localhost LLM endpoints are disabled in production."
        return True, ""

    if parsed.scheme != "https":
        return False, "External LLM endpoints must use HTTPS."

    if host in ALLOWED_LLM_HOSTS:
        return True, ""

    # Block private, loopback, link-local, or cloud metadata IPs for any custom external host
    try:
        addr_info = socket.getaddrinfo(host, parsed.port or 443)
        for _, _, _, _, sockaddr in addr_info:
            ip = ipaddress.ip_address(sockaddr[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
                return False, "Target host resolves to a restricted network address."
    except socket.gaierror:
        return False, f"Unsupported or unresolvable LLM host '{host}'."

    return False, (
        f"Host '{host}' is not on the approved LLM provider list. "
        f"Supported: {', '.join(sorted(ALLOWED_LLM_HOSTS))} or local Ollama in development."
    )
