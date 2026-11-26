# EKS Preview Lab

Every pull request gets its own **ephemeral environment** on Amazon EKS:
- its own namespace;
- its own S3 bucket;
- its own least-privilege IAM role, reached through EKS Pod Identity;
- its own URL.

GitHub Actions, through reusable workflows owned by the [infra repo](https://github.com/elad1122/eks-preview-lab-infra), creates the environment on PR open and **tears it down** when the PR closes. CI authentication is designed for **GitHub OIDC**. This lab account can't create identity providers, so it runs with a least-privilege, assume-role-only CI user, switchable back to OIDC with one Terraform variable; see [CI-AUTHENTICATION.md](docs/CI-AUTHENTICATION.md). Everything is provisioned with **Terraform**, with remote state in S3.

> 🚧 Work in progress. See **[docs/PLAN.md](docs/PLAN.md)** for the step-by-step plan and the cost model, which is designed to fit in about $20 of AWS credits.

## Repository layout

| Path | What | Status |
|---|---|---|
| [`app/`](app) | Preview App: a small Flask service. Its page shows the environment, commit, pod, namespace and whether its IAM role can reach its bucket, and it saves notes to S3. | ✅ Ready, tested |
| [`chart/preview-app`](chart/preview-app) | Helm chart: non-root, read-only root filesystem, probes, Pod Identity service account, and an ALB ingress on a shared ingress group | ✅ Ready |
| `.github/workflows/` | `app-ci.yml` (tests, image, Helm lint) ✅. `preview.yml` / `teardown.yml`, thin callers of the infra repo's reusable workflows, 🚧 | Partly ready |
| [`docs/`](docs) | [PLAN.md](docs/PLAN.md) (steps + cost model), [REPOSITORIES.md](docs/REPOSITORIES.md) (why two repos, cross-repo trust) and [CI-AUTHENTICATION.md](docs/CI-AUTHENTICATION.md) (OIDC in an organization vs the CI-user replacement in this lab) | ✅ |

**Infrastructure lives in its own repo:** **[eks-preview-lab-infra](https://github.com/elad1122/eks-preview-lab-infra)**. It holds Terraform (bootstrap, VPC, EKS, per-PR environments), the IAM/OIDC roles, and the reusable `preview` / `teardown` workflows this repo calls. 🚧 In progress.

## The app

| Endpoint | Purpose |
|---|---|
| `GET {BASE_PATH}/` | Status page, plus a notes form |
| `GET {BASE_PATH}/api/info` | Environment info as JSON |
| `GET/POST {BASE_PATH}/api/notes` | List or add notes (S3 if `NOTES_BUCKET` is set, otherwise memory) |
| `GET {BASE_PATH}/healthz`, `/readyz` | Liveness and readiness probes |

**Environment variables:** `ENV_NAME`, `GIT_SHA`, `BASE_PATH` (e.g. `/pr-42`), `NOTES_BUCKET`, `AWS_REGION`. In Kubernetes the chart also sets `POD_NAME`, `POD_NAMESPACE` and `NODE_NAME` through the downward API.

If the pod's IAM role is wrong, the page shows the AccessDenied error **instead of crashing**. Readiness doesn't depend on S3, so you can see and debug IAM mistakes from the browser.

### Run locally

```bash
cd app
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
pytest -q
BASE_PATH=/pr-1 ENV_NAME=pr-1 flask --app app run -p 8080   # open http://localhost:8080/pr-1/
```

### Container

```bash
docker build -t preview-app app/
docker run --rm -p 8080:8080 -e ENV_NAME=pr-1 -e BASE_PATH=/pr-1 preview-app
```

### Helm

```bash
helm upgrade --install pr-1 chart/preview-app -n pr-1 --create-namespace \
  --set image.repository=<account>.dkr.ecr.eu-north-1.amazonaws.com/preview-app \
  --set image.tag=<sha> --set env.name=pr-1 --set env.gitSha=<sha> \
  --set basePath=/pr-1 --set notesBucket=<bucket> --set ingress.enabled=true
```
