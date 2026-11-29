# ADR-0008: Azure dev environment on a free-trial budget

- Status: Accepted — pending review by Charan
- Date: 2026-11-29

## Context
SeatSurge moves from Docker Compose to Azure (Phase 9). The first target is a **dev** environment on a
free-trial subscription: about 4 vCPUs of quota in total and a $200 credit, so idle cost matters as much as
features. Everything must be written and validated offline now; deploying it should then only be "apply".

## Decisions

### Region, naming, tags
`centralindia` (closest to the Hyderabad users). Resources are named `seatsurge-dev-<kind>` (globally unique
names get a short random suffix) and tagged `project=seatsurge, env=dev, owner=charan`.

### AKS
| Setting | Value | Why |
|---|---|---|
| Tier | Free | No SLA needed for dev; the paid tier costs ~$0.10/h per cluster |
| Nodes | 2 × `Standard_B2s` (2 vCPU, 4 GiB), autoscaler min 2 / max 3 | Fits a 4-vCPU quota. **Max 3 needs 6 vCPUs: request a quota increase** (docs/azure.md). Fallbacks if B2s isn't offered in centralindia: `Standard_B2as_v2`, `Standard_B2s_v2`, `Standard_D2as_v5` (not burstable, more expensive) |
| Networking | Azure CNI **Overlay**, **Cilium** data plane and network policy | Pod IPs don't consume VNet space; Cilium enforces NetworkPolicies without a separate Calico install |
| Identity | OIDC issuer + **Workload Identity**; kubelet identity gets `AcrPull` on ACR | No secrets in pods for Azure access |
| Access | Local accounts **disabled**, Entra ID + Azure RBAC for Kubernetes; API server limited to `admin_cidrs` | Every kubectl action is an Entra identity, revocable centrally |
| Add-ons | KEDA, Key Vault Secrets Store CSI (rotation on) | Worker scales on queue length; secrets come from Key Vault |
| Monitoring | **Container Insights off** | Its Log Analytics ingestion is the hidden cost of small clusters; our own Prometheus/Loki/Tempo "lite" stack runs in-cluster instead |
| Upgrades | `patch` channel, node OS `NodeImage` | |

**Memory is the real constraint**, not CPU: 2 × 4 GiB minus AKS reservations leaves roughly 5 GiB allocatable.
The dev values keep one replica per service (booking 2), small requests, and an observability "lite" profile
that can be suspended (`flux suspend kustomization observability`). If pods stay Pending, the cheapest real fix is
`Standard_B2ms` (8 GiB, ~2× the price).

### Registry, database, secrets
- **ACR Basic**, admin user disabled; pulls through the kubelet identity, pushes from the pipeline identity (`AcrPush`).
- **PostgreSQL Flexible Server `B_Standard_B1ms`**, private access only (delegated subnet + private DNS zone),
  PITR 7 days, no public network access, `citext`/`pgcrypto` allow-listed. A bootstrap Job (Helm hook) creates
  the `auth`/`catalog`/`booking` schemas and the per-service roles **including `worker_svc`** (ADR-0006 follow-up),
  running the same script logic as the local init.
- **Key Vault** in RBAC mode holds every app secret. Terraform generates them with *ephemeral* random passwords
  and writes them with write-only arguments (`value_wo`, `administrator_password_wo`), so **no secret is stored
  in Terraform state**. Rotating one = bump its version number and apply.
- Each service has its **own user-assigned managed identity** with a federated credential for its Kubernetes
  service account, and `Key Vault Secrets User` on **only its own secrets** (role assignments scoped to the
  secret, not the vault). Pods read them through a `SecretProviderClass` (Secrets Store CSI).

### Redis and RabbitMQ: in-cluster
Run by our Helm chart as single-replica StatefulSets with Azure managed-disk persistence. Redis gets
**per-service ACL users** (ADR-0003 safeguard 4): `auth` owns `sess:*`/`user_sess:*`/`rl:*`; catalog and booking may only
`GET`/`GETEX`/`EXPIRE` session keys plus their own key prefixes; the worker only touches `avail:*`.

Managed alternatives, for when the budget allows:
| | In-cluster (chosen) | Managed |
|---|---|---|
| Redis | ~0 extra cost, uses node memory, we operate it | Azure Managed Redis B0 ≈ $0.04–0.08/h; ACLs via Entra/access policies |
| RabbitMQ | ~0 extra cost | **Azure Service Bus** Standard ≈ $10/month base: queues, DLQ and scheduled retries built in, but a different API (the worker and relay would need a Service Bus adapter) |

### Ingress, TLS
Traefik (Helm) on one static public IP, with the same middlewares as local: security headers, rate limits, internal
paths blocked. TLS from **cert-manager + Let's Encrypt** (HTTP-01) for `<ip-with-dashes>.sslip.io`, so no
domain purchase is needed. Grafana isn't exposed (port-forward only).

### Scaling and safety
HPA (CPU) for the APIs, a **KEDA ScaledObject** for the worker on RabbitMQ queue length, PDBs for every
workload with more than one replica, **default-deny NetworkPolicies** plus explicit allows that mirror the architecture,
and **Pod Security Admission `restricted`** on the `seatsurge` namespace.

### Cost guardrails
Subscription budget **$50/month** with e-mail alerts at 50 %, 80 % and 100 % (actual) and 100 % forecast.
`make azure-stop` stops AKS and PostgreSQL (≈ only disks, IP and ACR keep costing); `make azure-start`;
`make azure-destroy` removes everything except the Terraform state bootstrap.

## Consequences
- The environment can be paused for cents per day, and nothing secret sits in the repo or in Terraform state.
- Running Redis/RabbitMQ ourselves means we own their backups (dev: acceptable; prod: managed services).
- B2s nodes are burstable: sustained load (the k6 flash sale) drains CPU credits, so AKS results will look
  worse after a few minutes. Expected, and documented with the results.
- What can only be verified on deploy day: SKU availability, quota, private DNS resolution from pods, Workload
  Identity token exchange, Let's Encrypt issuance.
