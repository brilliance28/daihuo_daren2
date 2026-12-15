# -*- coding: utf-8 -*-
"""蝉选 MCP 客户端：标准 OAuth 2.1（动态注册 + PKCE + Refresh Token 自动续期）与货盘自动补价/双佣金。

设计目标（「达人零麻烦」）：
1. 管理员在后台 `/admin` 点一次「一键授权连接蝉选」，完成蝉选 OAuth 登录授权；
2. 服务端使用 Fernet 加密保存 access_token / refresh_token，到期自动静默续期；
3. 任意达人发起选品时，蝉妈妈初筛出 Top 候选品后，后端自动调用蝉选 `cx_search_products`
   （0 蝉妈妈积分）补齐：
   - `actual_price`（蝉选实际售价 `price_yuan`）
   - `public_commission_rate`（常规公开佣金率 `cos_ratio`）
   - `activity_commission_rate` / `chanxuan_commission_rate`（蝉选高佣率 `activity_cos_ratio`）
   - `commission_gap_*`（高佣失效落差风险自动计算）
   - `detail_url` / `total_stock` / `high_commission_expiry`（若有返回）
4. 未授权或网络波动时静默跳过，绝不阻断蝉妈妈主流程。
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import secrets
import sqlite3
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from app.security import decrypt_secret, encrypt_secret

CX_ISSUER = "https://cx-selection-mcp.chanxuan.com"
CX_MCP_URL = f"{CX_ISSUER}/mcp"
CX_REGISTER_URL = f"{CX_ISSUER}/oauth/register"
CX_AUTHORIZE_URL = f"{CX_ISSUER}/oauth/authorize"
CX_TOKEN_URL = f"{CX_ISSUER}/oauth/token"
CX_DEFAULT_SCOPES = "account.read products_orders.read selection.write"

SETTING_CLIENT_ENC = "chanxuan_oauth_client_enc"
SETTING_PENDING_ENC = "chanxuan_oauth_pending_enc"
SETTING_TOKEN_ENC = "chanxuan_oauth_token_enc"
SETTING_ENABLED = "chanxuan_auto_enrich"

DEFAULT_TIMEOUT_S = 12.0
CACHE_TTL_SEC = 3600


class ChanxuanError(RuntimeError):
    """蝉选 OAuth 或 MCP 调用异常。"""


def _get_setting(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row and row["value"] is not None else default
    except Exception:
        return default


def _set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?)"
        " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def _del_setting(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    conn.commit()


def _load_encrypted_json(conn: sqlite3.Connection, key: str) -> dict[str, Any]:
    raw_enc = _get_setting(conn, key, "")
    if not raw_enc:
        return {}
    try:
        plain = decrypt_secret(raw_enc)
        data = json.loads(plain)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_encrypted_json(conn: sqlite3.Connection, key: str, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, ensure_ascii=False)
    _set_setting(conn, key, encrypt_secret(raw))


def _mask_token(tok: str) -> str:
    s = (tok or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "****"
    return f"{s[:4]}****{s[-4:]}"


def is_auto_enrich_enabled(conn: sqlite3.Connection) -> bool:
    return (_get_setting(conn, SETTING_ENABLED, "on") or "on").lower() != "off"


def is_connected(conn: sqlite3.Connection) -> bool:
    tok = _load_encrypted_json(conn, SETTING_TOKEN_ENC)
    return bool(tok.get("access_token") or tok.get("refresh_token"))


def get_status(conn: sqlite3.Connection) -> dict[str, Any]:
    tok = _load_encrypted_json(conn, SETTING_TOKEN_ENC)
    access = str(tok.get("access_token") or "")
    refresh = str(tok.get("refresh_token") or "")
    expires_at = float(tok.get("expires_at") or 0.0)
    now = time.time()
    connected = bool(access or refresh)
    expired = bool(expires_at and expires_at < now and not refresh)
    return {
        "connected": connected and not expired,
        "has_refresh_token": bool(refresh),
        "token_masked": _mask_token(access),
        "auto_enrich": is_auto_enrich_enabled(conn),
        "expires_in_min": (max(0, int((expires_at - now) // 60)) if expires_at > 0 else None),
        "connected_at": tok.get("connected_at") or "",
        "scope": tok.get("scope") or CX_DEFAULT_SCOPES,
        "mcp_url": CX_MCP_URL,
        "note": (
            "已授权连接蝉选货盘（自动补齐候选品实际售价与公开/高佣双佣金，0 蝉妈妈积分）"
            if (connected and not expired)
            else "未连接蝉选（管理员在后台一键扫码授权后，达人定品时免手动查价）"
        ),
    }


# ---------------------------------------------------------------- OAuth 2.1 + PKCE

def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _ensure_oauth_client(
    conn: sqlite3.Connection,
    redirect_uri: str,
    *,
    http_post=None,
) -> dict[str, Any]:
    saved = _load_encrypted_json(conn, SETTING_CLIENT_ENC)
    if saved.get("client_id") and saved.get("redirect_uri") == redirect_uri:
        return saved
    post = http_post or httpx.post
    resp = post(
        CX_REGISTER_URL,
        json={
            "client_name": "Zhixuan Beauty Workbench",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=DEFAULT_TIMEOUT_S,
        trust_env=False,
    )
    if resp.status_code >= 400:
        raise ChanxuanError(f"蝉选 OAuth 动态客户端注册失败：HTTP {resp.status_code}")
    data = resp.json()
    client_id = str(data.get("client_id") or "").strip()
    if not client_id:
        raise ChanxuanError("蝉选 OAuth 注册未返回 client_id")
    client_info = {
        "client_id": client_id,
        "client_secret": str(data.get("client_secret") or ""),
        "redirect_uri": redirect_uri,
        "registered_at": int(time.time()),
    }
    _save_encrypted_json(conn, SETTING_CLIENT_ENC, client_info)
    return client_info


def start_oauth(
    conn: sqlite3.Connection,
    redirect_uri: str,
    *,
    http_post=None,
) -> dict[str, str]:
    """发起标准 MCP OAuth 2.1 PKCE 授权，返回浏览器跳转的 authorize_url。"""
    client_info = _ensure_oauth_client(conn, redirect_uri, http_post=http_post)
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)
    _save_encrypted_json(conn, SETTING_PENDING_ENC, {
        "state": state,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "client_id": client_info["client_id"],
        "client_secret": client_info.get("client_secret", ""),
        "created_at": time.time(),
    })
    params = {
        "response_type": "code",
        "client_id": client_info["client_id"],
        "redirect_uri": redirect_uri,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
        "scope": CX_DEFAULT_SCOPES,
    }
    return {
        "authorize_url": f"{CX_AUTHORIZE_URL}?{urlencode(params)}",
        "state": state,
        "redirect_uri": redirect_uri,
    }


def complete_oauth_callback(
    conn: sqlite3.Connection,
    code: str,
    state: str,
    *,
    http_post=None,
) -> dict[str, Any]:
    """校验单次 state 并用授权码换取 access_token + refresh_token。"""
    pending = _load_encrypted_json(conn, SETTING_PENDING_ENC)
    _del_setting(conn, SETTING_PENDING_ENC)
    if not pending or not state or pending.get("state") != state:
        raise ChanxuanError("蝉选 OAuth 回调 state 校验失败或已过期，请重新从后台发起授权")
    if time.time() - float(pending.get("created_at") or 0) > 900:
        raise ChanxuanError("蝉选 OAuth 授权超时（超过 15 分钟），请重新点击连接")

    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": pending["redirect_uri"],
        "client_id": pending["client_id"],
        "code_verifier": pending["code_verifier"],
    }
    if pending.get("client_secret"):
        form["client_secret"] = pending["client_secret"]

    post = http_post or httpx.post
    resp = post(
        CX_TOKEN_URL,
        data=form,
        headers={"Accept": "application/json"},
        timeout=DEFAULT_TIMEOUT_S,
        trust_env=False,
    )
    if resp.status_code >= 400:
        raise ChanxuanError(f"蝉选 Token 换取失败：HTTP {resp.status_code}")
    body = resp.json()
    access_token = str(body.get("access_token") or "").strip()
    if not access_token:
        raise ChanxuanError("蝉选授权响应缺少 access_token")
    expires_in = int(body.get("expires_in") or 7200)
    token_doc = {
        "access_token": access_token,
        "refresh_token": str(body.get("refresh_token") or ""),
        "expires_at": time.time() + max(60, expires_in),
        "scope": str(body.get("scope") or CX_DEFAULT_SCOPES),
        "client_id": pending["client_id"],
        "client_secret": pending.get("client_secret", ""),
        "connected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_encrypted_json(conn, SETTING_TOKEN_ENC, token_doc)
    return get_status(conn)


def save_manual_token(
    conn: sqlite3.Connection,
    access_token: str,
    refresh_token: str = "",
    expires_in: int = 86400,
) -> dict[str, Any]:
    clean = re.sub(r"^Bearer\s+", "", (access_token or "").strip(), flags=re.I).strip()
    if not clean:
        raise ChanxuanError("access_token 不能为空")
    existing = _load_encrypted_json(conn, SETTING_TOKEN_ENC)
    token_doc = {
        "access_token": clean,
        "refresh_token": (refresh_token or existing.get("refresh_token") or "").strip(),
        "expires_at": time.time() + max(300, int(expires_in or 86400)),
        "scope": existing.get("scope") or CX_DEFAULT_SCOPES,
        "client_id": existing.get("client_id") or "",
        "client_secret": existing.get("client_secret") or "",
        "connected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    _save_encrypted_json(conn, SETTING_TOKEN_ENC, token_doc)
    return get_status(conn)


def clear_auth(conn: sqlite3.Connection) -> None:
    _del_setting(conn, SETTING_TOKEN_ENC)
    _del_setting(conn, SETTING_PENDING_ENC)


def get_valid_access_token(
    conn: sqlite3.Connection,
    *,
    force_refresh: bool = False,
    http_post=None,
) -> str:
    """读取有效 access_token；临近过期（120s 内）或 force_refresh 时自动用 refresh_token 续期。"""
    tok = _load_encrypted_json(conn, SETTING_TOKEN_ENC)
    if not tok:
        raise ChanxuanError("蝉选尚未连接授权")
    access = str(tok.get("access_token") or "").strip()
    refresh = str(tok.get("refresh_token") or "").strip()
    expires_at = float(tok.get("expires_at") or 0.0)
    need_refresh = force_refresh or not access or (expires_at > 0 and time.time() + 120 >= expires_at)
    if not need_refresh:
        return access
    if not refresh:
        if access and not force_refresh:
            return access
        raise ChanxuanError("蝉选授权已过期且无 refresh_token，请管理员重新扫码授权")

    client_id = str(tok.get("client_id") or _load_encrypted_json(conn, SETTING_CLIENT_ENC).get("client_id") or "")
    form: dict[str, str] = {"grant_type": "refresh_token", "refresh_token": refresh}
    if client_id:
        form["client_id"] = client_id
    if tok.get("client_secret"):
        form["client_secret"] = str(tok["client_secret"])

    post = http_post or httpx.post
    resp = post(
        CX_TOKEN_URL,
        data=form,
        headers={"Accept": "application/json"},
        timeout=DEFAULT_TIMEOUT_S,
        trust_env=False,
    )
    if resp.status_code >= 400:
        raise ChanxuanError(f"蝉选 Token 自动续期失败（HTTP {resp.status_code}），请重新连接")
    body = resp.json()
    new_access = str(body.get("access_token") or "").strip()
    if not new_access:
        raise ChanxuanError("蝉选续期响应未包含 access_token")
    tok["access_token"] = new_access
    if body.get("refresh_token"):
        tok["refresh_token"] = str(body["refresh_token"]).strip()
    tok["expires_at"] = time.time() + max(60, int(body.get("expires_in") or 7200))
    _save_encrypted_json(conn, SETTING_TOKEN_ENC, tok)
    return new_access


# ---------------------------------------------------------------- MCP Streamable-HTTP

def _parse_mcp_response(resp) -> dict[str, Any]:
    ctype = (resp.headers.get("content-type") or "").lower()
    text = resp.text or ""
    if "text/event-stream" in ctype or text.lstrip().startswith(("event:", "data:")):
        last_json: dict[str, Any] = {}
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("data:"):
                payload = s[5:].strip()
                if not payload:
                    continue
                try:
                    obj = json.loads(payload)
                    if isinstance(obj, dict):
                        last_json = obj
                except ValueError:
                    continue
        if last_json:
            return last_json
    try:
        obj = resp.json()
        return obj if isinstance(obj, dict) else {}
    except ValueError as exc:
        raise ChanxuanError(f"蝉选 MCP 返回非 JSON 报文（HTTP {resp.status_code}）") from exc


def _mcp_post(post_fn, token: str, payload: dict[str, Any], session_id: str = ""):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    return post_fn(
        CX_MCP_URL,
        json=payload,
        headers=headers,
        timeout=DEFAULT_TIMEOUT_S,
        trust_env=False,
    )


def call_mcp_tool(
    conn: sqlite3.Connection,
    tool_name: str,
    arguments: dict[str, Any],
    *,
    http_post=None,
) -> dict[str, Any]:
    """执行标准 MCP Streamable-HTTP 握手与 tools/call（遇 401 自动 refresh_token 重试 1 次）。"""
    post = http_post or httpx.post
    token = get_valid_access_token(conn, http_post=post)

    for attempt in range(2):
        init_resp = _mcp_post(post, token, {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "zhixuan-beauty-workbench", "version": "2.1.0"},
            },
        })
        if init_resp.status_code == 401 and attempt == 0:
            token = get_valid_access_token(conn, force_refresh=True, http_post=post)
            continue
        if init_resp.status_code >= 400:
            raise ChanxuanError(f"蝉选 MCP 初始化失败：HTTP {init_resp.status_code}")

        session_id = (
            init_resp.headers.get("mcp-session-id")
            or init_resp.headers.get("Mcp-Session-Id")
            or ""
        )
        try:
            _mcp_post(post, token, {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }, session_id=session_id)
        except Exception:
            pass

        call_resp = _mcp_post(post, token, {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        }, session_id=session_id)
        if call_resp.status_code == 401 and attempt == 0:
            token = get_valid_access_token(conn, force_refresh=True, http_post=post)
            continue
        if call_resp.status_code >= 400:
            raise ChanxuanError(f"蝉选 MCP 工具 {tool_name} 调用失败：HTTP {call_resp.status_code}")
        rpc = _parse_mcp_response(call_resp)
        if "error" in rpc and rpc["error"]:
            raise ChanxuanError(f"蝉选 MCP 错误：{rpc['error']}")
        res = rpc.get("result")
        return res if isinstance(res, dict) else {}
    raise ChanxuanError("蝉选 MCP 鉴权失败")


def test_connection(conn: sqlite3.Connection, *, http_post=None) -> dict[str, Any]:
    """测试蝉选 MCP 连通性与可用工具清单（0 蝉妈妈积分）。"""
    post = http_post or httpx.post
    token = get_valid_access_token(conn, http_post=post)
    init_resp = _mcp_post(post, token, {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "zhixuan-beauty-workbench", "version": "2.1.0"},
        },
    })
    if init_resp.status_code == 401:
        token = get_valid_access_token(conn, force_refresh=True, http_post=post)
        init_resp = _mcp_post(post, token, {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "zhixuan-beauty-workbench", "version": "2.1.0"},
            },
        })
    if init_resp.status_code >= 400:
        return {"ok": False, "error": f"HTTP {init_resp.status_code}"}
    session_id = init_resp.headers.get("mcp-session-id") or init_resp.headers.get("Mcp-Session-Id") or ""
    list_resp = _mcp_post(post, token, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, session_id=session_id)
    tools: list[str] = []
    if list_resp.status_code < 400:
        rpc = _parse_mcp_response(list_resp)
        raw_tools = (rpc.get("result") or {}).get("tools") or []
        tools = [str(t.get("name")) for t in raw_tools if isinstance(t, dict) and t.get("name")]
    return {
        "ok": True,
        "tools": tools,
        "tool_count": len(tools),
        "has_search": "cx_search_products" in tools if tools else True,
        "status": get_status(conn),
    }


# ---------------------------------------------------------------- 商品提取与候选自动补齐

def _extract_products_from_mcp_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    """兼容 structuredContent.products / JSON 文本块等返回结构。"""
    candidates: list[dict[str, Any]] = []
    sc = result.get("structuredContent")
    if isinstance(sc, dict):
        items = sc.get("products") or sc.get("list") or sc.get("items")
        if isinstance(items, list):
            candidates.extend(x for x in items if isinstance(x, dict))
    elif isinstance(sc, list):
        candidates.extend(x for x in sc if isinstance(x, dict))
    if candidates:
        return candidates

    for block in result.get("content") or []:
        if not isinstance(block, dict):
            continue
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        # 尝试直接 JSON 或 ```json 代码块
        json_blobs = [text]
        json_blobs.extend(m.group(1) for m in re.finditer(r"```(?:json)?\s*([\s\S]+?)```", text))
        for blob in json_blobs:
            try:
                parsed = json.loads(blob)
            except ValueError:
                continue
            if isinstance(parsed, list):
                candidates.extend(x for x in parsed if isinstance(x, dict))
            elif isinstance(parsed, dict):
                items = parsed.get("products") or parsed.get("list") or parsed.get("data")
                if isinstance(items, list):
                    candidates.extend(x for x in items if isinstance(x, dict))
                elif parsed.get("name") or parsed.get("title") or parsed.get("price_yuan") is not None:
                    candidates.append(parsed)
        if candidates:
            break
    return candidates


def _to_percent_str(val: Any) -> str:
    """把蝉选比例（0.45 或 45 或 '45%'）统一格式化为 '45%'；无效返回空串。"""
    if val is None or isinstance(val, bool):
        return ""
    s = str(val).strip().replace("％", "%")
    if not s or s in ("-", "--", "暂无"):
        return ""
    has_pct = "%" in s
    s = s.replace("%", "").strip()
    try:
        n = float(s)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(n) or n <= 0:
        return ""
    if not has_pct and 0 < n < 1:
        n = round(n * 100, 2)
    if 0 < n <= 100:
        return f"{n:g}%"
    return ""


def _to_price_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    s = str(val).strip().lstrip("¥￥").rstrip("元").strip()
    try:
        n = round(float(s), 2)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) and n > 0 else None


def _extract_id_tokens(*urls_or_ids: Any) -> set[str]:
    tokens: set[str] = set()
    for raw in urls_or_ids:
        s = str(raw or "").strip()
        if not s:
            continue
        if re.fullmatch(r"[A-Za-z0-9_-]{12,40}", s):
            tokens.add(s)
        try:
            q_id = parse_qs(urlparse(s).query).get("id", [""])[0]
            if q_id:
                tokens.add(q_id)
        except Exception:
            pass
        for m in re.findall(r"\b\d{15,22}\b", s):
            tokens.add(m)
    return tokens


def _clean_title_tokens(title: str) -> set[str]:
    s = re.sub(r"【[^】]*】|\[[^\]]*\]|[（(][^）)]*[）)]", " ", str(title or ""))
    s = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", "", s).lower()
    if len(s) < 4:
        return {s} if s else set()
    return {s[i:i + 2] for i in range(len(s) - 1)}


def _match_best_cx_item(product, cx_items: list[dict[str, Any]]) -> dict[str, Any] | None:
    """严格同款匹配：优先商品 ID/URL ID 精确命中；否则要求品牌不冲突且双字 Bigram 重合度 >= 0.55。"""
    if not cx_items:
        return None
    p_ids = _extract_id_tokens(
        getattr(product, "product_id", ""),
        getattr(product, "promotion_id", ""),
        getattr(product, "product_link", ""),
        getattr(product, "detail_url", ""),
    )
    p_title = str(getattr(product, "title", "") or getattr(product, "full_name", "") or "")
    p_brand = str(getattr(product, "brand", "") or "").strip().lower()
    p_grams = _clean_title_tokens(p_title)

    best: dict[str, Any] | None = None
    best_score = 0.0
    for item in cx_items:
        c_ids = _extract_id_tokens(
            item.get("product_id"),
            item.get("promotion_id"),
            item.get("selection_ref"),
            item.get("detail_url"),
            item.get("url"),
        )
        if p_ids and c_ids and (p_ids & c_ids):
            return item
        c_name = str(item.get("name") or item.get("title") or "").strip()
        if not c_name or not p_grams:
            continue
        if p_brand and len(p_brand) >= 2 and p_brand not in c_name.lower():
            # 品牌明确存在但候选标题完全不含该品牌时，降权防串品
            brand_penalty = 0.2
        else:
            brand_penalty = 0.0
        c_grams = _clean_title_tokens(c_name)
        if not c_grams:
            continue
        overlap = len(p_grams & c_grams) / max(1, min(len(p_grams), len(c_grams)))
        score = overlap - brand_penalty
        if score > best_score:
            best_score = score
            best = item
    return best if best_score >= 0.55 else None


def _search_keyword_for_product(product) -> str:
    title = str(getattr(product, "title", "") or getattr(product, "full_name", "") or "").strip()
    brand = str(getattr(product, "brand", "") or "").strip()
    cleaned = re.sub(r"^【[^】]{1,14}】\s*", "", title).strip()
    if brand and brand.lower() not in cleaned.lower():
        cleaned = f"{brand} {cleaned}"
    return cleaned[:42].strip()


def search_products(
    conn: sqlite3.Connection,
    keyword: str,
    *,
    high_only: bool = True,
    http_post=None,
) -> list[dict[str, Any]]:
    """带 60 分钟本地 SQLite 缓存的蝉选 `cx_search_products` 查询（0 蝉妈妈积分）。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    cache_key = "cx_search_" + hashlib.sha256(f"{kw}|{int(high_only)}".encode("utf-8")).hexdigest()[:24]
    now = time.time()
    try:
        row = conn.execute(
            "SELECT payload_json, expires_at FROM chanmama_cache WHERE cache_key = ?",
            (cache_key,),
        ).fetchone()
        if row and float(row["expires_at"]) > now:
            cached = json.loads(row["payload_json"])
            if isinstance(cached, list):
                return cached
    except Exception:
        pass

    res = call_mcp_tool(
        conn,
        "cx_search_products",
        {"keyword": kw, "high_only": high_only, "sort": "default"},
        http_post=http_post,
    )
    items = _extract_products_from_mcp_result(res)
    if not items and high_only:
        res_all = call_mcp_tool(
            conn,
            "cx_search_products",
            {"keyword": kw, "high_only": False, "sort": "default"},
            http_post=http_post,
        )
        items = _extract_products_from_mcp_result(res_all)
    try:
        conn.execute(
            "INSERT INTO chanmama_cache (cache_key, payload_json, fetched_at, expires_at)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT(cache_key) DO UPDATE SET payload_json=excluded.payload_json,"
            " fetched_at=excluded.fetched_at, expires_at=excluded.expires_at",
            (cache_key, json.dumps(items, ensure_ascii=False), now, now + CACHE_TTL_SEC),
        )
        conn.commit()
    except Exception:
        pass
    return items


