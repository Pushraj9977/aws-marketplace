#!/bin/bash
# =============================================================================
# bootstrap_region.sh — Idempotent multi-region setup & SAM deployment script
#
# Prepares ANY AWS Amplify-supported region for automated tenant cloning and
# deploys/updates the SAM cloning stack.
#
# Usage:
#   AWS_PROFILE=accountA ./scripts/bootstrap_region.sh <target-region> [stack-name] [source-region]
#
# Examples:
#   AWS_PROFILE=accountA ./scripts/bootstrap_region.sh eu-west-1 catalyst-cloning-platform-ireland
#   AWS_PROFILE=accountA ./scripts/bootstrap_region.sh us-east-1 ACTTest-us-east-1
#
# Optional environment variables:
#   TEST_TOKEN_SECRET  16-64 letters/digits. Enables test-<secret>-<run id> signups on
#                      this stack. Redeploy without it to turn them off again.
#   BASE_ORG_IDS       Space-separated organization IDs whose rows are approved base data.
# =============================================================================
set -euo pipefail

TARGET_REGION="${1:?Usage: $0 <target-region> [stack-name] [source-region]}"
STACK_NAME="${2:-ACTTest-${TARGET_REGION}}"
SOURCE_REGION="${3:-eu-central-1}"
SES_FROM_EMAIL="${SES_FROM_EMAIL:-act1@alliancecaretech.com}"

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
# May not exist on this machine. Step 3 then copies the bundle from the source region.
ASSESS_BUILD_DIR="$REPO_ROOT/../Catalyst-HealthyAging-Assess-test/build"
TEST_TOKEN_SECRET="${TEST_TOKEN_SECRET:-disabled}"

ACCOUNT_ID=$(aws sts get-caller-identity --query "Account" --output text)
echo "============================================================"
echo " Bootstrapping region : $TARGET_REGION"
echo " Account              : $ACCOUNT_ID"
echo " Stack Name           : $STACK_NAME"
echo " Source Region        : $SOURCE_REGION"
echo "============================================================"

# 1. Pre-flight: Verify Amplify Hosting is supported in TARGET_REGION
echo "[1/8] Checking AWS Amplify Hosting availability in $TARGET_REGION..."
if ! aws amplify list-apps --region "$TARGET_REGION" >/dev/null 2>&1; then
  echo "[ERROR] AWS Amplify Hosting is not available or accessible in $TARGET_REGION."
  exit 1
fi
echo "  OK: Amplify Hosting is available."

# 2. Check SES sender identity & Production Access in TARGET_REGION
echo "[2/8] Checking SES identity ($SES_FROM_EMAIL) in $TARGET_REGION..."
SES_STATUS=$(aws ses get-identity-verification-attributes \
  --identities "$SES_FROM_EMAIL" \
  --region "$TARGET_REGION" \
  --query "VerificationAttributes.\"$SES_FROM_EMAIL\".VerificationStatus" \
  --output text 2>/dev/null || echo "None")
if [ "$SES_STATUS" != "Success" ]; then
  echo "  [WARN] SES identity '$SES_FROM_EMAIL' status in $TARGET_REGION is '$SES_STATUS'."
  echo "         Sending verification email..."
  aws ses verify-email-identity --email-address "$SES_FROM_EMAIL" --region "$TARGET_REGION" || true
else
  echo "  OK: SES identity verified."
fi
SES_PROD=$(aws sesv2 get-account --region "$TARGET_REGION" --query "ProductionAccessEnabled" --output text 2>/dev/null || echo "false")
if [ "$SES_PROD" != "True" ] && [ "$SES_PROD" != "true" ]; then
  echo "  [WARN] SES in $TARGET_REGION is in SANDBOX mode (ProductionAccessEnabled=$SES_PROD)."
  echo "         Request SES Production Access in AWS Console before onboarding external users."
fi

# 3. Ensure Assess base-assets S3 bucket exists and has latest build/
if aws s3api head-bucket --bucket "catalyst-assess-base-assets-${TARGET_REGION}" 2>/dev/null; then
  BASE_BUCKET="catalyst-assess-base-assets-${TARGET_REGION}"
