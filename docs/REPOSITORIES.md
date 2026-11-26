# Two Repositories: App and Infra

The project is split the way a platform team and a product team would split it in a real organization:

| Repo | Owner (role) | Contains |
|---|---|---|
| **[eks-preview-lab](https://github.com/elad1122/eks-preview-lab)** (this one) | Product team | `app/` (the service), `chart/preview-app` (how it's deployed), app CI, and thin "caller" workflows |
| **[eks-preview-lab-infra](https://github.com/elad1122/eks-preview-lab-infra)** | Platform team | Terraform (bootstrap, VPC, EKS, per-PR env), IAM/OIDC roles, and the **reusable** `preview` / `teardown` workflows |

## Why separate them

1. **Different owners, different review rules.** Infra changes (IAM, networking) need a platform review. App changes don't. Separate repos make that boundary explicit, with their own CODEOWNERS and branch protection.
2. **Smaller blast radius.** App developers can't edit the IAM roles or workflows that hold AWS permissions. They can only *call* them.
3. **Different lifecycles.** The platform changes rarely and is applied from `main`. The app changes on every PR.
4. **It's how teams actually work.** One platform repo can serve many app repos. Adding a second app only needs a caller workflow, not a copy of the infrastructure.

## How they connect

```
eks-preview-lab (app repo)                     eks-preview-lab-infra (infra repo)
──────────────────────────                     ─────────────────────────────────
PR opened / pushed
  └─ .github/workflows/preview.yml  ──uses──▶  .github/workflows/preview.yml  (reusable, @main)
       (10 lines, no AWS logic)                  1. log in → assume gha-preview
                                                    (OIDC in an org / CI user in this lab)
                                                 2. checkout app (caller) + infra
                                                 3. docker build + push to ECR
                                                 4. terraform apply envs/preview  (pr_number)
                                                 5. helm upgrade --install chart/preview-app
                                                 6. comment the URL on the PR
PR closed
  └─ .github/workflows/teardown.yml ──uses──▶  .github/workflows/teardown.yml (reusable, @main)
                                                 helm uninstall → terraform destroy → delete state

                                               PR / merge to infra repo itself
                                                 infra-ci.yml (plan) / apply.yml (envs/platform)
```

**Reusable workflows** (`on: workflow_call`) run *in the caller's context*: the app repo's PR, commit and permissions. Their steps are defined and versioned in the infra repo. Because both repos are public, no extra access setup is needed.

## OIDC trust across the two repos (target design)

> **In this lab**, the account can't create the GitHub OIDC identity provider, so CI logs in with an assume-role-only CI user instead. The trust below is the **target design**, the one an organization's account baseline enables. The lab replacement, and how the per-repo separation is kept with secret scoping, is described in **[CI-AUTHENTICATION.md](CI-AUTHENTICATION.md)**.

The interesting security question is this: the reusable workflow runs **for the app repo**, so the OIDC token's default `sub` claim is `repo:elad1122/eks-preview-lab:pull_request`. If the `gha-preview` role trusted only that, **any** workflow an app developer writes in the app repo could assume it.

**The fix:** require that the token comes from the infra repo's reusable workflow, using the `job_workflow_ref` claim.

1. **Customize the app repo's OIDC `sub` claim** to include `job_workflow_ref`. This is a one-time API call:
   ```bash
   gh api -X PUT repos/elad1122/eks-preview-lab/actions/oidc/customization/sub \
     -F use_default=false -f "include_claim_keys[]=repo" -f "include_claim_keys[]=context" \
     -f "include_claim_keys[]=job_workflow_ref"
   ```
   The `sub` then looks like:
   `repo:elad1122/eks-preview-lab:pull_request:job_workflow_ref:elad1122/eks-preview-lab-infra/.github/workflows/preview.yml@refs/heads/main`
2. **Trust policy of `gha-preview`** (simplified):
   ```json
   "Condition": {
     "StringEquals": {
       "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
       "token.actions.githubusercontent.com:sub": [
         "repo:elad1122/eks-preview-lab:pull_request:job_workflow_ref:elad1122/eks-preview-lab-infra/.github/workflows/preview.yml@refs/heads/main",
         "repo:elad1122/eks-preview-lab:pull_request:job_workflow_ref:elad1122/eks-preview-lab-infra/.github/workflows/teardown.yml@refs/heads/main"
       ]
     }
   }
   ```
   Only the platform team's reviewed workflows, from the infra repo's `main`, can assume the role. A workflow an app developer writes themselves can't.

## Roles per repo

| Role | Trusted by: OIDC `sub` (organization) | Trusted by: CI user (this lab) | Used by |
|---|---|---|---|
| `gha-infra-plan` | `repo:elad1122/eks-preview-lab-infra:pull_request` | `ci-infra` (repo secret in the infra repo) | `infra-ci.yml`: plan on infra PRs (read-only) |
| `gha-infra-apply` | `repo:elad1122/eks-preview-lab-infra:ref:refs/heads/main` | `ci-infra` (`production` environment secret, `main` only) | `apply.yml`: applies `envs/platform` |
| `gha-preview` | app repo + `job_workflow_ref` of `preview.yml` / `teardown.yml` (above) | `ci-preview` (secret only in the app repo, passed with `secrets: inherit`) | Per-PR environments. Every role it creates must carry `preview-boundary`. |

## The contract between the repos

The infra repo depends on these from the app repo (and the app repo must not break them without coordinating):
- `app/Dockerfile` builds the image on port **8080**.
- `chart/preview-app` accepts the values listed in the [infra README](https://github.com/elad1122/eks-preview-lab-infra#the-contract-with-the-app-repo): `image.*`, `env.*`, `basePath`, `notesBucket`, `serviceAccount.name`, `ingress.enabled`.
- The service account is named **`preview-app`**, the name used in the Pod Identity association.
- Health endpoints: `{basePath}/healthz` and `{basePath}/readyz`.

**Pinning:** the app repo calls `...@main`. Once the workflows stabilize, tag the infra repo (`v1`) and call `@v1`, so infra changes reach apps only when you choose.

## Trade-offs to mention in an interview

- **Two repos means coordination.** A change that touches both (for example a new chart value that Terraform must provide) needs two PRs in the right order. With a single team, a monorepo would be simpler.
- **Reusable workflows are pinned by ref.** `@main` is convenient while learning. A tag or SHA makes infra changes deliberate.
- **The OIDC `sub` customization is per repo.** Every new app repo needs it, plus a trust-policy entry. In a real organization you'd automate that onboarding with Terraform's `github` provider.
