# Deploy ModelGuardian

Start with the [local Compose stack](local-stack.md). The Kubernetes profiles run the API, dashboard and an HTTP worker. Provision PostgreSQL and an MLflow tracking server with durable artifact storage before deploying either profile. The same image serves every model. All API replicas read routing, model payloads and release decisions from the environment’s PostgreSQL database.

| Environment | API / dashboard / worker replicas | Exposure | Model bootstrap |
| --- | --- | --- | --- |
| Compose | 1 / optional / 1 | Loopback ports | Seeds an empty database on API startup |
| Kubernetes staging | 1 / 1 / 1 | ClusterIP | Explicit first-install Job |
| Kubernetes production | 2 / 2 / 1 | ClusterIP | Explicit first-install Job |

Kubernetes uses application-level canary routing, so a lightly loaded cluster can run both model versions without a second inference fleet. A model rollback updates the shared route. A platform release rolls the container images through staging and production. These procedures have different evidence and approval requirements.

## Prepare each namespace

1. Create `modelguardian-staging` and `modelguardian-production` in their respective target clusters. Give each a separate database, MLflow experiment backend, artifact storage and credentials. Configure encrypted database connections, backup retention and restoration checks. Provide reliable outbound access to the image registry and tracking service.
2. Create `modelguardian-backend` with `DATABASE_URL` (a psycopg PostgreSQL URL) and `MLFLOW_TRACKING_URI`. Include MLflow client credentials if required by the tracking deployment. Create `modelguardian-access` with independently generated `OPERATOR_TOKEN` and `AUTOMATION_TOKEN`. The HTTP worker reads only the automation key and receives no database credentials. Store the secrets in the cluster’s secret manager and restrict namespace write access.
3. To use real DriftSense data, mount the training and holdout CSVs read-only on the API pods and supply `DRIFTSENSE_TRAIN_CSV` and `DRIFTSENSE_TEST_CSV` via the environment overlay. Use immutable dataset revisions. The first-model Job inherits these mounts. The bundled deterministic reference workload needs no volume.
4. Add site-specific `RECOVERY_POLICY_JSON`, `MONITOR_THRESHOLDS_JSON`, internal tracing endpoints and optional Ollama/Langfuse settings through the API environment. Give all replicas the same policy. Distribute offline RAG evaluation files to all replicas under the same read-only path when using `RAG_EVALUATIONS_FILE`. Each pod’s temporary scratch space is disposable.
5. Keep both Services internal. Provide authenticated TLS ingress before sharing the dashboard or prediction API outside the cluster. Apply network access controls appropriate to your CNI. Configure Prometheus to scrape each API pod at `/metrics`. The pod annotations are hints for a compatible scrape job. Add a ServiceMonitor or PodMonitor when using Prometheus Operator.
6. Grant the deployment identity namespace-scoped access to manage Deployments, ConfigMaps, Services, PodDisruptionBudgets and bootstrap Jobs, and to read/watch rollout status. Use short-lived cluster credentials. Treat this identity as privileged in its namespace because it can change pod specifications and mount secrets. Supply an image pull secret on the namespace’s default ServiceAccount for private GHCR packages.

For a lab install, generate separate private environment files outside the repository. Use a single `KEY=value` per line, owner-only permissions and the two disjoint sets of keys above.

```bash
kubectl create namespace modelguardian-staging
kubectl -n modelguardian-staging create secret generic modelguardian-backend \
  --from-env-file=/private/path/staging-backend.env
kubectl -n modelguardian-staging create secret generic modelguardian-access \
  --from-env-file=/private/path/staging-access.env
kubectl kustomize deploy/k8s/overlays/staging
```

## Deploy a reviewed platform build

The `Verify` workflow installs the Python integrations, runs pytest against SQLite and a separate PostgreSQL test service, type-checks and builds the frontend, checks Terraform, validates manifests against kind, boots the core Compose stack, and scans both runtime images. Trivy blocks fixable high and critical findings. Review unpatched findings separately when updating the base images or dependency pins.

1. Protect the `main` branch and review changes to workflows, environment overlays and release scripts. Create GitHub environments named `staging` and `production`. Configure required independent reviewers, prevent self-review and restrict production to `main`. Disable administrator bypass where available. Choose a repository plan and visibility that support required reviewers.
2. Provide separate, ephemeral Linux runners labelled `modelguardian-staging` and `modelguardian-production` with `bash`, `gh`, `jq`, `kubectl` and private cluster connectivity. Restrict the runner group to the protected release workflow. Each environment holds its own `KUBECONFIG_B64` secret. A kubeconfig using an exec credential plugin also requires the plugin and its workload identity on the appropriate runner.
3. Dispatch **Release platform** on `main`. Select **bootstrap** only when commissioning an empty environment. The workflow rechecks the release commit, builds and scans the publishable images, and records their registry digests in its summary. Staging applies those digests and waits for readiness. Production verifies a recorded approval from another reviewer before using the same digests.
4. Inspect the model registry, readiness, request errors and latency after rollout. The worker’s Deployment reports process availability. Confirm completed monitoring and training cycles in the audit history. The model approval and canary gates still apply to every replacement. A platform deployment does not approve model candidates.