else
  BASE_BUCKET="catalyst-assess-base-assets-${TARGET_REGION}-${ACCOUNT_ID}"
  if ! aws s3api head-bucket --bucket "$BASE_BUCKET" 2>/dev/null; then
    if [ "$TARGET_REGION" = "us-east-1" ]; then
      aws s3 mb "s3://$BASE_BUCKET" --region "$TARGET_REGION"
    else
      aws s3api create-bucket --bucket "$BASE_BUCKET" --region "$TARGET_REGION" \
        --create-bucket-configuration LocationConstraint="$TARGET_REGION" >/dev/null
    fi
  fi
fi
echo "[3/8] Syncing Assess base assets to s3://$BASE_BUCKET/..."
if [ -d "$ASSESS_BUILD_DIR" ] && [ -f "$ASSESS_BUILD_DIR/index.html" ]; then
  aws s3 sync "$ASSESS_BUILD_DIR/" "s3://$BASE_BUCKET/" \
    --region "$TARGET_REGION" \
    --delete \
    --cache-control "public,max-age=31536000,immutable" \
    --exclude "*.html" \
    --exclude "config.js"
  aws s3 cp "$ASSESS_BUILD_DIR/index.html" "s3://$BASE_BUCKET/index.html" \
    --region "$TARGET_REGION" \
    --cache-control "no-cache,no-store,must-revalidate" \
    --content-type "text/html"
  echo "  OK: Synced local Assess build/ to s3://$BASE_BUCKET/."
elif [ "$TARGET_REGION" = "$SOURCE_REGION" ]; then
  echo "  [WARN] No local Assess build/ found. Keeping the existing base assets."
else
  echo "  No local Assess build/ found. Copying base assets from $SOURCE_REGION..."
  aws s3 sync "s3://catalyst-assess-base-assets-${SOURCE_REGION}/" "s3://$BASE_BUCKET/" \
    --source-region "$SOURCE_REGION" --region "$TARGET_REGION"
fi

# 4. Ensure Media S3 bucket (-an namespace) + CORS + Public Read + SSM CDN URL
MEDIA_BUCKET="healthy-aging-buckets-test-${ACCOUNT_ID}-${TARGET_REGION}-an"
echo "[4/8] Checking Media S3 bucket ($MEDIA_BUCKET) and SSM CDN parameter..."
if ! aws s3api head-bucket --bucket "$MEDIA_BUCKET" 2>/dev/null; then
  eval "$(aws configure export-credentials --format env 2>/dev/null || true)"
  LOC_XML=""
  if [ "$TARGET_REGION" != "us-east-1" ]; then
    LOC_XML="<CreateBucketConfiguration xmlns=\"http://s3.amazonaws.com/doc/2006-03-01/\"><LocationConstraint>${TARGET_REGION}</LocationConstraint></CreateBucketConfiguration>"
  fi
  curl -sf -X PUT "https://${MEDIA_BUCKET}.s3.${TARGET_REGION}.amazonaws.com/" \
    --aws-sigv4 "aws:amz:${TARGET_REGION}:s3" \
    --user "${AWS_ACCESS_KEY_ID}:${AWS_SECRET_ACCESS_KEY}" \
    -H "x-amz-bucket-namespace: account-regional" \
    -H "Content-Type: application/xml" \
    -d "$LOC_XML" >/dev/null
fi
aws s3api put-public-access-block --bucket "$MEDIA_BUCKET" --region "$TARGET_REGION" \
  --public-access-block-configuration "BlockPublicAcls=false,IgnorePublicAcls=false,BlockPublicPolicy=false,RestrictPublicBuckets=false"
aws s3api put-bucket-policy --bucket "$MEDIA_BUCKET" --region "$TARGET_REGION" \
  --policy "{\"Version\":\"2012-10-17\",\"Statement\":[{\"Sid\":\"PublicReadGetObject\",\"Effect\":\"Allow\",\"Principal\":\"*\",\"Action\":\"s3:GetObject\",\"Resource\":\"arn:aws:s3:::${MEDIA_BUCKET}/*\"}]}"
