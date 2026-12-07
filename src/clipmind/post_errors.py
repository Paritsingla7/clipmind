"""The one error every platform raises when a post or a stats read fails (posting.py decides what happens next)."""
from __future__ import annotations


class PostError(Exception):
    """retry: worth trying again later (daily limit, network, sign-in to renew); otherwise the post is marked failed.
    wait_s: how long to wait before that retry."""

    def __init__(self, message: str, retry: bool = False, wait_s: float = 900):
        super().__init__(message)
        self.retry = retry
        self.wait_s = wait_s
