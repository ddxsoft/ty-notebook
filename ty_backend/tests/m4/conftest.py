"""Reuse the isolated Local runtime probe for M4 integration tests."""

from tests.m2.conftest import probe as probe, sandbox as sandbox
from tests.m4.live_stack import live_stack as live_stack