aws s3api put-bucket-cors --bucket "$MEDIA_BUCKET" --region "$TARGET_REGION" \
  --cors-configuration '{"CORSRules":[{"AllowedHeaders":["*"],"AllowedMethods":["GET","PUT","POST","DELETE","HEAD"],"AllowedOrigins":["*"],"ExposeHeaders":["ETag"],"MaxAgeSeconds":3000}]}'

CDN_URL=$(aws ssm get-parameter --name "/catalyst/media-cloudfront-url" --region "$TARGET_REGION" --query "Parameter.Value" --output text 2>/dev/null || echo "")
if [ -z "$CDN_URL" ]; then
  EXISTING_CF=$(aws cloudfront list-distributions \
    --query "DistributionList.Items[?Origins.Items[?contains(DomainName, '${MEDIA_BUCKET}')]].DomainName | [0]" \
    --output text 2>/dev/null || echo "None")
  if [ -n "$EXISTING_CF" ] && [ "$EXISTING_CF" != "None" ]; then
    CDN_URL="https://${EXISTING_CF}"
  else
    echo "  Creating CloudFront distribution for $MEDIA_BUCKET..."
    CALLER_REF="media-${TARGET_REGION}-$(date +%s)"
    CF_DOMAIN=$(aws cloudfront create-distribution \
      --distribution-config "{
        \"CallerReference\": \"${CALLER_REF}\",
        \"Comment\": \"Catalyst Media CDN (${TARGET_REGION})\",
        \"Enabled\": true,
        \"Origins\": {
          \"Quantity\": 1,
          \"Items\": [{
            \"Id\": \"S3-${MEDIA_BUCKET}\",
            \"DomainName\": \"${MEDIA_BUCKET}.s3.${TARGET_REGION}.amazonaws.com\",
            \"S3OriginConfig\": {\"OriginAccessIdentity\": \"\"}
          }]
        },
        \"DefaultCacheBehavior\": {
          \"TargetOriginId\": \"S3-${MEDIA_BUCKET}\",
          \"ViewerProtocolPolicy\": \"redirect-to-https\",
          \"AllowedMethods\": {\"Quantity\": 2, \"Items\": [\"GET\", \"HEAD\"], \"CachedMethods\": {\"Quantity\": 2, \"Items\": [\"GET\", \"HEAD\"]}},
          \"CachePolicyId\": \"658327ea-f89d-4fab-a63d-7e88639e58f6\",
          \"Compress\": true
        },
        \"PriceClass\": \"PriceClass_100\"
      }" \
      --query "Distribution.DomainName" --output text)
    CDN_URL="https://${CF_DOMAIN}"
  fi
  aws ssm put-parameter \
    --name "/catalyst/media-cloudfront-url" \
    --value "$CDN_URL" \
    --type "String" \
    --overwrite \
    --region "$TARGET_REGION" >/dev/null
fi
echo "  OK: Media CDN URL = $CDN_URL"

# 5. Replicate base tables, Lambdas, Secrets, and IAM role if TARGET_REGION is new
echo "[5/8] Ensuring base DynamoDB tables, Lambdas, Secrets & IAM in $TARGET_REGION..."
if [ "$TARGET_REGION" != "$SOURCE_REGION" ]; then
  # The marker makes a rerun resume full replication if an earlier run failed part way.
  REPL_PARAM="/catalyst/replication-status"
  REPL_STATUS=$(aws ssm get-parameter --name "$REPL_PARAM" --region "$TARGET_REGION" --query "Parameter.Value" --output text 2>/dev/null || echo "")
  if [ "$REPL_STATUS" = "in-progress" ] || \
     ! aws dynamodb describe-table --table-name "CatEncounter_Users_Table" --region "$TARGET_REGION" >/dev/null 2>&1; then
    echo "  New or incomplete region: running full replication..."
    aws ssm put-parameter --name "$REPL_PARAM" --value "in-progress" --type String --overwrite --region "$TARGET_REGION" >/dev/null
    REPL_ARGS=(--source "$SOURCE_REGION" --target "$TARGET_REGION")
    for ORG in ${BASE_ORG_IDS:-}; do
      REPL_ARGS+=(--base-org "$ORG")
    done
    python3 "$SCRIPT_DIR/replicate_all_resources.py" "${REPL_ARGS[@]}"
    aws ssm put-parameter --name "$REPL_PARAM" --value "complete" --type String --overwrite --region "$TARGET_REGION" >/dev/null
  else
    echo "  Existing region: adding any missing base Lambdas..."
    python3 "$SCRIPT_DIR/replicate_all_resources.py" --source "$SOURCE_REGION" --target "$TARGET_REGION" --only lambdas
  fi
