#!/usr/bin/env bash
# Run from a trusted workstation or an environment-scoped deployment runner.
set -euo pipefail

if [[ $# -lt 3 || $# -gt 4 ]]; then
  echo "Usage: $0 staging|production API@sha256:DIGEST DASHBOARD@sha256:DIGEST [--bootstrap]" >&2
  exit 2
fi
target=$1
api=$2
dashboard=$3
[[ "$target" == staging || "$target" == production ]] || exit 2
[[ $# -eq 3 || "$4" == --bootstrap ]] || exit 2
digest_image='^[a-z0-9.-]+(:[0-9]+)?(/[a-z0-9][a-z0-9._-]*)+@sha256:[0-9a-f]{64}$'
for ref in "$api" "$dashboard"; do
  [[ "$ref" =~ $digest_image ]] || { echo "An immutable registry image digest is required" >&2; exit 2; }
done

root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp -R "$root/deploy/k8s" "$tmp/k8s"
overlay="$tmp/k8s/overlays/$target"
cat >> "$overlay/kustomization.yaml" <<IMAGES
images:
  - name: modelguardian-api
    newName: ${api%@*}
    digest: ${api#*@}
  - name: modelguardian-dashboard
    newName: ${dashboard%@*}
    digest: ${dashboard#*@}
IMAGES

ns="modelguardian-$target"
kubectl kustomize "$overlay" > "$tmp/release.yaml"
kubectl -n "$ns" apply --dry-run=server -f "$tmp/release.yaml" >/dev/null
kubectl -n "$ns" apply -f "$tmp/release.yaml"

if [[ ${4:-} == --bootstrap ]]; then
  # Derive mounts, credentials and immutable image from the installed API. The bootstrap Job only needs backend credentials.
  job=$(kubectl -n "$ns" get deployment api -o json | jq '{
      apiVersion: "batch/v1", kind: "Job", metadata: {generateName: "initial-model-"},
      spec: {backoffLimit: 1, activeDeadlineSeconds: 600, ttlSecondsAfterFinished: 86400,
             template: .spec.template}
    } | .spec.template.metadata.labels = {"app":"modelguardian-bootstrap"}
      | del(.spec.template.metadata.annotations, .spec.template.spec.topologySpreadConstraints)
      | del(.spec.template.spec.containers[0] | .ports, .startupProbe, .livenessProbe, .readinessProbe)
      | .spec.template.spec.containers[0].envFrom |= map(select(.secretRef.name != "modelguardian-access"))
      | .spec.template.spec.restartPolicy = "Never"
      | .spec.template.spec.containers[0].command = ["python", "-m", "guardian.worker", "bootstrap"]' |
    kubectl -n "$ns" create -f - -o name)
  kubectl -n "$ns" wait "$job" --for=condition=complete --timeout=610s
fi
for app in api dashboard worker; do
  kubectl -n "$ns" rollout status "deployment/$app" --timeout=600s
done
kubectl -n "$ns" get deployments -o 'custom-columns=NAME:.metadata.name,IMAGE:.spec.template.spec.containers[0].image,AVAILABLE:.status.availableReplicas'
