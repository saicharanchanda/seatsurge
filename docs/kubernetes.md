# Kubernetes (Phase 8): Helm chart and a local kind cluster

> **Status:** the chart is written and validated without a cluster (`make helm-check`: `helm lint` for
> production and kind values, and every rendered manifest passes `kubeconform -strict` against Kubernetes
> 1.33). **It has not been deployed yet:** `kind` isn't installed on this machine, and installing it needs
> Charan's OK (see the morning report in [dev-log.md](dev-log.md)). `scripts/kind-up.sh` is ready but untested.

## The chart: `deploy/helm/seatsurge`

One umbrella chart. Every service is an entry under `apps:` in [`values.yaml`](../deploy/helm/seatsurge/values.yaml),
and the same templates render each one, so all services get the same probes, security context and
rollout rules.

| Per app | What the chart creates | Why |
|---|---|---|
| Deployment | `RollingUpdate` with `maxUnavailable: 0`, topology spread across nodes, `startupProbe` + `livenessProbe` on `/healthz`, `readinessProbe` on `/readyz` (frontend: `/healthz`), `/tmp` as an `emptyDir` | Liveness never checks dependencies (a DB blip must not restart pods); readiness takes a pod out of the Service while Postgres/Redis/RabbitMQ is unreachable |
| Pod security | `runAsNonRoot`, the image's UID (10001, nginx 100), `readOnlyRootFilesystem`, `capabilities: drop [ALL]`, `allowPrivilegeEscalation: false`, seccomp `RuntimeDefault`, no service-account token | Restricted Pod Security Standard |
| Service | ClusterIP on the app port | |
| PodDisruptionBudget | `minAvailable` per app (booking 2) | Node drains and cluster upgrades keep capacity |
| HorizontalPodAutoscaler | CPU target (booking 60 %, 3→12 replicas); scale up immediately, scale down after 5 min | The flash-sale tests showed booking is CPU-bound ([results](results/flash-sale.md)) |
| Migrations Job | `alembic upgrade head` in the app's image, as the app's DB role; Helm hook `post-install,pre-upgrade`, retried until Postgres is up | Schema changes land before the new pods roll out |
| Ingress | `/api/<svc>(/|$)(.*)` → the app without the prefix (ingress-nginx rewrite), `/` → frontend; `/api/<svc>/(readyz\|metrics\|docs\|redoc\|openapi.json)` → a backend that doesn't exist (503) | Same public surface as Traefik in Compose |

Values that matter:

| Key | Default | Notes |
|---|---|---|
| `global.imageRegistry`, `global.imageTag` | `""`, `dev` | e.g. `myacr.azurecr.io/` and a git SHA on AKS |
| `datastores.enabled` | `false` | `true` runs throwaway single-replica Postgres (with the schema/role init script), Redis and RabbitMQ in the release, with `emptyDir` storage. Production uses managed services |
| `secrets.create` / `secrets.name` | `false` / `seatsurge-secrets` | Production expects the Secret to exist (Key Vault CSI + Workload Identity in Phase 9). `true` renders it from `secrets.values.*` (kind only) |
| `shared.*` | session TTLs, OTel | Settings every service must agree on (ADR-0003, ADR-0007) |
| `apps.<name>.hpa`, `.pdb`, `.resources`, `.replicas` | per app | `values-kind.yaml` shrinks them for a laptop |

Not in the chart (on purpose, or later): NetworkPolicies (Phase 9 with AKS), KEDA on queue length for the
worker (Phase 9), the observability stack (install the Grafana charts separately, pointing
`OTEL_EXPORTER_OTLP_ENDPOINT` at Alloy), and TLS (cert-manager; the `ingress.tls` value is there).

## Validate without a cluster

```bash
make helm-check     # helm lint (production + kind values) and kubeconform -strict on the rendered manifests
```
Last run: lint 0 failures; kubeconform 30/30 (production) and 38/38 (kind) resources valid.

## Run it on kind

Needs `kind`, `kubectl` and `helm` on PATH, plus Docker. On this machine `kubectl` and `helm` are in
`C:\tools`; `kind` is missing. To install it (Charan to decide):

```powershell
winget install Kubernetes.kind
```

Then:

```bash
make kind-up        # cluster (1 control plane + 2 workers), ingress-nginx, metrics-server,
                    # load images, helm install with dev data stores, seed, smoke test incl. booking-demo.sh
# app: http://localhost:8088   (the Compose stack keeps :8080)
kubectl --context kind-seatsurge -n seatsurge get pods,hpa,pdb
make kind-down
```

**Careful with kubectl contexts:** `kind create cluster` makes `kind-seatsurge` the current context. This
machine's kubeconfig also has an AWS EKS context; switch back explicitly when you're done
(`kubectl config use-context <that context>`). The script itself passes `--context kind-seatsurge` to every
`kubectl` and `helm` call, so it can't deploy to any other cluster.

What the smoke test checks: catalog `/healthz` through the Ingress, the seeded events, `/api/booking/readyz`
not public, the frontend at `/`, then the full `scripts/booking-demo.sh` (two users race for a seat,
confirm, idempotent replay, availability, worker → CONFIRMED) against `http://localhost:8088/api`.

### Things that will only be proven by the first real run

- ingress-nginx's ordering of the regex paths: the more specific internal-path block should win over
  `/api/<svc>(/|$)(.*)` (longest regex first), not yet observed.
- The session cookie is `Secure`: it works on `http://localhost:8088` (browsers and curl treat localhost
  as secure), but any other host needs TLS.
- Auth's Origin allow-list for kind is set in `values-kind.yaml` (`http://localhost:8088`).