fi

# Ensure the base AppSync API is tagged. Stops if it is missing or ambiguous.
python3 "$SCRIPT_DIR/tag_base_appsync_api.py" --source "$SOURCE_REGION" --target "$TARGET_REGION"

# Ensure cloning-platform/github-token exists in TARGET_REGION
if ! aws secretsmanager describe-secret --secret-id "cloning-platform/github-token" --region "$TARGET_REGION" >/dev/null 2>&1; then
  GH_TOKEN=$(aws secretsmanager get-secret-value --secret-id "cloning-platform/github-token" --region "$SOURCE_REGION" --query "SecretString" --output text 2>/dev/null || echo "")
  if [ -n "$GH_TOKEN" ]; then
    aws secretsmanager create-secret --name "cloning-platform/github-token" --secret-string "$GH_TOKEN" --region "$TARGET_REGION" >/dev/null
    echo "  OK: Replicated cloning-platform/github-token to $TARGET_REGION."
  fi
fi

# Ensure both Lambda execution roles have all required managed policies (global IAM)
for ROLE_NAME in "demo-lambda-role" "catalysthealthyagingLambdaRole6de50b53-dev"; do
  for POLICY_ARN in \
    arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole \
    arn:aws:iam::aws:policy/AmazonDynamoDBFullAccess \
    arn:aws:iam::aws:policy/SecretsManagerReadWrite \
    arn:aws:iam::aws:policy/AmazonCognitoPowerUser \
    arn:aws:iam::aws:policy/AmazonS3FullAccess \
    arn:aws:iam::aws:policy/AWSStepFunctionsFullAccess \
    arn:aws:iam::aws:policy/AmazonSESFullAccess; do
    aws iam attach-role-policy --role-name "$ROLE_NAME" --policy-arn "$POLICY_ARN" >/dev/null 2>&1 || true
  done
done

# Ensure staffApi-dev in TARGET_REGION uses DYNAMODB_REGION || AWS_REGION instead of hardcoded eu-central-1
if aws lambda get-function --function-name "staffApi-dev" --region "$TARGET_REGION" >/dev/null 2>&1; then
  python3 - "$TARGET_REGION" << 'PYEOF'
import subprocess, sys, zipfile, os
region = sys.argv[1]
code_url = subprocess.check_output(
    ["aws", "lambda", "get-function", "--function-name", "staffApi-dev", "--region", region, "--query", "Code.Location", "--output", "text"],
    text=True
).strip()
subprocess.run(["curl", "-sL", code_url, "-o", "/tmp/staff_check.zip"], check=True)
changed = False
with zipfile.ZipFile("/tmp/staff_check.zip", "r") as zin, zipfile.ZipFile("/tmp/staff_patched.zip", "w", zipfile.ZIP_DEFLATED) as zout:
    for item in zin.infolist():
        data = zin.read(item.filename)
        if item.filename == "app.js":
            text = data.decode("utf-8")
            if 'region: "eu-central-1"' in text:
                text = text.replace('region: "eu-central-1"', 'region: process.env.DYNAMODB_REGION || process.env.AWS_REGION || "eu-central-1"')
                data = text.encode("utf-8")
                changed = True
        zout.writestr(item, data)
