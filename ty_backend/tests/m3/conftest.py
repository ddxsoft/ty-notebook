"""Reuse the isolated M2 runtime probe (real SQLite migration, no external net)."""

from tests.m1.conftest import sandbox as sandbox
from tests.m2.conftest import probe as probe
