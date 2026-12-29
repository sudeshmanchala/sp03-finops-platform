"""Scoped MCP server for AWS FinOps read-only telemetry and lab-only mutation."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

import boto3
from mcp.server.fastmcp import FastMCP

from app.config import settings

mcp = FastMCP("aws-finops-mcp")


def _readonly_session(
    aws_access_key_id: str | None = None,
    aws_secret_access_key: str | None = None,
    region_name: str | None = None,
) -> boto3.Session:
    return boto3.Session(
        aws_access_key_id=aws_access_key_id or settings.aws_readonly_access_key_id or None,
        aws_secret_access_key=aws_secret_access_key or settings.aws_readonly_secret_access_key or None,
        region_name=region_name or settings.aws_region,
    )


def _mutation_session() -> boto3.Session:
    return boto3.Session(
        aws_access_key_id=settings.aws_mutation_access_key_id or None,
        aws_secret_access_key=settings.aws_mutation_secret_access_key or None,
        region_name=settings.aws_region,
    )


@mcp.tool()
def get_billing_records(
    days: int = 30,
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> dict[str, Any]:
    """Read-only tool: fetch daily billing records from fixtures or AWS Cost Explorer."""
    source = (data_source or settings.data_source).lower()
    if source == "aws":
        ce = _readonly_session(aws_access_key_id, aws_secret_access_key, region_name).client("ce")
        end_dt = date.today()
        start_dt = end_dt - timedelta(days=days)
        resp = ce.get_cost_and_usage(
            TimePeriod={"Start": start_dt.isoformat(), "End": end_dt.isoformat()},
            Granularity="DAILY",
            Metrics=["UnblendedCost", "UsageQuantity"],
            GroupBy=[{"Type": "DIMENSION", "Key": "SERVICE"}],
        )
        records = []
        total = 0.0
        for bucket in resp.get("ResultsByTime", []):
            day = bucket["TimePeriod"]["Start"]
            for grp in bucket.get("Groups", []):
                svc = grp["Keys"][0]
                amt = float(grp["Metrics"]["UnblendedCost"]["Amount"])
                total += amt
                records.append(
                    {
                        "date": day,
                        "resource_id": svc,
                        "service": svc,
                        "usage_hours": 24.0,
                        "unit_rate": round(amt / 24.0, 6),
                        "cost": round(amt, 4),
                        "currency": grp["Metrics"]["UnblendedCost"]["Unit"],
                        "provenance": "aws-cost-explorer",
                    }
                )
        return {
            "snapshot_date": end_dt.isoformat(),
            "currency": "USD",
            "window_days": days,
            "expected_total_cost": round(total, 2),
            "provenance": "aws-cost-explorer",
            "records": records,
        }

    billing_path = settings.fixtures_dir / "billing.json"
    return json.loads(billing_path.read_text(encoding="utf-8"))


@mcp.tool()
def get_inventory_resources(
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Read-only tool: list compute instances and unattached disks with tags."""
    source = (data_source or settings.data_source).lower()
    if source == "aws":
        ec2 = _readonly_session(aws_access_key_id, aws_secret_access_key, region_name).client("ec2")
        items: list[dict[str, Any]] = []
        for res in ec2.describe_instances().get("Reservations", []):
            for inst in res.get("Instances", []):
                tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
                items.append(
                    {
                        "resource_id": inst["InstanceId"],
                        "resource_type": "compute",
                        "service": "AmazonEC2",
                        "instance_type": inst.get("InstanceType", "unknown"),
                        "state": inst["State"]["Name"],
                        "tags": tags,
                        "provenance": "aws-ec2-api",
                    }
                )
        for vol in ec2.describe_volumes(Filters=[{"Name": "status", "Values": ["available"]}]).get("Volumes", []):
            tags = {t["Key"]: t["Value"] for t in vol.get("Tags", [])}
            items.append(
                {
                    "resource_id": vol["VolumeId"],
                    "resource_type": "disk",
                    "service": "AmazonEBS",
                    "instance_type": f"{vol.get('VolumeType', 'gp3')}-{vol.get('Size', 0)}gb",
                    "state": vol["State"],
                    "tags": tags,
                    "provenance": "aws-ec2-api",
                }
            )
        return items

    inv_path = settings.fixtures_dir / "inventory.json"
    items = json.loads(inv_path.read_text(encoding="utf-8"))
    state_path = settings.fixtures_dir / "sandbox_state.json"
    if state_path.exists():
        live_state = json.loads(state_path.read_text(encoding="utf-8"))
        for item in items:
            if item["resource_id"] in live_state:
                item["state"] = live_state[item["resource_id"]]
    return items


