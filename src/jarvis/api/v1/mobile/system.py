"""
Mobile system routes.

Security note: this router previously exposed `/system/run` (arbitrary shell
execution on the BACKEND container) and `/system/info` (backend host stats).
Both were removed — the product executes on the *paired laptop*, via the
agent channel (`/api/v1/ws/agents/{device_id}/*`), which applies the command
policy and audit log. Nothing on the phone app called the removed routes.
"""

from fastapi import APIRouter

from .models import CommandResponse

router = APIRouter()


@router.get("/commands/ping", response_model=CommandResponse)
async def ping():
    """Ping endpoint to test connectivity."""
    return CommandResponse(
        status="success",
        message="pong - JARVIS backend is running"
    )
