"""Separate scoped mutation MCP server (env=lab EC2 stop only)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Optional

import boto3
from mcp.server.fastmcp import FastMCP

from app.config import settings
from app.storage import create_state_store
from mcp_servers.readonly_mcp import lookup_live_resource

mcp = FastMCP("sp03-mutation-mcp")


def _mutation_session(
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> boto3.Session:
    return boto3.Session(
        aws_access_key_id=(settings.aws_mutation_access_key_id or aws_access_key_id or None),
        aws_secret_access_key=(settings.aws_mutation_secret_access_key or aws_secret_access_key or None),
        region_name=(region_name or settings.aws_region),
    )


def _verify_approval(approval_id: Optional[str], resource_id: str) -> None:
    """Require a valid, unexpired, unused approval record matching resource_id."""
    if not approval_id or not str(approval_id).strip():
        raise PermissionError(
            f"Mutation denied: stopping {resource_id} requires a valid approval_id recorded in the database."
        )
    store = create_state_store()
    record = store.get_approval(str(approval_id).strip())
    if not record:
        raise PermissionError(f"Mutation denied: approval_id '{approval_id}' not found.")
    if record.target_resource_id != resource_id:
        raise PermissionError(
            f"Mutation denied: approval_id '{approval_id}' is bound to '{record.target_resource_id}', not '{resource_id}'."
        )
    if record.executed:
        raise PermissionError(f"Mutation denied: approval_id '{approval_id}' has already been executed.")
    if datetime.now(timezone.utc) > datetime.fromisoformat(record.expires_at_utc):
        raise PermissionError(f"Mutation denied: approval_id '{approval_id}' has expired.")


@mcp.tool()
def stop_sandbox_instance(
    resource_id: str,
    approval_id: Optional[str] = None,
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> dict[str, Any]:
    """Scoped mutation tool: NEVER trusts caller tags; re-reads authoritative tags, state, and approval first."""
    source = (data_source or settings.data_source).lower()
    target = lookup_live_resource(resource_id, source, aws_access_key_id, aws_secret_access_key, region_name)
    if not target:
        raise ValueError(f"Unknown sandbox instance: {resource_id}")

    if target.get("resource_type") != "compute":
        raise PermissionError(f"Mutation denied: {resource_id} is not a compute instance.")

    tags = target.get("tags") or {}
    env_tag = str(tags.get("env", "")).strip().lower()
    owner_tag = str(tags.get("owner", "")).strip()
    protected = str(tags.get("protected", "")).strip().lower() == "true"

    if protected or env_tag != "lab":
        raise PermissionError(
            f"Mutation denied: resource {resource_id} has env={env_tag or 'missing'}, protected={protected}. Only env=lab is permitted."
        )
    if not owner_tag or owner_tag.lower() == "unknown":
        raise PermissionError(f"Mutation denied: resource {resource_id} has no verified owner.")

    # Verify DB-backed owner approval BEFORE touching even a lab instance
    _verify_approval(approval_id, resource_id)

    if target.get("state") != "running":
        raise ValueError(f"Mutation skipped: resource {resource_id} is currently '{target.get('state')}', not 'running'.")

    if source == "aws":
        ec2 = _mutation_session(aws_access_key_id, aws_secret_access_key, region_name).client("ec2")
        resp = ec2.stop_instances(InstanceIds=[resource_id])
        current = resp["StoppingInstances"][0]["CurrentState"]["Name"]
        return {"resource_id": resource_id, "action": "stop_instance", "new_state": current}

    state_path = settings.fixtures_dir / "sandbox_state.json"
    state_map = json.loads(state_path.read_text(encoding="utf-8"))
    if resource_id not in state_map:
        raise ValueError(f"Unknown sandbox instance: {resource_id}")
    state_map[resource_id] = "stopped"
    state_path.write_text(json.dumps(state_map, indent=2), encoding="utf-8")
    return {"resource_id": resource_id, "action": "stop_instance", "new_state": "stopped"}


if __name__ == "__main__":
    mcp.run()