@mcp.tool()
def get_utilization_metrics(
    resource_id: Optional[str] = None,
    days: int = 30,
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> list[dict[str, Any]]:
    """Read-only tool: fetch CPU and Memory utilization metrics."""
    source = (data_source or settings.data_source).lower()
    if source == "aws" and resource_id:
        cw = _readonly_session(aws_access_key_id, aws_secret_access_key, region_name).client("cloudwatch")
        end_dt = date.today()
        start_dt = end_dt - timedelta(days=days)
        cpu_resp = cw.get_metric_statistics(
            Namespace="AWS/EC2",
            MetricName="CPUUtilization",
            Dimensions=[{"Name": "InstanceId", "Value": resource_id}],
            StartTime=start_dt.isoformat(),
            EndTime=end_dt.isoformat(),
            Period=86400,
            Statistics=["Average"],
        )
        mem_resp = cw.get_metric_statistics(
            Namespace="CWAgent",
            MetricName="mem_used_percent",
            Dimensions=[{"Name": "InstanceId", "Value": resource_id}],
            StartTime=start_dt.isoformat(),
            EndTime=end_dt.isoformat(),
            Period=86400,
            Statistics=["Average"],
        )
        mem_by_day = {dp["Timestamp"].date().isoformat(): dp["Average"] for dp in mem_resp.get("Datapoints", [])}
        out = []
        for dp in cpu_resp.get("Datapoints", []):
            day = dp["Timestamp"].date().isoformat()
            out.append(
                {
                    "date": day,
                    "resource_id": resource_id,
                    "cpu_avg_pct": round(dp["Average"], 2),
                    "mem_avg_pct": round(mem_by_day[day], 2) if day in mem_by_day else None,
                    "provenance": "aws-cloudwatch",
                }
            )
        return out

    util_path = settings.fixtures_dir / "utilization.json"
    records = json.loads(util_path.read_text(encoding="utf-8"))
    if resource_id:
        return [r for r in records if r["resource_id"] == resource_id]
    return records


def _lookup_live_resource(
    resource_id: str,
    source: str,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """Read authoritative resource state and tags directly from the configured source."""
    if source == "aws":
        ec2 = _readonly_session(aws_access_key_id, aws_secret_access_key, region_name).client("ec2")
        resp = ec2.describe_instances(InstanceIds=[resource_id])
        reservations = resp.get("Reservations", [])
        if not reservations or not reservations[0].get("Instances"):
            return None
        inst = reservations[0]["Instances"][0]
        tags = {t["Key"]: t["Value"] for t in inst.get("Tags", [])}
        return {
            "resource_id": inst["InstanceId"],
            "resource_type": "compute",
            "state": inst["State"]["Name"],
            "tags": tags,
        }

    inv_path = settings.fixtures_dir / "inventory.json"
    items = json.loads(inv_path.read_text(encoding="utf-8"))
    target = next((i for i in items if i["resource_id"] == resource_id), None)
    if not target:
        return None
    state_path = settings.fixtures_dir / "sandbox_state.json"
    if state_path.exists():
        state_map = json.loads(state_path.read_text(encoding="utf-8"))
        if resource_id in state_map:
            target["state"] = state_map[resource_id]
    return target


@mcp.tool()
def get_instance_status(
    resource_id: str,
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> str:
    """Read-only tool: check current instance state from the run's data source."""
    source = (data_source or settings.data_source).lower()
    res = _lookup_live_resource(resource_id, source, aws_access_key_id, aws_secret_access_key, region_name)
    return res["state"] if res else "unknown"


@mcp.tool()
def stop_sandbox_instance(
    resource_id: str,
    data_source: Optional[str] = None,
    aws_access_key_id: Optional[str] = None,
    aws_secret_access_key: Optional[str] = None,
    region_name: Optional[str] = None,
) -> dict[str, Any]:
    """Scoped mutation tool: NEVER trusts caller tags; re-reads authoritative tags and state first."""
    source = (data_source or settings.data_source).lower()
    target = _lookup_live_resource(resource_id, source, aws_access_key_id, aws_secret_access_key, region_name)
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

    if target.get("state") != "running":
        raise ValueError(f"Mutation skipped: resource {resource_id} is currently '{target.get('state')}', not 'running'.")

    if source == "aws":
        ec2 = _mutation_session().client("ec2")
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
