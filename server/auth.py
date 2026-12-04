import base64
import hashlib
import hmac
import os
import secrets
import time

from fastapi import HTTPException, Request

COOKIE_NAME = "apostolicsync_admin_session"
SESSION_DURATION = 12 * 60 * 60
PBKDF2_ITERATIONS = 600_000


def _settings():
    username = os.getenv("APOSTOLICSYNC_ADMIN_USERNAME")
    password_hash = os.getenv("APOSTOLICSYNC_ADMIN_PASSWORD_HASH")
    secret = os.getenv("APOSTOLICSYNC_SESSION_SECRET")

    if not username or not password_hash or not secret:
        raise HTTPException(
            status_code=503,
            detail="Credenciais administrativas não configuradas.",
        )

    return username, password_hash, secret.encode("utf-8")


def verify_password(password, stored_hash):
    try:
        algorithm, iterations, salt_hex, digest_hex = stored_hash.split("$")

        if algorithm != "pbkdf2_sha256":
            return False

        iterations = int(iterations)
        if iterations < 100_000 or iterations > 2_000_000:
            return False

        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)

        actual = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt,
            iterations,
        )

        return hmac.compare_digest(actual, expected)

    except (ValueError, TypeError):
        return False


def create_session(username):
    configured_user, _, secret = _settings()

    if not hmac.compare_digest(username, configured_user):
        raise HTTPException(401, "Credenciais inválidas.")

    payload = f"{username}|{int(time.time())}|{secrets.token_hex(16)}"
    encoded = base64.urlsafe_b64encode(
        payload.encode("utf-8")
    ).decode("ascii").rstrip("=")

    signature = hmac.new(
        secret,
        encoded.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()

    return f"{encoded}.{signature}"


def verify_session(token):
    if not token:
        return False

    try:
        username, _, secret = _settings()
        encoded, supplied_signature = token.rsplit(".", 1)

        expected_signature = hmac.new(
            secret,
            encoded.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()

        if not hmac.compare_digest(
            supplied_signature,
            expected_signature,
        ):
            return False

        padded = encoded + "=" * (-len(encoded) % 4)
        payload = base64.urlsafe_b64decode(padded).decode("utf-8")

        session_user, issued_at, nonce = payload.split("|")
        issued_at = int(issued_at)
        now = int(time.time())

        if not nonce or session_user != username:
            return False

        if issued_at > now or now - issued_at > SESSION_DURATION:
            return False

        return True

    except Exception:
        return False


def require_admin(request: Request):
    token = request.cookies.get(COOKIE_NAME)

    if not verify_session(token):
        raise HTTPException(
            status_code=401,
            detail="Sessão administrativa inválida ou expirada.",
        )

    return True


def cookie_secure():
    return os.getenv(
        "APOSTOLICSYNC_COOKIE_SECURE",
        "true",
    ).lower() in ("1", "true", "yes")


def session_cookie_options():
    return {
        "key": COOKIE_NAME,
        "httponly": True,
        "secure": cookie_secure(),
        "samesite": "strict",
        "max_age": SESSION_DURATION,
        "path": "/",
    }
