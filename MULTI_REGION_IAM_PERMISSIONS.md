# Multi-Region IAM Permissions & Role Requirements

When onboarding a new AWS region for `aws-marketplace-soft-launch`, ensure the following IAM permissions are configured in account `215116348101`.

---

## 1. Lambda Execution Role (`demo-lambda-role` / per-region Lambda Role)
All 7 cloned application Lambdas (`staffApi`, `backendApi`, `engageapi`, `bhaSession`, `webhook`, `firebaseTrigger`, `membershipScheduler`) assume this execution role.

### Required Attached Managed Policies
| Policy Name | ARN | Purpose |
| :--- | :--- | :--- |
| `AWSLambdaBasicExecutionRole` | `arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole` | CloudWatch Logs |
| `AmazonDynamoDBFullAccess` | `arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess` | DynamoDB read/write |
| `SecretsManagerReadWrite` | `arn:aws:iam::aws:policy/SecretsManagerReadWrite` | Read `HealthyLivingProd/catalyst/KeyJune2025` & tenant secrets |
| `AmazonCognitoPowerUser` | `arn:aws:iam::aws:policy/AmazonCognitoPowerUser` | `AdminCreateUser`, `AdminDeleteUser`, `ListUsers` (Add Member / Add Staff) |
| `AmazonS3FullAccess` | `arn:aws:iam::aws:policy/AmazonS3FullAccess` | Report & media uploads (`healthy-aging-buckets-test-*`) |
| `AWSStepFunctionsFullAccess` | `arn:aws:iam::aws:policy/AWSStepFunctionsFullAccess` | `bhaSession` starting `save-bha-result` |
| `AmazonSESFullAccess` | `arn:aws:iam::aws:policy/AmazonSESFullAccess` | Sending transactional emails |

*(Plus `scheduler:CreateSchedule` / `UpdateSchedule` / `DeleteSchedule` if EventBridge Scheduler is used by `staffApi`.)*

---

## 2. `CodeAssistant-Test` Regional Allow-List (`RegionControl_ACTDevelopers`)
The application Lambdas read `CodeAssistant-Test` credentials from `HealthyLivingProd/catalyst/KeyJune2025` (`me-central-1`) to access DynamoDB/S3.

The policy `arn:aws:iam::215116348101:policy/RegionControl_ACTDevelopers` has an explicit `Deny` for any region not listed in `aws:RequestedRegion`. Every new target region **must** be added to that list:
```json
"Condition": {
  "StringNotEquals": {
    "aws:RequestedRegion": [
      "me-central-1",
      "me-south-1",
      "us-east-1",
      "eu-central-1",
      "eu-west-1"
    ]
  }
}
```

---

## 3. SES Identity & Sandbox Mode per Region
- Verify the sender identity (`act1@alliancecaretech.com`) in SES in each target region (`bootstrap_region.sh` checks and triggers verification).
- Request **SES Production Access** in each new region so Cognito and welcome emails can be sent to unverified customer email addresses.
