# AWS Cost Waste Detector

A self-hosted AWS FinOps tool that automatically identifies potentially wasteful AWS resources, estimates their cost, tracks finding history, prioritizes savings opportunities, and generates private HTML reports.

The detector runs entirely inside your AWS account using AWS Lambda and Terraform.

> **Release status:** v0.4.0 has been deployed to the AWS development environment and passed its initial multi-region smoke test. v0.3.0 remains the latest tagged release. The v0.4.0 GitHub release is pending.

## Features (v0.4.0 development)

AWS Cost Waste Detector currently detects:

- Unattached Amazon EBS volumes
- Unused Elastic IP addresses
- Idle On-Demand EC2 instances
- Potentially oversized On-Demand EC2 instances (`EC2_OVERSIZED`), with advisory right-sizing suggestions

It also provides:

- Live AWS Pricing API integration
- Estimated monthly and annual savings
- Finding lifecycle tracking
- Priority scoring
- DynamoDB persistence
- HIGH and CRITICAL finding notifications
- Private HTML reports stored in Amazon S3
- Temporary presigned report URLs
- EventBridge scheduled scans
- Multi-region AWS resource scanning
- Shared CloudWatch utilization analysis for idle and right-sizing EC2 scans
- EC2 instance-family capacity comparisons and Availability Zone offering checks for right-sizing candidates
- Conservative finding reconciliation when right-sizing evaluations are incomplete
- CloudWatch logging
- Lambda error and throttling alarms
- Terraform-based deployment

## Example Workflow

```text
EventBridge Scheduler
        |
        v
    AWS Lambda
        |
        +----> Scan EBS volumes
        |
        +----> Scan Elastic IPs
        |
        +----> Discover running EC2 instances
        |          |
        |          +----> Read and reuse CloudWatch utilization metrics
        |          |
        |          +----> Check idle EC2 conditions
        |          |
        |          +----> Check potential EC2 right-sizing
        |                     |
        |                     +----> Compare instance-family specifications
        |                     +----> Verify candidate AZ offering
        |
        +----> AWS Pricing API (current and candidate costs)
        |
        v
    Build Findings
        |
        +----> DynamoDB lifecycle history
        |
        +----> Priority scoring
        |
        +----> SNS alerts
        |
        v
 Generate HTML Report
        |
        v
    Private S3 Bucket
        |
        v
 Temporary Presigned URL
```

## Why This Project?

AWS provides powerful cost-management tools, but teams can still miss resource-level waste between billing reviews.

AWS Cost Waste Detector complements those services by:

- Scanning actual AWS resources on a schedule
- Tracking findings across scans instead of reporting one-time observations
- Waiting for waste conditions to persist before prioritizing them
- Ranking findings by estimated savings, severity, and age
- Sending alerts when high-priority waste is detected
- Generating private, account-local reports without sending AWS credentials or resource data to an external service

Current examples include:

- EBS volumes left unattached after EC2 instances are terminated
- Elastic IP addresses that remain allocated but unused
- Running On-Demand EC2 instances with sustained low CPU and network activity
- Overprovisioned On-Demand EC2 instances that may have less expensive, smaller alternatives
- Resources that continue generating avoidable costs over time

This project is not intended to replace AWS Cost Optimization Hub, Trusted Advisor, Compute Optimizer, or Cost Explorer. It provides a focused, self-hosted workflow for turning specific resource conditions into persistent findings and actionable alerts.

## Idle EC2 Detection

The detector can identify running On-Demand EC2 instances that appear consistently idle over a configurable lookback window.

By default, an instance is considered idle only when all of the following conditions are met:

- The instance is running
- The instance is On-Demand rather than Spot
- The instance has existed for the full 7-day lookback window
- Average CPU utilization is at or below 5%
- Maximum CPU utilization is at or below 20%
- Total inbound network traffic is at or below 100 MiB over the lookback window
- Total outbound network traffic is at or below 100 MiB over the lookback window
- At least 80% of expected CloudWatch metric data is available

The detector fails safe when telemetry is incomplete. Missing required metrics or insufficient metric coverage do not cause an instance to be classified as idle.

The current idle rule does not use memory utilization because standard EC2 CloudWatch metrics do not include memory without an additional CloudWatch Agent. Idle EC2 findings are recommendations only; the detector does not stop or terminate instances automatically.

## EC2 Right-Sizing Detection (v0.4.0 — in development)

The `EC2_OVERSIZED` rule identifies **potential** On-Demand EC2 right-sizing opportunities. It reviews instances with relatively low (but not fully idle) utilization and evaluates a smaller instance type from the **same instance family**. Recommendations are advisory; the detector never resizes an instance automatically.