The production job queries the workflow’s approval history and fails closed if GitHub has no recorded independent production approval. GitHub environment protection also controls when deployment secrets become available. [GitHub deployment approvals](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/review-deployments) · [Review history API](https://docs.github.com/en/rest/actions/workflow-runs#get-the-review-history-for-a-workflow-run)

For a manual staging deployment, select the correct kubectl context, set `API_IMAGE` and `DASHBOARD_IMAGE` to complete `registry/repository@sha256:…` references, and run the release script. It renders the overlay in a temporary directory, validates it against the cluster, applies it and waits for the workloads.

```bash
bash scripts/deploy-k8s.sh staging "$API_IMAGE" "$DASHBOARD_IMAGE" --bootstrap
kubectl -n modelguardian-staging port-forward service/dashboard 3000:3000
```

Subsequent releases omit `--bootstrap`. The API readiness check requires an installed champion. The one-time Job applies initial evaluation gates and exits idempotently when a champion already exists.

## Investigate and roll back

| Signal | Evidence | Action |
| --- | --- | --- |
| Approved model canary breaches its SLO | Canary evidence and the case audit in the dashboard | Check the recorded rollback, champion route and recovery time. Use the operator rollback control for a manual intervention. |
| New API pods fail readiness | `kubectl -n NAMESPACE describe deployment/api`, pod events, startup logs | Leave healthy replicas serving. Redeploy the last successful image digests from the release summary once you verify database and configuration compatibility. |
| MLflow or database becomes unavailable | Tracking errors, API readiness and training history | Restore the dependency and verify the authoritative champion and any pending cases before retrying commissioning or training. |
| Operator access key rotates | Actions report authorization errors | Update the Secret and restart the affected pods so environment variables reload. Record the operator identity in the rotation log. |

The rolling policy keeps the old API pods available until new pods become ready. A readiness failure halts the release and requires an operator decision. The image script can partially apply Kubernetes resources before a later step fails. Redeploy the last known good full manifest set and digests to reverse configuration changes. `kubectl rollout undo` addresses a Deployment’s pod template only. Back up PostgreSQL and check migration compatibility before rolling back across application schema changes.

Run the platform release drill on a Docker host with kind, kubectl and jq. The script creates a disposable cluster using its own kubeconfig, bootstraps a model against PostgreSQL, installs a failing API readiness path, checks that the previous version still answers through the Service, runs a Kubernetes rollback, and reports measured detection and recovery seconds. It deletes the test cluster on exit. CI invokes the same drill.

```bash
bash scripts/drill-k8s-rollout.sh
```

## Optional OKE target

The Terraform module in `infra/terraform/oke` creates a private Basic OKE cluster and an x86 managed node pool in an existing VCN. Defaults allocate two one-OCPU, 8 GiB E4 Flex workers. Worker VMs, boot volumes, egress, database and artifact storage can incur charges. Use Compose for local development.

Supply regional private worker and API subnets in the same VCN, a Service Gateway and appropriate routes for Oracle Services Network, restricted access from the deploy runner to the private API endpoint, and outbound connectivity to your package and container registries. Apply OCI’s Flannel node, control-plane and ICMP rules to the supplied subnets. Set non-overlapping VCN, service and pod CIDRs. Select an OKE version, compatible x86 OKE image OCID, ADs and shape capacity available in your region. Configure OCI IAM and provider credentials for that compartment. [OKE networking requirements](https://docs.oracle.com/en-us/iaas/Content/ContEng/Concepts/contengnetworkconfig.htm) · [Oracle deployment guide](https://docs.oracle.com/en/learn/oke-clstr-trfm/index.html)

```bash
cd infra/terraform/oke
cp terraform.tfvars.example terraform.tfvars
# Fill tenancy-specific values and configure a protected state backend for shared operation.
terraform init
terraform validate
terraform plan -out=cluster.tfplan
```

Review the plan and projected costs before applying it. Use the resulting cluster OCID to create a kubeconfig for the private endpoint. Running this template provisions the cluster and node pool only. The PostgreSQL service, tracking stack, secret delivery and ingress are environment prerequisites. Plan a cost-reviewed teardown for disposable environments and preserve required backups before deleting resources.
