"""Ecosystem integrations.

To add one, implement :class:`~faultcap.adapters.base.Adapter` and append an
instance to ``ADAPTERS``. Nothing else needs to change.
"""

from __future__ import annotations

from faultcap.adapters.base import Adapter
from faultcap.adapters.docker import DockerAdapter
from faultcap.adapters.go import GoAdapter
from faultcap.adapters.java import JavaAdapter
from faultcap.adapters.node import NodeAdapter
from faultcap.adapters.python import PythonAdapter
from faultcap.adapters.rust import RustAdapter

ADAPTERS: tuple[Adapter, ...] = (
    PythonAdapter(),
    NodeAdapter(),
    DockerAdapter(),
    GoAdapter(),
    RustAdapter(),
    JavaAdapter(),
)

__all__ = ["ADAPTERS", "Adapter"]