### Default eligibility checks

An instance must:

- Be running On-Demand (not Spot) and not use Dedicated Host tenancy.
- Have existed for the entire observation period (7 days by default, shared with the idle EC2 lookback setting).
- Have average CPU utilization **at or below 15%** and maximum CPU utilization **at or below 40%**.
- Have total inbound and outbound network traffic **at or below 1,024 MiB each** over the lookback period.
- Have at least **80%** CloudWatch metric coverage, with all required utilization values present and valid.
- **Not** already qualify for `EC2_IDLE`, avoiding overlapping idle and right-sizing opportunities.

### Candidate selection and validation

The detector retrieves EC2 instance-type specifications, compares vCPU and memory capacity, requires compatible CPU architecture, and selects a smaller candidate in the same instance family. It verifies that AWS offers the candidate in the instance's Availability Zone and checks that valid On-Demand pricing indicates **positive estimated compute savings**.

If a required price, metric, current instance specification, or Availability Zone is missing or invalid, the affected evaluation is inconclusive. An incomplete regional right-sizing scan does **not** reconcile away existing `EC2_OVERSIZED` findings in DynamoDB. AWS API errors abort the scan rather than being treated as a clean, empty result.

The initial implementation selects a single closest smaller candidate; if that candidate is not offered in the current Availability Zone, it does not automatically try every other size.

### Manual review required

Default EC2 CloudWatch metrics do **not** provide guest memory utilization. CPU and network metrics alone cannot prove a smaller instance will be safe. Review memory usage, EBS and network throughput, peak/burst requirements, CPU architecture compatibility, application behavior, and the deployment strategy before acting. An Availability Zone offering does not guarantee on-demand launch capacity.

The right-sizing thresholds currently use **Python code defaults**; the lookback window reuses the EC2 idle lookback configuration. Dedicated Terraform environment settings for right-sizing thresholds have not been added.

## Finding Lifecycle

Findings progress through a simple lifecycle:

```text
OBSERVED
    |
    | condition persists beyond grace period
    v
OPEN
    |
    | resource is no longer wasteful
    v
RESOLVED
```

A resolved finding that appears again begins a new observation window. Right-sizing findings are only eligible for automatic resolution after a conclusive regional `EC2_OVERSIZED` scan; incomplete evaluations preserve previously active findings.

The default grace period is 7 days and can be configured through Terraform.

## Priority Scoring

Findings are ranked using:

- Estimated monthly savings
- Finding age
- Severity

Priority labels are:

```text
LOW
MEDIUM
HIGH
CRITICAL
```

This helps surface the savings opportunities that are most worth reviewing first.

## Cost Estimation

The detector retrieves live AWS pricing rather than relying only on hardcoded prices.

Current pricing support includes:

### Amazon EBS

Storage pricing is retrieved using the AWS Pricing API and applied to the size and volume type of unattached EBS volumes.

### Elastic IP / Public IPv4

The detector retrieves the current public IPv4 hourly price and estimates the monthly cost using approximately 730 hours per month.

### Amazon EC2

For supported On-Demand Linux/UNIX and Windows instances, the detector retrieves the current hourly instance price from the AWS Pricing API.

When an instance qualifies as idle, estimated monthly savings are based on:

```text
hourly On-Demand price × 730 hours
```

For an `EC2_OVERSIZED` recommendation, the scanner compares the current and smaller instance's hourly On-Demand prices:

```text
(current hourly price − candidate hourly price) × 730 hours
```

A right-sizing finding requires a valid **positive** estimated savings amount. Both estimates are compute-only approximations assuming 730 hours of usage per month; they do not account for attached storage, data transfer, workload changes, Savings Plans, Reserved Instance benefits, or other billing adjustments. Actual savings and workload suitability require review.

Savings values are estimates. Actual AWS billing may vary.

For some EBS volume types, additional IOPS or throughput charges may not be included in the current estimate.

## HTML Reports

Every scan generates a self-contained HTML report containing:

- AWS account
- Region(s)
- Generation timestamp
- Current findings
- Estimated monthly savings
- Estimated annual savings
- Priority
- Severity
- Resource type
- Resource IDs
- Finding age
- Recommendations
- For `EC2_OVERSIZED`, the current instance type, suggested smaller type, and an explicit workload-review warning
- AWS Console links (including right-sizing findings)

Reports are stored in a private S3 bucket.

Public access is blocked, encryption at rest is enabled, and reports are automatically deleted after the configured retention period.

A temporary presigned URL is generated for private report access.

## Notifications

Amazon SNS is used for notifications.

### Finding Alerts

