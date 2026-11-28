# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only

import hashlib
import json

import requests
from django.core.cache import cache

from plane.license.utils.encryption import decrypt_data


class DingTalkError(Exception):
    pass


def _post(path, payload, token=None):
    headers = {"x-acs-dingtalk-access-token": token} if token else {}
    try:
        response = requests.post(
            "https://api.dingtalk.com/v1.0/" + path,
            json=payload,
            headers=headers,
            timeout=(5, 15),
            allow_redirects=False,
        )
        if response.status_code == 429:
            raise DingTalkError("dingtalk_rate_limited")
        if response.status_code >= 500:
            raise DingTalkError("dingtalk_unavailable")
        if response.status_code != 200:
            raise DingTalkError("dingtalk_rejected")
        data = response.json()
    except (requests.RequestException, ValueError):
        raise DingTalkError("dingtalk_unavailable") from None
    if not isinstance(data, dict) or data.get("errcode", 0) != 0 or data.get("code"):
        raise DingTalkError("dingtalk_rejected")
    return data


def access_token(config, refresh=False):
    fingerprint = hashlib.sha256((config.app_key + config.secret_encrypted).encode()).hexdigest()
    key = f"dingtalk:token:{config.workspace_id}:{fingerprint}"
    token = None if refresh else cache.get(key)
    if token:
        return token
    secret = decrypt_data(config.secret_encrypted)
    if not secret:
        raise DingTalkError("dingtalk_secret_unavailable")
    data = _post("oauth2/accessToken", {"appKey": config.app_key, "appSecret": secret})
    token = data.get("accessToken")
    expires = data.get("expireIn")
    if not isinstance(token, str) or not token or not isinstance(expires, int) or expires <= 0:
        raise DingTalkError("dingtalk_rejected")
    cache.set(key, token, timeout=max(1, min(expires - 60, 7200)))
    return token


def send_member_message(config, binding, content):
    """Send once. Timeouts are ambiguous and must not trigger automatic retries."""
    if not config.enabled:
        raise DingTalkError("dingtalk_disabled")
    data = _post(
        "robot/oToMessages/batchSend",
        {
            "robotCode": config.robot_code,
            "userIds": [binding.dingtalk_user_id],
            "msgKey": "sampleText",
            "msgParam": json.dumps({"content": content}, ensure_ascii=False),
        },
        access_token(config),
    )
    if data.get("invalidStaffIdList") or data.get("flowControlledStaffIdList"):
        raise DingTalkError("dingtalk_recipient_rejected")
    if not data.get("processQueryKey"):
        raise DingTalkError("dingtalk_rejected")
    return data["processQueryKey"]
