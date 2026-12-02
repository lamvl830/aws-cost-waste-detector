from typing import Any

import boto3

from datetime import datetime, timezone

from aws_cost_waste_detector.ec2 import (
    list_running_instances,
)
from aws_cost_waste_detector.ec2_oversized import (
    scan_oversized_ec2,
)

from aws_cost_waste_detector.ec2_idle import (
    Ec2IdleThresholds,
    Ec2Utilization,
    scan_idle_ec2,
)

from aws_cost_waste_detector.ec2_pricing import Ec2OnDemandPriceProvider
from aws_cost_waste_detector.notifications import (
    should_send_finding_notification,
)
from aws_cost_waste_detector.notifier import SnsNotifier
from aws_cost_waste_detector.pricing.ebs import AwsEbsPriceProvider
from aws_cost_waste_detector.pricing.eip import AwsEipPriceProvider
from aws_cost_waste_detector.prioritization import (
    calculate_current_finding_priority,
)
from aws_cost_waste_detector.reconciliation import find_missing_items
from aws_cost_waste_detector.reporting import build_cost_summary
from aws_cost_waste_detector.scanners.ebs import scan_unattached_ebs
from aws_cost_waste_detector.scanners.eip import scan_unused_eips
from aws_cost_waste_detector.storage.dynamodb import (
    finding_key,
    list_active_findings,
    mark_finding_notified,
    resolve_finding,
    save_finding,
)