HIGH and CRITICAL findings can trigger immediate notifications.

The detector records when a finding was successfully notified so the same finding is not repeatedly emailed on every scan.

### Report Notifications

When a scan contains findings, the detector sends a consolidated summary containing estimated savings and a private report link.

Empty scans still generate reports but do not send unnecessary report emails.

### Detector Health Alerts

CloudWatch alarms monitor:

- Lambda execution errors
- Lambda throttling

These alarms publish to the detector SNS topic.

## Security

AWS Cost Waste Detector is self-hosted.

AWS resources and finding data remain inside the customer's AWS account.

The detector does **not** require customer AWS access keys to be sent to an external service.

The Lambda execution role can:

- Describe supported AWS resources, including instance types and instance-type offerings (`ec2:DescribeInstanceTypes` and `ec2:DescribeInstanceTypeOfferings`)
- Read EC2 utilization metrics from CloudWatch
- Read AWS pricing
- Read and write its own DynamoDB findings
- Publish to its own SNS topic
- Read and write reports in its own S3 bucket
- Write its own CloudWatch logs

The detector does **not** receive permissions to automatically delete EBS volumes, release Elastic IP addresses, stop/terminate EC2 instances, or change EC2 instance types. Right-sizing findings are review-only.

See the full [Security Model](docs/SECURITY.md).

## Architecture

The main AWS services used are:

```text
Amazon EventBridge Scheduler
AWS Lambda
Amazon EC2 APIs (including instance-type specifications and offerings)
Amazon CloudWatch
AWS Pricing API
Amazon DynamoDB
Amazon S3
Amazon SNS
AWS IAM
```

The detector infrastructure is deployed in one AWS region, while supported AWS resources can be scanned across multiple configured regions.

For a deeper explanation, see the [Architecture documentation](docs/ARCHITECTURE.md).

## Installation

### Prerequisites

You need:

- Terraform 1.5+
- AWS CLI v2
- Git
- AWS credentials with permission to deploy the Terraform resources

Python is only required if you want to run the test suite or develop the project locally.

### 1. Clone the repository

```bash
git clone https://github.com/lamvl830/aws-cost-waste-detector.git
cd aws-cost-waste-detector
```

### 2. Verify AWS authentication

Before deploying, confirm which AWS account your credentials point to:

```bash
aws sts get-caller-identity
```

The returned account should be the AWS account where you want the detector installed.

If you use a named AWS CLI profile, configure that profile through your normal AWS CLI credential workflow before running Terraform.

### 3. Create your deployment configuration

Move into the Terraform directory:

```bash
cd infrastructure
```

Copy the example configuration.

PowerShell:

```powershell
Copy-Item terraform.tfvars.example terraform.tfvars
```

macOS/Linux:

```bash
cp terraform.tfvars.example terraform.tfvars
```

Edit `terraform.tfvars` for your AWS account and preferences.

Example:

```hcl
# Region where the detector infrastructure is deployed.
aws_region = "us-east-1"

# Regions whose AWS resources should be scanned.
scan_regions = [
  "us-east-1",
  "us-east-2",
]

environment = "prod"
project_name = "aws-cost-waste-detector"
findings_table_name = "WasteFindings"
scan_schedule = "rate(1 day)"
finding_grace_period_days = 7
alert_email = "you@example.com"
report_retention_days = 30
lambda_timeout_seconds = 180

ec2_idle_lookback_days = 7
ec2_idle_average_cpu_threshold_percent = 5
ec2_idle_maximum_cpu_threshold_percent = 20
ec2_idle_network_in_threshold_mib = 100
ec2_idle_network_out_threshold_mib = 100
ec2_idle_minimum_metric_coverage = 0.80

dynamodb_point_in_time_recovery_enabled = true
dynamodb_deletion_protection_enabled = false
```

`terraform.tfvars` is intentionally ignored by Git so deployment-specific values such as email addresses are not committed to the repository.

`EC2_OVERSIZED` currently uses the same `ec2_idle_lookback_days` observation window and its own right-sizing threshold defaults in Python; no additional `ec2_oversized_*` Terraform variables are available yet.

### 4. Initialize Terraform

```bash
terraform init
```

### 5. Validate and review the deployment

```bash
terraform validate
terraform plan
```

Review the Terraform plan before continuing.

### 6. Deploy

```bash
terraform apply
```

Review the plan again and confirm the deployment when prompted.

After deployment, Terraform displays useful outputs including:

- AWS deployment region
- Scan regions
- Lambda function name
- Lambda ARN
- DynamoDB table name
- SNS topic ARN
- EventBridge Scheduler name
- CloudWatch log group
- S3 report bucket name

