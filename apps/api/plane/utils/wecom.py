# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

import hashlib

import requests
from django.core.cache import cache
from plane.license.utils.encryption import decrypt_data


class WeComError(Exception):
    pass


def _request(path, *, params, payload=None):
    try:
        method = requests.get if payload is None else requests.post
        kwargs = {"params": params, "timeout": (5, 15), "allow_redirects": False}
        if payload is not None:
            kwargs["json"] = payload
        response = method("https://qyapi.weixin.qq.com/cgi-bin/" + path, **kwargs)
        if response.status_code == 429:
            raise WeComError("wecom_rate_limited")
        if response.status_code >= 500:
            raise WeComError("wecom_unavailable")
        if response.status_code != 200:
            raise WeComError("wecom_rejected")
        data = response.json()
    except (requests.RequestException, ValueError):
        # Request exceptions can contain credentials in query strings. Never propagate them.
        raise WeComError("wecom_unavailable") from None
    if not isinstance(data, dict) or data.get("errcode", 0) != 0:
        if isinstance(data, dict) and data.get("errcode") == 60020:
            raise WeComError("wecom_ip_not_allowed")
        if isinstance(data, dict) and data.get("errcode") in (45009, 45011):
            raise WeComError("wecom_rate_limited")
        raise WeComError("wecom_rejected")
    return data


def access_token(config, refresh=False):
    fingerprint = hashlib.sha256((config.corp_id + config.secret_encrypted).encode()).hexdigest()
    key = f"wecom:token:{config.workspace_id}:{fingerprint}"
    token = None if refresh else cache.get(key)
    if token:
        return token
    secret = decrypt_data(config.secret_encrypted)
    if not secret:
        raise WeComError("wecom_secret_unavailable")
    data = _request("gettoken", params={"corpid": config.corp_id, "corpsecret": secret})
    token, expires = data.get("access_token"), data.get("expires_in")
    if not isinstance(token, str) or not token or not isinstance(expires, int) or expires <= 0:
        raise WeComError("wecom_rejected")
    cache.set(key, token, timeout=max(1, min(expires - 60, 7200)))
    return token


def send_member_message(config, binding, content, message_type="text"):
    """Send once; ambiguous timeouts must never trigger automatic retries."""
    if message_type not in ("text", "markdown"):
        raise ValueError("Unsupported message type")
    if not config.enabled:
        raise WeComError("wecom_disabled")
    if not binding.wecom_user_id or binding.wecom_user_id == "@all" or "|" in binding.wecom_user_id:
        raise WeComError("wecom_recipient_rejected")
    if len(content.encode("utf-8")) > 2048:
        raise WeComError("wecom_message_too_long")
    data = _request(
        "message/send",
        params={"access_token": access_token(config)},
        payload={
            "touser": binding.wecom_user_id,
            "msgtype": message_type,
            "agentid": int(config.agent_id),
            message_type: {"content": content},
            "safe": 0,
        },
    )
    if any(data.get(key) for key in ("invaliduser", "invalidparty", "invalidtag", "unlicenseduser")):
        raise WeComError("wecom_recipient_rejected")
    if not data.get("msgid"):
        raise WeComError("wecom_rejected")
    return data["msgid"]
