"""Discard exception bodies from third-party libraries before writing logs."""

import logging
import os
import re


def install():
    original = logging.getLogRecordFactory()

    def record(*args, **kwargs):
        item = original(*args, **kwargs)
        msg = item.getMessage()
        for name in (
            "BOT_TOKEN",
            "APP_SECRET",
            "VPN_API_KEY",
            "HEXPARTNERS_API_KEY",
            "HEXPARTNERS_WEBHOOK_SECRET",
            "CRYPTO_TOKEN",
            "PAYMENT_API_KEY",
            "POSTGRES_PASSWORD",
        ):
            if value := os.getenv(name):
                msg = msg.replace(value, "[hidden]")
        msg = re.sub(
            r"(?i)(https?://|postgresql[^:]*://|bearer\s+|v2raytun://)\S+",
            "[hidden]",
            msg,
        )
        msg = re.sub(r"/api/connect/\d+/[a-f0-9]{64}", "/api/connect/[hidden]", msg)
        msg = re.sub(r"/sub/[0-9]+-[a-f0-9]{64}", "/sub/[hidden]", msg)
        if item.exc_info:
            msg = "Exception: " + getattr(item.exc_info[0], "__name__", "unknown")
            item.exc_info = None
            item.exc_text = None
        item.msg, item.args = msg, ()
        return item

    logging.setLogRecordFactory(record)