if changed:
    subprocess.run(["aws", "lambda", "update-function-code", "--function-name", "staffApi-dev", "--zip-file", "fileb:///tmp/staff_patched.zip", "--region", region], check=True, stdout=subprocess.DEVNULL)
    subprocess.run(["aws", "lambda", "wait", "function-updated-v2", "--function-name", "staffApi-dev", "--region", region], check=True)
    print(f"  OK: Patched staffApi-dev in {region} to use DYNAMODB_REGION.")
os.remove("/tmp/staff_check.zip")
os.remove("/tmp/staff_patched.zip")
PYEOF
fi

# Ensure critical GSIs exist on memberAssessments and CatalystEngageBHAResults
if ! aws dynamodb describe-table --table-name "memberAssessments" --region "$TARGET_REGION" --query "Table.GlobalSecondaryIndexes[?IndexName=='user_ProfileId-createdAt-index'].IndexName" --output text | grep -q "user_ProfileId-createdAt-index"; then
  aws dynamodb update-table --table-name "memberAssessments" --region "$TARGET_REGION" \
    --attribute-definitions AttributeName=user_ProfileId,AttributeType=S AttributeName=createdAt,AttributeType=S \
    --global-secondary-index-updates '[{"Create":{"IndexName":"user_ProfileId-createdAt-index","KeySchema":[{"AttributeName":"user_ProfileId","KeyType":"HASH"},{"AttributeName":"createdAt","KeyType":"RANGE"}],"Projection":{"ProjectionType":"ALL"}}}]' >/dev/null || true
fi
if ! aws dynamodb describe-table --table-name "CatalystEngageBHAResults" --region "$TARGET_REGION" --query "Table.GlobalSecondaryIndexes[?IndexName=='profileId-created_at-index'].IndexName" --output text | grep -q "profileId-created_at-index"; then
  aws dynamodb update-table --table-name "CatalystEngageBHAResults" --region "$TARGET_REGION" \
    --attribute-definitions AttributeName=profileId,AttributeType=S AttributeName=created_at,AttributeType=S \
    --global-secondary-index-updates '[{"Create":{"IndexName":"profileId-created_at-index","KeySchema":[{"AttributeName":"profileId","KeyType":"HASH"},{"AttributeName":"created_at","KeyType":"RANGE"}],"Projection":{"ProjectionType":"ALL"}}}]' >/dev/null || true
fi

# 6. Ensure save-bha-result Step Function exists in TARGET_REGION
echo "[6/8] Checking save-bha-result Step Function in $TARGET_REGION..."
BHA_SM_ARN="arn:aws:states:${TARGET_REGION}:${ACCOUNT_ID}:stateMachine:save-bha-result"
if aws stepfunctions describe-state-machine --state-machine-arn "$BHA_SM_ARN" --region "$TARGET_REGION" >/dev/null 2>&1; then
  echo "  OK: save-bha-result already exists ($BHA_SM_ARN)."