You can display them again with:

```bash
terraform output
```

### 7. Confirm the SNS subscription

If `alert_email` is configured, Amazon SNS sends a subscription confirmation email.

Open that email and confirm the subscription.

Notifications are not delivered until the subscription is confirmed.

For a more detailed walkthrough, see the [Installation Guide](docs/INSTALL.md).

## Quick Start

After deployment, the detector runs automatically according to `scan_schedule`.

You can also run it manually at any time.

### PowerShell

From the `infrastructure` directory, retrieve the deployed Lambda name and AWS deployment region:

```powershell
$FUNCTION_NAME = terraform output -raw lambda_function_name
$REGION = terraform output -raw aws_region
```

Invoke the detector:

```powershell
aws lambda invoke `
  --function-name $FUNCTION_NAME `
  --payload '{}' `
  --cli-binary-format raw-in-base64-out `
  --region $REGION `
  --no-cli-pager `
  lambda-response.json
```

View the response:

```powershell
Get-Content lambda-response.json
```

Open the generated HTML report directly in your default browser:

```powershell
$response = Get-Content lambda-response.json | ConvertFrom-Json
Start-Process $response.report.url
```

### macOS / Linux

Retrieve the deployed Lambda name and AWS deployment region:

```bash
FUNCTION_NAME=$(terraform output -raw lambda_function_name)
REGION=$(terraform output -raw aws_region)
```

Invoke the detector:

```bash
aws lambda invoke \
  --function-name "$FUNCTION_NAME" \
  --payload '{}' \
  --cli-binary-format raw-in-base64-out \
  --region "$REGION" \
  lambda-response.json
```

View the response:

```bash
cat lambda-response.json
```

A successful multi-region invocation returns information similar to:

```json
{
  "account_id": "123456789012",
  "region": "us-east-1",
  "scan_regions": [
    "us-east-1",
    "us-east-2"
  ],
  "total_findings": 0,
  "resolved_findings": 0,
  "notifications_sent": 0,
  "report_notification_message_id": null,
  "report": {
    "bucket": "example-report-bucket",
    "key": "reports/123456789012/multi-region/cost-waste-report-example.html",
    "url": "https://example-presigned-url"
  },
  "summary": {
    "total_findings": 0,
    "total_monthly_savings": 0,
    "total_annual_savings": 0,
    "top_opportunities": []
  }
}
```

The top-level `region` identifies the detector's deployment region. `scan_regions` identifies the AWS regions whose supported resources were scanned.

The detector will:

1. Scan supported AWS resources in each configured scan region.
2. Read and reuse CloudWatch utilization metrics for EC2 idle and right-sizing checks.
3. Estimate potential savings.
4. Store or update findings in DynamoDB.
5. Reconcile findings that disappeared since the previous scan.
6. Rank current findings.
7. Send eligible notifications.
8. Generate one private consolidated HTML report in S3.

After deployment, no long-running local process is required. The detector runs inside your AWS account through AWS Lambda and EventBridge Scheduler.

## Viewing Reports

Every scan generates a private HTML report in the detector's S3 bucket.

Single-region reports use a region-specific S3 path.

Multi-region reports are stored under a consolidated path similar to:

```text
reports/<account-id>/multi-region/
```

When findings exist, the SNS summary notification includes a temporary presigned URL to the report.

You can find the report bucket with:

```bash
terraform output -raw report_bucket_name
```

Reports are private and are not publicly accessible.

By default, generated reports are retained for 30 days. This can be changed using:

```hcl
report_retention_days = 30
```

Presigned report links are temporary. Treat them as temporary credentials and do not publish or commit them.

## Configuration

Common configuration options include:

```hcl
aws_region = "us-east-1"
scan_regions = [
  "us-east-1",
  "us-east-2",
]

environment = "prod"
project_name = "aws-cost-waste-detector"
findings_table_name = "WasteFindings"
scan_schedule = "rate(1 day)"
finding_grace_period_days = 7
alert_email = "you@example.com"
report_retention_days = 30
lambda_timeout_seconds = 180

ec2_idle_lookback_days = 7
ec2_idle_average_cpu_threshold_percent = 5
ec2_idle_maximum_cpu_threshold_percent = 20
ec2_idle_network_in_threshold_mib = 100
ec2_idle_network_out_threshold_mib = 100
ec2_idle_minimum_metric_coverage = 0.80

dynamodb_point_in_time_recovery_enabled = true
dynamodb_deletion_protection_enabled = false
```

See:

```text
infrastructure/terraform.tfvars.example
```

for all supported configuration values. Right-sizing CPU, network, and coverage thresholds are currently code defaults, not `terraform.tfvars` options.