def apply_chanxuan_item(product, item: dict[str, Any]) -> bool:
    """将匹配到的蝉选商品字段安全回填到 Product 对象（只补缺失真值，不覆盖人工实核值）。"""
    from app.workflow.products import public_dict

    changed = False
    meta = dict(getattr(product, "field_meta", None) or {})

    # 1. 实际售价 price_yuan -> actual_price
    price_val = _to_price_float(item.get("price_yuan") if item.get("price_yuan") is not None else item.get("price"))
    cur_price_status = (meta.get("actual_price") or {}).get("status")
    if price_val is not None and cur_price_status != "verified_external" and not getattr(product, "actual_price", None):
        product.actual_price = price_val
        meta["actual_price"] = {"value": price_val, "status": "returned", "source": "chanxuan_mcp:price_yuan"}
        if price_val == int(price_val):
            product.price = int(price_val)
            product.price_status = "蝉选货盘售价"
            meta["price"] = {"value": int(price_val), "status": "returned", "source": "chanxuan_mcp:price_yuan"}
        else:
            product.price = 0
            product.price_status = "精确价格见人工核对清单，不在口播报价"
        changed = True

    # 2. 常规公开佣金率 cos_ratio -> public_commission_rate
    pub_rate = _to_percent_str(item.get("cos_ratio") if item.get("cos_ratio") is not None else item.get("public_commission_rate"))
    if pub_rate and not getattr(product, "public_commission_rate", None):
        product.public_commission_rate = pub_rate
        meta["public_commission_rate"] = {"value": pub_rate, "status": "returned", "source": "chanxuan_mcp:cos_ratio"}
        changed = True

    # 3. 蝉选活动高佣率 activity_cos_ratio
    act_rate = _to_percent_str(item.get("activity_cos_ratio"))
    if act_rate:
        if not getattr(product, "activity_commission_rate", None):
            product.activity_commission_rate = act_rate
            product.activity_commission_source = "chanxuan_mcp:activity_cos_ratio"
            meta["activity_commission_rate"] = {"value": act_rate, "status": "returned", "source": "chanxuan_mcp:activity_cos_ratio"}
            changed = True
        if not getattr(product, "chanxuan_commission_rate", None):
            product.chanxuan_commission_rate = act_rate
            meta["chanxuan_commission_rate"] = {"value": act_rate, "status": "returned", "source": "chanxuan_mcp:activity_cos_ratio"}
            changed = True
        if not getattr(product, "commission_rate", None):
            product.commission_rate = act_rate

    if item.get("jx_status") is not None and getattr(product, "is_chanxuan_high_commission", None) is None:
        product.is_chanxuan_high_commission = (int(item["jx_status"]) == 2)
        changed = True

    # 4. 详情链接 / 库存 / 高佣到期日（如蝉选有返回则一并回填）
    cx_url = str(item.get("detail_url") or "").strip()
    if cx_url.startswith(("http://", "https://")) and not getattr(product, "detail_url", ""):
        product.detail_url = cx_url
        changed = True

    if item.get("total_stock") is not None and isinstance(item.get("total_stock"), int) and not getattr(product, "total_stock", None):
        product.total_stock = item["total_stock"]
        meta["total_stock"] = {"value": item["total_stock"], "status": "returned", "source": "chanxuan_mcp:total_stock"}
        changed = True

    exp = str(item.get("activity_expire") or item.get("high_commission_expiry") or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", exp) and not getattr(product, "high_commission_expiry", None):
        product.high_commission_expiry = exp
        meta["high_commission_expiry"] = {"value": exp, "status": "returned", "source": "chanxuan_mcp:activity_expire"}
        changed = True

    if changed:
        product.field_meta = meta
        view = public_dict(product)
        product.field_meta = view["field_meta"]
        product.manual_checklist = view["manual_checklist"]
        product.commission_gap_percentage_points = view["commission_gap_percentage_points"]
        product.commission_gap_risk_level = view["commission_gap_risk_level"]
        product.commission_gap_risk_notice = view["commission_gap_risk_notice"]
    return changed


def enrich_candidates(
    conn: sqlite3.Connection,
    products: list[Any],
    *,
    max_items: int = 5,
    http_post=None,
) -> int:
    """对初筛候选 Top 商品自动用蝉选 MCP 补齐售价与公开/高佣双佣金（0 蝉妈妈积分）。

    返回成功补齐的商品数量；未授权或网络报错时安全返回 0，绝不拖垮选品主流程。
    """
    if not products or not is_auto_enrich_enabled(conn) or not is_connected(conn):
        return 0
    enriched = 0
    for p in list(products)[:max(1, max_items)]:
        if getattr(p, "actual_price", None) and getattr(p, "public_commission_rate", None):
            continue
        kw = _search_keyword_for_product(p)
        if not kw:
            continue
        try:
            items = search_products(conn, kw, high_only=True, http_post=http_post)
            matched = _match_best_cx_item(p, items)
            if matched and apply_chanxuan_item(p, matched):
                enriched += 1
        except Exception:
            # 单个候选补价失败或授权失效时不中断主选品
            continue
    return enriched