else
  echo "  Replicating save-bha-result Lambda & Step Function from $SOURCE_REGION to $TARGET_REGION..."
  SRC_SM_ARN="arn:aws:states:${SOURCE_REGION}:${ACCOUNT_ID}:stateMachine:save-bha-result"
  SRC_DEF=$(aws stepfunctions describe-state-machine --state-machine-arn "$SRC_SM_ARN" --region "$SOURCE_REGION" --query "definition" --output text)
  SRC_ROLE=$(aws stepfunctions describe-state-machine --state-machine-arn "$SRC_SM_ARN" --region "$SOURCE_REGION" --query "roleArn" --output text)

  LAMBDA_ARNS=$(echo "$SRC_DEF" | grep -oE "arn:aws:lambda:${SOURCE_REGION}:${ACCOUNT_ID}:function:[A-Za-z0-9_-]+" | sort -u || true)
  TGT_DEF="$SRC_DEF"
  for SRC_LAM_ARN in $LAMBDA_ARNS; do
    FN_NAME="${SRC_LAM_ARN##*:}"
    if ! aws lambda get-function --function-name "$FN_NAME" --region "$TARGET_REGION" >/dev/null 2>&1; then
      TMP_ZIP="/tmp/${FN_NAME}.zip"
      CODE_URL=$(aws lambda get-function --function-name "$FN_NAME" --region "$SOURCE_REGION" --query "Code.Location" --output text)
      curl -sL "$CODE_URL" -o "$TMP_ZIP"
      CFG_JSON=$(aws lambda get-function-configuration --function-name "$FN_NAME" --region "$SOURCE_REGION")
      RUNTIME=$(echo "$CFG_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['Runtime'])")
      ROLE_ARN=$(echo "$CFG_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['Role'])")
      HANDLER=$(echo "$CFG_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin)['Handler'])")
      TIMEOUT=$(echo "$CFG_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('Timeout', 30))")
      MEMORY=$(echo "$CFG_JSON" | python3 -c "import sys,json; print(json.load(sys.stdin).get('MemorySize', 128))")
      aws lambda create-function \
        --function-name "$FN_NAME" \
        --runtime "$RUNTIME" \
        --role "$ROLE_ARN" \
        --handler "$HANDLER" \
        --timeout "$TIMEOUT" \
        --memory-size "$MEMORY" \
        --zip-file "fileb://${TMP_ZIP}" \
        --region "$TARGET_REGION" >/dev/null
      aws lambda wait function-active-v2 --function-name "$FN_NAME" --region "$TARGET_REGION"
      rm -f "$TMP_ZIP"
    fi
    TGT_LAM_ARN="arn:aws:lambda:${TARGET_REGION}:${ACCOUNT_ID}:function:${FN_NAME}"
    TGT_DEF="${TGT_DEF//$SRC_LAM_ARN/$TGT_LAM_ARN}"
  done

  # Pass the execution input (incl. tenant table names from bhaSession) to the saveData task
  TGT_DEF=$(echo "$TGT_DEF" | jq -c '.States.CheckDataStatus.Parameters["input.$"]="$$.Execution.Input"')

  aws stepfunctions create-state-machine \
    --name "save-bha-result" \
    --definition "$TGT_DEF" \
    --role-arn "$SRC_ROLE" \
    --region "$TARGET_REGION" >/dev/null
  echo "  OK: Created save-bha-result in $TARGET_REGION."
fi

# 7. Ensure Catalyst-HealthyAging Amplify App exists in TARGET_REGION
echo "[7/8] Checking Amplify App in $TARGET_REGION..."
AMPLIFY_APP_ID=$(aws amplify list-apps --region "$TARGET_REGION" --query "apps[?name=='Catalyst-HealthyAging'].appId | [0]" --output text 2>/dev/null || echo "None")
if [ -z "$AMPLIFY_APP_ID" ] || [ "$AMPLIFY_APP_ID" = "None" ]; then
  echo "  Creating Catalyst-HealthyAging Amplify App in $TARGET_REGION..."
  GH_TOKEN=$(aws secretsmanager get-secret-value --secret-id "cloning-platform/github-token" --region "$TARGET_REGION" --query "SecretString" --output text 2>/dev/null || echo "")
  if [ -n "$GH_TOKEN" ]; then
    BUILD_SPEC=$(aws amplify get-app --app-id "d246slprgvqfid" --region "$SOURCE_REGION" --query "app.buildSpec" --output text)
    AMPLIFY_APP_ID=$(aws amplify create-app \
      --region "$TARGET_REGION" \
      --name "Catalyst-HealthyAging" \
      --repository "https://github.com/ACT-INTL/Catalyst-HealthyAging" \
      --platform "WEB_COMPUTE" \
      --iam-service-role-arn "arn:aws:iam::${ACCOUNT_ID}:role/amplifyconsole-backend-role" \
      --access-token "$GH_TOKEN" \
      --build-spec "$BUILD_SPEC" \
      --query "app.appId" --output text)
    echo "  OK: Created Amplify App $AMPLIFY_APP_ID in $TARGET_REGION."
  else
    echo "  [ERROR] Could not create Amplify App: cloning-platform/github-token missing."
    exit 1
  fi
