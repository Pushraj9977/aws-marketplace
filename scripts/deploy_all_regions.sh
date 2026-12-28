#!/bin/bash
# =============================================================================
# deploy_all_regions.sh — Multi-region bootstrap & SAM deployment runner
#
# Default 6 target regions (from deployment sheet):
#   eu-central-1  Europe (Frankfurt)
#   eu-west-1     Europe (Ireland)
#   us-west-2     US West (Oregon)
#   us-east-1     US East (N. Virginia)
#   ap-southeast-1 Asia Pacific (Singapore)
#   ap-southeast-2 Asia Pacific (Sydney)
#
# Usage:
#   AWS_PROFILE=accountA ./scripts/deploy_all_regions.sh            # runs all 6 target regions
#   AWS_PROFILE=accountA ./scripts/deploy_all_regions.sh us-east-1  # runs specific region(s)
#   AWS_PROFILE=accountA ./scripts/deploy_all_regions.sh --all      # runs all 20 Amplify regions
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

TARGET_6_REGIONS=(
  eu-central-1
  eu-west-1
  us-west-2
  us-east-1
  ap-southeast-1
  ap-southeast-2
)

ALL_AMPLIFY_REGIONS=(
  us-east-1 us-east-2 us-west-1 us-west-2
  ap-east-1 ap-south-1 ap-northeast-3 ap-northeast-2 ap-southeast-1 ap-southeast-2 ap-northeast-1
  ca-central-1
  eu-central-1 eu-west-1 eu-west-2 eu-south-1 eu-west-3 eu-north-1
  me-south-1
  sa-east-1
)

if [ "${1:-}" = "--all" ]; then
  REGIONS=("${ALL_AMPLIFY_REGIONS[@]}")
elif [ "$#" -gt 0 ]; then
  REGIONS=("$@")
else
  REGIONS=("${TARGET_6_REGIONS[@]}")
fi

# A function, not "declare -A": macOS ships bash 3.2, which has no associative arrays.
stack_name() {
  case "$1" in
    eu-central-1) echo "ACTTest" ;;
    eu-west-1)    echo "catalyst-cloning-platform-ireland" ;;
    *)            echo "ACTTest-$1" ;;
  esac
}

for REGION in "${REGIONS[@]}"; do
  STACK_NAME="$(stack_name "$REGION")"
  echo ""
  echo ">>> Processing region: $REGION (stack: $STACK_NAME) <<<"
  "$SCRIPT_DIR/bootstrap_region.sh" "$REGION" "$STACK_NAME" "eu-central-1"
done

echo ""
echo "============================================================"
echo " Marketplace Register Endpoints Summary"
echo "============================================================"
ENDPOINTS=()
for REGION in "${REGIONS[@]}"; do
  STACK_NAME="$(stack_name "$REGION")"
  EP=$(aws cloudformation describe-stacks --stack-name "$STACK_NAME" --region "$REGION" \
    --query "Stacks[0].Outputs[?OutputKey=='MarketplaceRegisterEndpoint'].OutputValue | [0]" \
    --output text 2>/dev/null || echo "N/A")
  echo "  $REGION ($STACK_NAME): $EP"
  case "$EP" in https://*) ENDPOINTS+=("$REGION=$EP") ;; esac
done
if [ "${#ENDPOINTS[@]}" -gt 0 ]; then
  python3 "$SCRIPT_DIR/update_landing_regions.py" "${ENDPOINTS[@]}"
fi
echo "============================================================"
