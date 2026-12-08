# -*- coding: utf-8 -*-
"""安全基础：密码哈希、JWT、API Key 加密。

刻意只用标准库 + cryptography(Fernet)：
- 密码：PBKDF2-HMAC-SHA256，600k 次迭代，每用户独立盐。
  不引入 bcrypt，避免 Windows 绿色运行时缺少编译轮子的风险。
- JWT：HS256，标准库 hmac + base64 实现，无需 python-jose。
- API Key：Fernet 对称加密，密钥存 data/.fernet.key（600 权限，
  首次启动自动生成）；数据库里只存密文。
"""
import base64
import hashlib
import hmac as hmac_mod
import json
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet

from app.config import settings

# ---------------------------------------------------------------- 密码
_PBKDF2_ITERATIONS = 600_000


def hash_password(password: str) -> str:
    """返回 'pbkdf2_sha256$<iterations>$<salt_b64>$<hash_b64>'。"""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return (
        f"pbkdf2_sha256${_PBKDF2_ITERATIONS}"
        f"${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    )


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iters, salt_b64, hash_b64 = stored.split("$")
        salt = base64.b64decode(salt_b64)
        expect = base64.b64decode(hash_b64)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters))
        return hmac_mod.compare_digest(dk, expect)
    except Exception:
        return False


# ---------------------------------------------------------------- JWT
def _jwt_secret() -> bytes:
    import os

    env_secret = os.environ.get("JWT_SECRET", "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    f = settings.jwt_secret_file
    if f.exists():
        raw = f.read_bytes().strip()
        try:
            # 新格式：hex 文本
            return bytes.fromhex(raw.decode())
        except Exception:
            # 兼容旧格式：原始随机字节（注意：不要 strip 原始字节，
            # 否则以空白字节结尾的密钥会被截短，导致签发与验签用不同密钥）
            return f.read_bytes()
    secret = secrets.token_bytes(32)
    f.write_bytes(secret.hex().encode())
    try:
        os.chmod(f, 0o600)
    except Exception:
        pass
    return secret


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def create_token(user_id: int, username: str, role: str, expires_s: int = 12 * 3600) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(
        json.dumps(
            {"sub": user_id, "username": username, "role": role, "exp": int(time.time()) + expires_s},
            separators=(",", ":"),
        ).encode()
    )
    sig = hmac_mod.new(_jwt_secret(), f"{header}.{payload}".encode(), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url(sig)}"


def decode_token(token: str) -> dict | None:
    try:
        header_b64, payload_b64, sig_b64 = token.split(".")
        expect = hmac_mod.new(
            _jwt_secret(), f"{header_b64}.{payload_b64}".encode(), hashlib.sha256
        ).digest()
        if not hmac_mod.compare_digest(_b64url(expect), sig_b64):
            return None
        payload = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


# ---------------------------------------------------------------- API Key 加密
def _fernet() -> Fernet:
    f = settings.fernet_key_file
    if f.exists():
        key = f.read_bytes().strip()
    else:
        key = Fernet.generate_key()
        f.write_bytes(key)
        try:
            import os

            os.chmod(f, 0o600)
        except Exception:
            pass
    return Fernet(key)


def encrypt_secret(plain: str) -> str:
    return _fernet().encrypt(plain.encode("utf-8")).decode()


def decrypt_secret(cipher: str) -> str:
    return _fernet().decrypt(cipher.encode("utf-8")).decode()


def mask_secret(plain: str) -> str:
    """掩码显示：前 4 位 + **** + 后 4 位；太短则全掩码。"""
    if not plain:
        return ""
    if len(plain) <= 8:
        return "********"
    return f"{plain[:4]}****{plain[-4:]}"


def mask_stored(cipher: str) -> str:
    try:
        return mask_secret(decrypt_secret(cipher))
    except Exception:
        return "********（无法解密）"
