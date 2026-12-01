#!/usr/bin/env bash
# Disposable cluster drill. No kubectl command uses the workstation's kubeconfig.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
name="guardian-drill-$$"
export KUBECONFIG="$work/kubeconfig"
cluster_created=false
cleanup() {
  if [[ "$cluster_created" == true ]]; then kind delete cluster --name "$name"; fi
  rm -rf "$work"
}
trap cleanup EXIT

# Reuse the Compose-built image when available.
source_image=${API_IMAGE:-modelguardian-backend:local}
if ! docker image inspect "$source_image" >/dev/null 2>&1; then
  docker build -t "$source_image" "$root"
fi
kind create cluster --name "$name" --kubeconfig "$KUBECONFIG" --wait 180s
cluster_created=true
docker tag "$source_image" "modelguardian-api:drill-$$"
kind load docker-image "modelguardian-api:drill-$$" --name "$name"

kubectl create namespace drill
kubectl -n drill create deployment db --image=postgres:16.10-alpine
kubectl -n drill set env deploy/db POSTGRES_DB=guardian POSTGRES_PASSWORD=disposable-drill
kubectl -n drill expose deploy/db --port=5432
kubectl -n drill rollout status deploy/db --timeout=180s
kubectl -n drill create secret generic modelguardian-backend \
  --from-literal=DATABASE_URL=postgresql://postgres:disposable-drill@db:5432/guardian
kubectl -n drill create secret generic modelguardian-access \
  --from-literal=AUTOMATION_TOKEN=drill-automation-isolated-namespace \
  --from-literal=OPERATOR_TOKEN=drill-operator-isolated-namespace

# The drill exercises the same API pod, serving probes and rolling-update strategy.
cp "$root/deploy/k8s/base/api.yaml" "$work/"
cat > "$work/kustomization.yaml" <<YAML
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: drill
resources: [api.yaml]
configMapGenerator:
  - name: modelguardian-settings
    literals: [BOOTSTRAP_MODEL=1, HOME=/tmp, ARTIFACT_DIR=/var/lib/modelguardian]
images:
  - name: modelguardian-api
    newTag: drill-$$
YAML
kubectl apply -k "$work"
kubectl -n drill expose deploy/api --port=8000 --target-port=8000
kubectl -n drill rollout status deploy/api --timeout=300s
check_serving() {
  kubectl -n drill exec deploy/db -- wget -qO - -T 5 http://api:8000/readyz >/dev/null
}
check_serving

started=$SECONDS
kubectl -n drill patch deploy/api --type=json -p='[
  {"op":"replace","path":"/spec/progressDeadlineSeconds","value":35},
  {"op":"replace","path":"/spec/template/spec/containers/0/readinessProbe/httpGet/path","value":"/drill-unready"}
]'
if kubectl -n drill rollout status deploy/api --timeout=120s; then
  echo "Unready release unexpectedly completed" >&2; exit 1
fi
kubectl -n drill get deploy/api -o json | jq -e '
  .status.availableReplicas >= 1 and any(.status.conditions[];
  .type == "Progressing" and .reason == "ProgressDeadlineExceeded")' >/dev/null
check_serving
detected=$SECONDS
kubectl -n drill rollout undo deploy/api
kubectl -n drill rollout status deploy/api --timeout=180s
check_serving
jq -n --argjson detect "$((detected-started))" --argjson recover "$((SECONDS-started))" \
  '{scenario:"failed_kubernetes_readiness",healthy_release_reachable:true,rollback_succeeded:true,
    detection_seconds:$detect,recovery_seconds:$recover}'