def run_detector(
    session: boto3.Session,
    *,
    region: str,
    storage_region: str | None = None,
    table_name: str = "WasteFindings",
    notifier: SnsNotifier | None = None,
    grace_period_days: int = 7,
    ec2_idle_lookback_days: int = 7,
    ec2_idle_thresholds: Ec2IdleThresholds | None = None,
) -> dict[str, Any]:
    """
    Run the complete AWS cost-waste detection workflow.

    This function contains no CLI-specific behavior so it can be
    reused by both the command-line interface and AWS Lambda.
    """
    sts = session.client("sts")
    identity = sts.get_caller_identity()

    account_id = identity["Account"]
    partition = identity["Arn"].split(":", 2)[1]

    if storage_region is None:
        storage_region = region

    # Resource clients operate in the region currently being scanned.
    ec2 = session.client(
        "ec2",
        region_name=region,
    )

    cloudwatch = session.client(
        "cloudwatch",
        region_name=region,
    )

    # AWS Pricing is exposed through us-east-1 even when the
    # resources being evaluated exist in another AWS region.
    pricing_client = session.client(
        "pricing",
        region_name="us-east-1",
    )

    ebs_price_provider = AwsEbsPriceProvider(
        pricing_client,
    )

    eip_price_provider = AwsEipPriceProvider(
        pricing_client,
    )

    ec2_price_provider = Ec2OnDemandPriceProvider(
        pricing_client,
    )

    # Detector state remains centralized in the deployment/storage
    # region even when resources are scanned in other regions.
    dynamodb_resource = session.resource(
        "dynamodb",
        region_name=storage_region,
    )

    table = dynamodb_resource.Table(
        table_name
    )

    # Capture active findings before the current scan so we can
    # detect findings that have disappeared.
    stored_active_findings = list_active_findings(
        table,
        account_id=account_id,
        region=region,
    )

    findings = []
    reconciled_rule_ids = set()

    # Unattached EBS volumes.
    ebs_findings = list(
        scan_unattached_ebs(
            ec2,
            account_id=account_id,
            region=region,
            partition=partition,
            price_provider=ebs_price_provider,
        )
    )

    findings.extend(
        ebs_findings
    )

    reconciled_rule_ids.add(
        "EBS_CURRENTLY_UNATTACHED"
    )

    # Unused Elastic IP addresses.
    eip_findings = list(
        scan_unused_eips(
            ec2,
            account_id=account_id,
            region=region,
            partition=partition,
            price_provider=eip_price_provider,
        )
    )

    findings.extend(
        eip_findings
    )

    reconciled_rule_ids.add(
        "EIP_UNUSED"
    )

    # ---------------------------------------------------------
    # Shared EC2 inventory and CloudWatch utilization
    # ---------------------------------------------------------

    # Discover running instances once for this region.
    # Both EC2 detection rules will reuse the same inventory.
    running_instances = list_running_instances(
        ec2
    )

    # Share utilization results between the idle and oversized
    # scanners to avoid duplicate CloudWatch API requests.
    #
    # This cache is created fresh for every regional execution,
    # preventing metrics from another region or an earlier scan
    # from being reused accidentally.
    utilization_cache: dict[str, Ec2Utilization] = {}

    # Both scanners must use the same observation window.
    # Otherwise, cached metrics could represent different periods.
    scan_now = datetime.now(timezone.utc)

    # ---------------------------------------------------------
    # Rule 1: Idle EC2 detection
    # ---------------------------------------------------------

    ec2_idle_findings = list(
        scan_idle_ec2(
            ec2,
            cloudwatch,
            account_id=account_id,
            region=region,
            partition=partition,
            price_provider=ec2_price_provider,
            lookback_days=ec2_idle_lookback_days,
            thresholds=ec2_idle_thresholds,
            instances=running_instances,
            utilization_cache=utilization_cache,
            now=scan_now,
        )
    )

    findings.extend(ec2_idle_findings)

    # Reconcile previously idle instances that no longer
    # meet the idle detection criteria.
    reconciled_rule_ids.add("EC2_IDLE")

    # ---------------------------------------------------------
    # Rule 2: Oversized EC2 detection
    # ---------------------------------------------------------

    # Track whether the oversized EC2 scan completed reliably.
    # Incomplete scans must not resolve existing findings.

    oversized_scan_status = {"complete": True}

    ec2_oversized_findings = list(
        scan_oversized_ec2(
            ec2,
            cloudwatch,
            account_id=account_id,
            region=region,
            partition=partition,
            price_provider=ec2_price_provider,
            lookback_days=ec2_idle_lookback_days,
            idle_thresholds=ec2_idle_thresholds,
            instances=running_instances,
            utilization_cache=utilization_cache,
            now=scan_now,
            scan_status=oversized_scan_status,
        )
    )

    findings.extend(ec2_oversized_findings)

    # A previously oversized instance may no longer qualify
    # after its workload changes or the instance is resized.
    #
    # Reconcile this rule independently of EC2_IDLE.
    # Only reconcile this rule when the scanner completed.
    # Otherwise, preserve existing findings in DynamoDB.
    if oversized_scan_status["complete"]:
        reconciled_rule_ids.add("EC2_OVERSIZED")


    persistence_results = []

    for finding in findings:
        result = save_finding(
            table,
            finding,
            grace_period_days=grace_period_days,
        )

        persistence_results.append(
            {
                "resource_id": finding.resource_id,
                "rule_id": finding.rule_id,
                "result": result,
            }
        )

    notification_results = []
    ranked_findings = []

    for finding in findings:
        stored_item = next(
            (
                item
                for item in stored_active_findings
                if item.get("resource_id") == finding.resource_id
                and item.get("rule_id") == finding.rule_id
            ),
            None,
        )

        priority = calculate_current_finding_priority(
            finding,
            existing_item=stored_item,
        )

        notification_item = {
            **finding.to_dict(),
            **finding_key(finding),
            **priority,
            "last_notified_at": (
                stored_item.get("last_notified_at")
                if stored_item is not None
                else None
            ),
        }

        if (
            notifier is not None
            and should_send_finding_notification(
                notification_item
            )
        ):
            # Only mark a finding as notified after SNS publishes.
            # A failed publish remains eligible for retry.
            message_id = notifier.send_finding(
                notification_item
            )

            notified_at = mark_finding_notified(
                table,
                notification_item,
            )

            notification_results.append(
                {
                    "resource_id": finding.resource_id,
                    "rule_id": finding.rule_id,
                    "message_id": message_id,
                    "notified_at": notified_at,
                }
            )

        ranked_findings.append(
            {
                **finding.to_dict(),
                **priority,
            }
        )

    ranked_findings.sort(
        key=lambda item: item["priority_score"],
        reverse=True,
    )

    missing_findings = find_missing_items(
        findings,
        stored_active_findings,
        reconciled_rule_ids=reconciled_rule_ids,
    )

    resolved_results = []

    for item in missing_findings:
        resolve_finding(
            table,
            item,
        )

        resolved_results.append(
            {
                "resource_id": item.get("resource_id"),
                "rule_id": item.get("rule_id"),
                "result": "RESOLVED",
            }
        )

    summary = build_cost_summary(
        ranked_findings,
    )

    return {
        "account_id": account_id,
        "region": region,
        "findings": ranked_findings,
        "summary": summary,
        "persistence_results": persistence_results,
        "resolution_results": resolved_results,
        "notification_results": notification_results,
    }