#!/bin/bash
set -e

if [[ ! "$CURRENT_VERSION" =~ ^[1-9][0-9]*\.(0|[1-9][0-9]*)$ ]]; then
  echo "::error::current-version must be a Kubernetes minor version like 1.35, got '${CURRENT_VERSION//$'\n'/\\n}'"
  exit 1
fi

# EKS upgrades one minor at a time, so later minors are never returned.
next_version="${CURRENT_VERSION%%.*}.$((${CURRENT_VERSION#*.} + 1))"

versions=$(aws eks describe-cluster-versions --cluster-versions "$CURRENT_VERSION" "$next_version" --output json)

if ! jq -e '.clusterVersions | type == "array"' > /dev/null <<< "$versions"; then
  echo "::error::Unexpected describe-cluster-versions response: $versions"
  exit 1
fi

offered=$(jq -r --arg v "$next_version" 'any(.clusterVersions[]; .clusterVersion == $v)' <<< "$versions")
if [ "$offered" != "true" ]; then
  echo "EKS $next_version is not offered yet"
  next_version=""
fi

end_of_support=$(jq -r --arg v "$CURRENT_VERSION" \
  'first(.clusterVersions[] | select(.clusterVersion == $v) | .endOfStandardSupportDate // empty) // ""' <<< "$versions")
end_of_support="${end_of_support:0:10}"
if [[ ! "$end_of_support" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}$ ]]; then
  echo "::warning::No end of standard support date found for EKS $CURRENT_VERSION"
  end_of_support=""
fi

echo "Current EKS $CURRENT_VERSION (end of standard support: ${end_of_support:-unknown}), next minor: ${next_version:-none}"
{
  echo "next-version=$next_version"
  echo "current-end-of-standard-support=$end_of_support"
} >> "$GITHUB_OUTPUT"
