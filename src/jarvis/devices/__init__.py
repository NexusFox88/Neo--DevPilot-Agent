"""
Devices package for JARVIS.

What remains after the production-readiness prune:
- `agent_registry` — the LIVE agent registry (paired laptops over WebSocket).
- `device_credentials` — enrollment tokens that pin a pairing code to one laptop.

The unused multi-device orchestration stack (DeviceRegistry / TaskDistributor /
DeviceProtocol / multi_device store / universal SSH controller) was removed —
no phone-app flow or mounted route referenced it.
"""

from jarvis.devices.agent_registry import (
    AgentRegistry,
    RegisteredAgent,
    get_agent_registry,
    normalize_agent_device_id,
)
from jarvis.devices import device_credentials

__all__ = [
    "AgentRegistry",
    "RegisteredAgent",
    "get_agent_registry",
    "normalize_agent_device_id",
    "device_credentials",
]