## Automatic Scans

By default, the detector runs once per day:

```hcl
scan_schedule = "rate(1 day)"
```

Amazon EventBridge Scheduler invokes the detector Lambda automatically.

The schedule can be changed through `terraform.tfvars`.

## Multi-Region Scanning

The detector infrastructure is deployed into a single home region using `aws_region`.

Resources can be scanned across multiple AWS regions using `scan_regions`.

Example:

```hcl
aws_region = "us-east-1"
scan_regions = [
  "us-east-1",
  "us-east-2",
  "us-west-2",
]
```

In this configuration:

- Lambda, DynamoDB, S3, SNS, and EventBridge remain in `us-east-1`
- EBS volumes, Elastic IP addresses, and eligible EC2 instances are scanned in all three regions
- CloudWatch utilization metrics are read from the region where each EC2 instance runs and reused by both EC2 rules
- Right-sizing candidates are checked against instance-type offerings in the corresponding Availability Zone
- Finding lifecycle data is stored centrally in DynamoDB
- Findings from all regions are combined into one HTML report
- HIGH and CRITICAL finding notifications identify the originating region

If `scan_regions` is omitted, the detector scans only `aws_region`.

This preserves the original single-region behavior for deployments that do not configure additional scan regions.

## DynamoDB Finding History

The detector stores findings in DynamoDB using a resource/rule identity:

```text
PK = RESOURCE#{resource_arn}
SK = RULE#{rule_id}
```

This allows one AWS resource to have multiple independent cost-waste findings while preserving lifecycle history across scans.

Findings from every configured scan region are stored centrally in the DynamoDB table located in the detector's deployment region.

Finding records include region information so lifecycle reconciliation remains scoped to the region where the resource was evaluated.

Point-in-time recovery is enabled by default.

## Testing

For local development, Python 3.11 or newer is required.

Create and activate a virtual environment, then install the project with development dependencies.

PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest
```

macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
pytest
```

The project also runs its test suite automatically using GitHub Actions for pull requests and changes to `main`.

The v0.4.0 development branch passed **236 local automated tests** at the latest pre-deployment checkpoint. The test count may change as development continues.

## Project Structure

```text
aws-cost-waste-detector/
├── docs/            # Architecture, installation, and security docs
├── infrastructure/  # Terraform deployment
├── src/             # Detector application code
├── tests/           # Automated tests
├── pyproject.toml
└── README.md
```

## Current Scope

The detector currently supports:

```text
1 AWS account per deployment
Multiple AWS regions per deployment

Waste detectors:
- Unattached EBS volumes
- Unused Elastic IP addresses
- Idle On-Demand EC2 instances
- Potentially oversized On-Demand EC2 instances (`EC2_OVERSIZED`, v0.4.0 development)
```

The detector's infrastructure remains centralized in one deployment region while supported AWS resources can be evaluated across all configured scan regions.

## Version History

- **v0.4.0 — Deployed to development:** Added advisory EC2 right-sizing detection, shared CloudWatch metrics, same-family candidate selection, Availability Zone validation, pricing comparisons, conservative DynamoDB reconciliation, and HTML reporting. Passed 236 automated tests and initial AWS smoke testing. GitHub release pending.
- **v0.3.0 — Released:** Idle EC2 detection, multi-region scans, AWS pricing-based estimates, private HTML reporting, and persistent finding history.

## Roadmap

Potential future additions include:

- AWS Organizations / multi-account support
- Additional waste detectors
- Expanded EC2 right-sizing compatibility checks and optional memory telemetry
- RDS optimization
- Snapshot cleanup opportunities
- NAT Gateway analysis
- Load balancer analysis
- Centralized dashboard
- REST API
- Historical savings trends
- Automated remediation workflows
- Hosted SaaS deployment option

## Uninstall

From the `infrastructure` directory:

```bash
terraform destroy
```

Review the Terraform destruction plan before confirming.

If DynamoDB deletion protection was enabled:

```hcl
dynamodb_deletion_protection_enabled = true
```

set it back to:

```hcl
dynamodb_deletion_protection_enabled = false
```

apply that change first, and then run `terraform destroy`.

## Documentation

Additional documentation:

- [Installation Guide](docs/INSTALL.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Security Model](docs/SECURITY.md)

## Disclaimer

AWS Cost Waste Detector provides cost optimization recommendations and estimated savings.

Actual AWS billing may differ from the estimates shown by the detector.

The detector does not automatically modify or delete customer resources. EC2 right-sizing recommendations are advisory and require workload-specific validation before any changes.

Always review a finding before taking remediation action.