fi
echo "  Amplify App ID in $TARGET_REGION: $AMPLIFY_APP_ID"

# 8. Deploy/Update SAM Cloning Stack in TARGET_REGION
echo "[8/8] Deploying SAM stack '$STACK_NAME' in $TARGET_REGION..."
if ! aws dynamodb describe-table --table-name "MarketplaceSubscribers" --region "$TARGET_REGION" >/dev/null 2>&1; then
  aws dynamodb create-table --table-name "MarketplaceSubscribers" --region "$TARGET_REGION" \
    --attribute-definitions AttributeName=regToken,AttributeType=S \
    --key-schema AttributeName=regToken,KeyType=HASH \
    --billing-mode PAY_PER_REQUEST \
    --stream-specification StreamEnabled=true,StreamViewType=NEW_AND_OLD_IMAGES >/dev/null
  aws dynamodb wait table-exists --table-name "MarketplaceSubscribers" --region "$TARGET_REGION"
fi
SUB_KEY=$(aws dynamodb describe-table --table-name "MarketplaceSubscribers" --region "$TARGET_REGION" --query "Table.KeySchema[?KeyType=='HASH'].AttributeName | [0]" --output text)
if [ "$SUB_KEY" != "regToken" ]; then
  echo "  [ERROR] MarketplaceSubscribers in $TARGET_REGION has key '$SUB_KEY', but the code writes 'regToken'."
  echo "          Signups cannot be saved. Check the table for data, then recreate it with the right key."
  exit 1
fi
STREAM_ARN=$(aws dynamodb describe-table --table-name "MarketplaceSubscribers" --region "$TARGET_REGION" --query "Table.LatestStreamArn" --output text 2>/dev/null || echo "")
if [ -z "$STREAM_ARN" ] || [ "$STREAM_ARN" = "None" ]; then
  aws dynamodb update-table \
    --table-name "MarketplaceSubscribers" \
    --stream-specification StreamEnabled=true,StreamViewType=NEW_AND_OLD_IMAGES \
    --region "$TARGET_REGION" >/dev/null || true
  sleep 3
  STREAM_ARN=$(aws dynamodb describe-table --table-name "MarketplaceSubscribers" --region "$TARGET_REGION" --query "Table.LatestStreamArn" --output text)
fi

SAM_BUCKET="catalyst-sam-artifacts-${ACCOUNT_ID}-${TARGET_REGION}"
if ! aws s3api head-bucket --bucket "$SAM_BUCKET" 2>/dev/null; then
  if [ "$TARGET_REGION" = "us-east-1" ]; then
    aws s3 mb "s3://$SAM_BUCKET" --region "$TARGET_REGION"
  else
    aws s3api create-bucket --bucket "$SAM_BUCKET" --region "$TARGET_REGION" \
      --create-bucket-configuration LocationConstraint="$TARGET_REGION" >/dev/null
  fi
fi

cd "$REPO_ROOT/cloning-platform"
sam build --use-container
sam deploy \
  --stack-name "$STACK_NAME" \
  --region "$TARGET_REGION" \
  --no-resolve-s3 \
  --s3-bucket "$SAM_BUCKET" \
  --s3-prefix "$STACK_NAME" \
  --capabilities CAPABILITY_IAM \
  --no-confirm-changeset \
  --no-fail-on-empty-changeset \
  --parameter-overrides "SubscriberTableStreamArn=\"${STREAM_ARN}\"" \
    "AmplifyAppId=\"${AMPLIFY_APP_ID}\"" "TestTokenSecret=\"${TEST_TOKEN_SECRET}\"" \
    "SesFromEmail=\"${SES_FROM_EMAIL}\""

echo "============================================================"
echo " Bootstrap & Deploy Complete for $TARGET_REGION ($STACK_NAME)"
echo "============================================================"
