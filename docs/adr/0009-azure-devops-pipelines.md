# ADR-0009: Azure DevOps Pipelines (over GitHub Actions), with a federated, least-privilege identity

- Status: Accepted — pending review by Charan
- Date: 2026-11-29

## Context
The code stays on GitHub (`saicharanchanda/seatsurge`). CI/CD needs to test every PR, build and push images,
change infrastructure with a human approval, and deploy through GitOps (Flux). Charan wants Azure-native
enterprise tooling on his portfolio.

## Options
| | Azure DevOps Pipelines | GitHub Actions |
|---|---|---|
| Fit with Azure | Service connections with Workload Identity Federation, **Key Vault-linked variable groups**, ADO Environments with approval checks | OIDC to Azure works too; environments + required reviewers (free on public repos) |
| Approvals / audit | Environment checks (approvals, business hours, exclusive lock), run history per environment | Environment protection rules |
| Enterprise signal | Common in enterprises running Azure | Common everywhere |
| Cost / setup | Free tier, but **hosted parallelism must be requested** (form, can take days) | Free for public repos, zero setup |
| Platforms | Two (GitHub for code, ADO for pipelines) | One |

## Decision
**Azure DevOps Pipelines**, YAML in `.azure-pipelines/` (templates in `.azure-pipelines/templates/`), connected
to GitHub through the Azure Pipelines GitHub App. Three pipelines:
`ci.yml` (PRs + main), `build.yml` (after CI on main: images → ACR → tag bump commit for Flux), `infra.yml`
(Terraform plan → manual approval on Environment `azure-dev` → apply the saved plan).

The ADO objects themselves (service connection, environment + approval, variable groups, pipeline definitions,
pipeline authorizations, project settings) are Terraform (`microsoft/azuredevops`), applied from Charan's laptop
with a short-lived PAT from `AZDO_PERSONAL_ACCESS_TOKEN`, never stored. The portal route is documented in
`docs/deploy-day.md` as a fallback.

### Two Terraform roots
- `envs/dev`: all Azure infrastructure (network, AKS, ACR, Postgres, Key Vault, identities, Flux). Changed by
  `infra.yml` after approval.
- `envs/dev-admin`: things the pipeline must **not** be able to change about itself: the pipeline's managed
  identity, its federated credential and role assignments, the Azure DevOps objects, and the subscription budget.
  Applied only from the laptop.
A pipeline that could edit its own permissions would make every least-privilege rule below meaningless.

### The pipeline identity (service connection "seatsurge-azure")
A **user-assigned managed identity** with a federated credential for the service connection's issuer/subject
(Workload Identity Federation): no client secret exists anywhere. Its role assignments, each with a reason:

| Role | Scope | Why |
|---|---|---|
| Contributor | resource group `seatsurge-dev-rg` only | Create/update the dev resources; nothing outside the group |
| Role Based Access Control Administrator, **with an ABAC condition** limiting it to assigning `AcrPull`, `Key Vault Secrets User`, `Network Contributor` | resource group | `envs/dev` grants those three roles to the kubelet, the per-service identities and the AKS identity. The condition stops it from granting Owner/Contributor to anyone, itself included |
| AcrPush | the registry | `build.yml` pushes images |
| Key Vault Secrets Officer | the key vault | Terraform writes the generated secrets (write-only) |
| Key Vault Secrets User | the key vault | The Key Vault-linked variable group reads pipeline secrets (e.g. an optional GitHub push token) |
| Storage Blob Data Contributor | the Terraform state container only | Read/write remote state with Entra auth (no storage keys) |
| Reader | the state storage account's resource group | `terraform init` resolves the backend's storage account |

No subscription-level role: the budget lives in `envs/dev-admin`.

### Pipeline hardening
- ADO project settings: **Limit job authorization scope** (current project, non-release and release), protect
  access to repositories in YAML, limit variables settable at queue time.
- Pinned task versions (`AzureCLI@2`, `TerraformInstaller@1`, `PublishTestResults@2`, …), `ubuntu-latest`
  Microsoft-hosted agents, pinned tool images (Trivy, gitleaks, Checkov) as in `make scan`.
- `build.yml` never triggers itself: the tag-bump commit only touches `deploy/gitops/**`, which `ci.yml` excludes in its path
  filter, and carries `[skip ci]`.

## Consequences
- Two platforms to understand; GitHub PR checks come from the Azure Pipelines GitHub App.
- Deploy day depends on ADO granting free hosted parallelism (request early). Until then a self-hosted agent
  (the laptop) is the fallback, documented in `docs/deploy-day.md`.
- YAML can only be fully validated by ADO itself: offline we lint it and check it against the Azure Pipelines
  JSON schema; the first run is the real validation.
