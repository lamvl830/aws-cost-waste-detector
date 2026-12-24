# Changelog

All notable changes to AWS Cost Waste Detector are documented here.

## [0.4.0] - 2026-12-02

### Added
- Advisory `EC2_OVERSIZED` detection for potentially overprovisioned On-Demand EC2 instances using CloudWatch CPU and network utilization.
- Same-family smaller EC2 instance recommendations with hardware and architecture compatibility checks.
- Availability Zone instance-type offering validation for recommended candidates.
- Estimated monthly savings based on current and candidate On-Demand compute prices.
- Detailed right-sizing findings in private HTML reports, including suggested instance types, estimated savings, and workload-review warnings.
- Automated tests for right-sizing classification, candidate selection, pricing, availability, reporting, and incomplete evaluation scenarios.

### Changed
- Shared EC2 inventory and CloudWatch utilization data between idle detection and right-sizing analysis to avoid duplicate retrieval.
- Improved DynamoDB finding reconciliation to avoid incorrectly resolving existing `EC2_OVERSIZED` findings when evaluations are incomplete or inconclusive.
- Expanded the automated test suite to 236 passing tests for the v0.4.0 release.
- Updated project documentation for right-sizing functionality and its limitations.

### Notes
- Right-sizing recommendations are advisory only; the detector does not automatically resize or modify customer resources.
- Memory demand, network and EBS performance, workload compatibility, and real-world pricing commitments require independent review before resizing.
- Terraform deployment and Lambda smoke tests were completed across `us-east-1` and `us-east-2`. The live test produced zero findings, so positive right-sizing detection and nonempty report paths were validated by automated tests rather than a live qualifying instance.

## [0.3.0] - 2026-09-30
### Added
- Idle On-Demand EC2 instance detection
- CloudWatch utilization analysis using CPU and network metrics
- Configurable Idle EC2 lookback period and utilization thresholds
- Minimum CloudWatch metric-coverage requirement for idle classification
- Live EC2 On-Demand pricing and estimated monthly compute savings
- EC2 instance discovery across configured scan regions
- Direct AWS Console links for Idle EC2 findings
- Reusable CloudWatch metric-query helper
- Detector-level orchestration tests for Idle EC2
- Lambda configuration tests for Idle EC2 environment settings
### Changed
- Lambda IAM permissions now include `ec2:DescribeInstances` and
  `cloudwatch:GetMetricData`
- Lambda timeout is configurable and defaults to 180 seconds
- EC2 utilization metrics are queried in the region where each instance runs
- Idle EC2 classification fails safe when required metrics are missing or
  metric coverage is insufficient
- HTML reports display `Region(s)` for single-region and multi-region scans
- Documentation updated for Idle EC2 detection, CloudWatch metrics, pricing,
  configuration, architecture, and security
- Automated test suite expanded to 149 tests
## [0.2.0] - 2026-09-17

### Added

- Multi-region AWS resource scanning
- Configurable `scan_regions` Terraform setting
- Centralized finding persistence across scan regions
- Consolidated multi-region HTML reports
- Multi-region S3 report paths
- Region parsing and multi-region orchestration tests
### Changed

- Detector now separates resource scan regions from the infrastructure
  deployment region
- Findings from multiple regions are aggregated into one cost summary
- Documentation updated for the multi-region architecture

## [0.1.0]
### Added
- Unattached EBS volume detection
- Unused Elastic IP detection
- Live AWS Pricing API integration
- Estimated monthly and annual savings
- Finding lifecycle tracking
- Priority scoring
- DynamoDB persistence
- HIGH and CRITICAL SNS finding notifications
- Private HTML reports in Amazon S3
- Presigned report URLs
- EventBridge scheduled scans
- CloudWatch error and throttling alarms
- Terraform deployment