# EKS Preview Lab: Step-by-Step Plan (budget version)

**The goal** is a small but real version of these two CV bullets:

> Architected and provisioned modular AWS infrastructure from scratch using Terraform (VPC, EKS, IAM, S3), enforcing least-privilege security policies and remote state locking.
>
> Automated the lifecycle of isolated, ephemeral testing environments within GitHub Actions CI/CD pipelines using OIDC authentication, provisioning infrastructure on pull requests and tearing it down on merge.

**Who does what:**

| Part | Repo | Who |
|---|---|---|
| `app/` and `chart/`: the product that gets deployed | **[eks-preview-lab](https://github.com/elad1122/eks-preview-lab)** (this repo) | ✅ Ready |
| Terraform plus the reusable `preview.yml` / `teardown.yml` workflows | **[eks-preview-lab-infra](https://github.com/elad1122/eks-preview-lab-infra)** | **You**. That's the learning. |

Why there are two repos, and how they talk to each other (reusable workflows, cross-repo OIDC trust): **[REPOSITORIES.md](REPOSITORIES.md)**.

**Budget:** $119.99 in credits, until May 2027. With the rules below, the whole project should cost **about $15–25**.

---

## The design: same concepts, smaller footprint

```
App repo PR opened ──▶ calls infra repo's reusable preview.yml ──login──▶ AWS role gha-preview
                          (login = OIDC in an organization; a CI user + AssumeRole in this lab, see CI-AUTHENTICATION.md)
                          │
                          ├─ terraform apply  envs/preview  (state key: preview/pr-<N>.tfstate)
                          │     ├─ S3 bucket          pr-<N>     (the PR's own data)
                          │     ├─ IAM role           pr-<N>     (can touch ONLY that bucket, has a permission boundary)
                          │     ├─ Pod Identity link  namespace pr-<N> / SA preview-app → role
                          │     └─ K8s namespace      pr-<N>     (+ quota)
                          │
                          └─ helm upgrade --install  → app served at  http://<shared-ALB>/pr-<N>/
PR closed / merged ─▶ helm uninstall + terraform destroy + delete state file
```

**Why the PR environment is a namespace plus its own AWS resources, and not a whole new cluster:**
- A new EKS cluster per PR takes about 15 minutes to create and costs about $2.40 a day per PR.
- Per-PR infrastructure created by Terraform (bucket + IAM role + Pod Identity + namespace) shows the **same concepts** in seconds, for almost nothing.

**Cost choices, each a deliberate trade-off. Explain them in the README; interviewers like that.**

| Choice | Saves | What production would do |
|---|---|---|
| **No NAT gateway.** Nodes sit in public subnets, with a security group that allows no inbound traffic from the internet. | about $1.10 a day | Private subnets + NAT, or VPC endpoints |
| **1 Spot node, t3.medium** | about 60–70% vs on-demand | On-demand node groups across 2+ AZs, or Karpenter |
| **One shared ALB** for every PR (an ALB "ingress group", path `/pr-N/`) | about $0.55 a day per PR | A wildcard DNS name per PR (`pr-42.preview.example.com`) |
| **Cluster up only while you work.** `terraform destroy` at the end of every session. | about $2.40 a day of control-plane cost | An always-on cluster |

**Approximate hourly cost while the cluster is up.** These are public prices; check them with the [AWS Pricing Calculator](https://calculator.aws/) for `eu-north-1`.

| Item | Approximate cost per hour |
|---|---|
| EKS control plane | $0.10 |
| 1 × t3.medium Spot | $0.015–0.02 |
| Public IPv4 addresses (node + ALB) | about $0.005 each |
| ALB | about $0.023 + traffic |
| S3, ECR, Route 53, state bucket | cents a month |

**A 3-hour session costs about $0.50.** Forgetting to destroy over a weekend costs about $8. Your budget alerts will email you if that happens.

---

## Step 0: Guardrails (✅ done)
- [x] Budgets: total credits, monthly pace, a $1 alert for real charges, and the site budget.
- [x] `aws login` works.
- [ ] **New habit:** before you close the laptop, run `terraform destroy` in `envs/platform` (infra repo).

## Step 1: Check what your account allows, in the console (20 minutes, free)

Your account is AWS's "new experience" type, with SCPs managed by AWS. Before writing code, **create each building block by hand in the console**. That proves it's allowed, and shows you what Terraform will automate later. Then **delete everything**. From Step 2 on, Terraform creates and manages all of it, and nothing is left over from clicking around.

**Before you start:** in the top-right region menu, choose **Europe (Stockholm) `eu-north-1`**. IAM is global, but EKS and ECR are regional.

### Test 1: an IAM role
- [ ] **IAM → Roles → Create role**
- [ ] Trusted entity type: **AWS service**. Use case: **EC2**. Then **Next**.
- [ ] Permissions: add none. Click **Next**.
- [ ] Role name: `step1-test-role`. Click **Create role**.

✅ The role appears in the list. Open it and look at the **Trust relationships** tab: that JSON is the *trust policy* you'll write in Terraform in Step 3.

### Test 2: a permission boundary on that role
- [ ] Open `step1-test-role` → **Permissions** tab → **Permissions boundary** section → **Set permissions boundary**.
- [ ] Choose `ReadOnlyAccess` → **Set boundary**.

✅ The role shows *Permissions boundary: ReadOnlyAccess*. This is the same mechanism `preview-boundary` will use for every `pr-*` role.

### Test 3: the GitHub OIDC identity provider (❌ result: not available, replacement below)
- [x] **IAM → Identity providers** shows *"Feature unavailable"* with an **"Activate advanced features"** button. Activating means upgrading to a paid plan, **removes the spend limit**, and **can't be reversed**, so we **don't do it**.

**What this means for the project:**
- **In an organization,** the cloud/security team's **account baseline** already provides the GitHub OIDC provider, and the platform team only *references* it.
- **In this lab,** we use the standard replacement: a **CI IAM user** that has no permissions except `sts:AssumeRole` into the same CI roles. The roles, permissions and boundaries stay exactly the same; only the login step changes.
- Terraform supports both modes through one variable (`ci_auth = "oidc"` or `"iam_user"`). The full design, the security trade-offs and how to move to OIDC later are in **[CI-AUTHENTICATION.md](CI-AUTHENTICATION.md)**.

### Test 3b: an IAM user with an access key (the replacement)
- [ ] **IAM → IAM users → Create user**
- [ ] User name: `step1-test-user`. **Leave "Provide user access to the AWS Management Console" unticked.** Then **Next**.
- [ ] Permissions: add none. Click **Next**, then **Create user**.
- [ ] Open the user → **Security credentials** tab → **Access keys** → **Create access key** → use case **"Third-party service"** → tick the confirmation → **Next** → **Create access key**.
- [ ] **Don't copy or save the key.** This only checks that it *can* be created. Click **Done**.

✅ The user exists, and has one access key listed as **Active**.

### Test 4: EKS
- [ ] **Elastic Kubernetes Service → Clusters** (in Stockholm)

✅ An empty list, *"No clusters"*, and no error. Don't create a cluster; that costs money and comes in Step 5.

### Test 5: ECR
- [ ] **Elastic Container Registry → Private registry → Repositories**

✅ An empty list and no error.

> ❌ **What a failure looks like:** an *AccessDenied … service control policy* message, or a **"Feature unavailable"** banner with an **"Activate advanced features"** button. **Never click that button.** It's irreversible and removes your spend limit. Take a screenshot instead.

### Clean up: delete everything
- [ ] **IAM → IAM users** → open `step1-test-user` → **Security credentials** → on the access key, **Actions → Deactivate**, then **Actions → Delete**. Then go back to the users list, select `step1-test-user` → **Delete** → type the name → **Delete**.
- [ ] **IAM → Roles** → select `step1-test-role` → **Delete** → type the role name → **Delete**.
- [ ] Check that both lists are back to how they were. The role list shows only AWS-managed roles, such as `AccountFullAccessRole` and `AWSServiceRoleFor…`.

**Done when:** Tests 1, 2, 3b, 4 and 5 are ✅, and the test role and test user are deleted. From now on, **nothing is created by hand** except the CI users' access keys (Step 3). Those are created in the console on purpose, so the secret never lands in Terraform state.

**If Test 1, 2 or 3b fails**, tell me and we'll switch to plan B. CI would then run `plan` only, and you'd run `apply` locally with `aws login`. All the Terraform concepts stay the same.

**Learn:** [IAM: Policies and Permissions](https://www.pluralsight.com/courses/identity-access-management-aws-policies-permissions), GitHub's "Configuring OpenID Connect in AWS" doc (the target design), and [CI-AUTHENTICATION.md](CI-AUTHENTICATION.md) (the lab replacement).

## Step 2: Remote state (1–2 hours, free)
You've already done this once for `resume-site`. This time, write it yourself.

- [ ] `bootstrap/` in the infra repo: an S3 bucket `eks-lab-tfstate-<account-id>` with versioning, encryption, block public access and a TLS-only policy.
- [ ] Locking with `use_lockfile = true`.
- [ ] **Optional, for your CV wording:** also create a DynamoDB table (`LockID` key, on-demand billing, pennies) and try `dynamodb_table = ...` once, to understand how locking worked before S3 lock files. Then switch back. Interviewers may ask about both.

**Done when:** running two `terraform plan` commands at the same time gives a lock error.

## Step 3: CI authentication + CI roles (2–3 hours, free)
Design and trade-offs: **[CI-AUTHENTICATION.md](CI-AUTHENTICATION.md)**. In short, **write the target OIDC design, but run it in `iam_user` mode**, because this account can't create identity providers.

- [ ] `bootstrap/` in the infra repo: a variable `ci_auth` (`"oidc"` or `"iam_user"`, default `"iam_user"`) and three roles. Each role's **trust policy** switches with that variable.

| Role | Trusted by, in `oidc` mode (organization) | Trusted by, in `iam_user` mode (this lab) | Permissions (the same in both) |
|---|---|---|---|
| `gha-infra-plan` | `sub` = `repo:elad1122/eks-preview-lab-infra:pull_request` | IAM user `ci-infra` | ReadOnlyAccess + read/write the lock file in the state bucket |
| `gha-infra-apply` | `sub` = `repo:elad1122/eks-preview-lab-infra:ref:refs/heads/main` | IAM user `ci-infra` (its key is a **`production` environment** secret, usable only from `main`) | What `envs/platform` needs (start broad, tighten later) |
| `gha-preview` | The app repo's PRs, through the infra repo's `preview.yml` / `teardown.yml` only (`job_workflow_ref`) | IAM user `ci-preview` (its key lives only in the app repo) | Only `pr-*` S3 buckets, only `pr-*` IAM roles **that carry the boundary**, EKS Pod Identity associations, `eks:DescribeCluster`, and push to the ECR repo |

- [ ] **In `iam_user` mode:** the users `ci-infra` and `ci-preview`, under the path `/ci/`, **with no permissions except `sts:AssumeRole` + `sts:TagSession` on their own roles**.
- [ ] **In `oidc` mode:** `data "aws_iam_openid_connect_provider"`. The organization's baseline owns the provider; the platform team doesn't create it.
- [ ] **A permission boundary** `preview-boundary`. Every `pr-*` role must carry it, and `gha-preview` can only create roles with `iam:PermissionsBoundary` set to it.
- [ ] Set `max_session_duration = 3600` on the CI roles.
- [ ] **Access keys: in the console, not in Terraform** (`aws_iam_access_key` would put the secret in state). IAM → Users → `ci-infra` / `ci-preview` → Security credentials → Create access key → paste it straight into GitHub:
  - infra repo → Settings → Environments → **`production`** (deployment branch: `main` only) → secrets `CI_INFRA_AWS_ACCESS_KEY_ID` / `CI_INFRA_AWS_SECRET_ACCESS_KEY`
  - also as plain repo secrets in the infra repo, for the `plan` job on PRs
  - app repo → Settings → Secrets → `CI_PREVIEW_AWS_ACCESS_KEY_ID` / `CI_PREVIEW_AWS_SECRET_ACCESS_KEY`
- [ ] Put a reminder in your calendar: **rotate both keys every 90 days**.

**Done when:**
- a test workflow on an infra-repo PR runs `aws sts get-caller-identity` and shows the `gha-infra-plan` role session (not the user);
- the `ci-preview` key **can't** assume `gha-infra-apply` (AccessDenied);
- the `ci-infra` user can't do anything by itself: `aws s3 ls` with only the user's key fails.

## Step 4: VPC module (2–3 hours, about $0 with no NAT)
- [ ] `modules/vpc` (infra repo):
  - `10.20.0.0/16`, 2 AZs;
  - public subnets `/20` (nodes and ALB live here);
  - private subnets `/20` (created but unused, ready for NAT later);
  - IGW and route tables.
- [ ] Subnet tags: `kubernetes.io/role/elb = 1` on the public subnets.
- [ ] Use it from `envs/platform`.

**Done when:** `apply` and then `destroy` both run cleanly.

## Step 5: EKS module (one evening, about $0.15/hour while up)
- [ ] `modules/eks` (infra repo):
  - the cluster (with `authentication_mode = "API"`, which uses access entries);
  - 1 managed node group (Spot, t3.medium, min 1, max 2);
  - add-ons: `vpc-cni`, `coredns`, `kube-proxy`, `eks-pod-identity-agent`.
- [ ] **Access entries:** your `aws login` role → cluster admin. `gha-preview` → admin of `pr-*` namespaces only. You can also let it create namespaces with a small ClusterRole.
- [ ] **AWS Load Balancer Controller** via Helm, with its IAM role through **Pod Identity**. Never put app permissions on the node role.
- [ ] **ECR repo** `preview-app` with scan-on-push and a lifecycle rule that keeps the last 20 images.

**Done when:** `kubectl get nodes` shows 1 Ready node, and the LB controller pods are running.

## Step 6: Ship the app manually first (1 hour)
Before automating, do the whole flow by hand once, from this app repo:
```bash
docker build -t <ecr>/preview-app:manual app/
docker push <ecr>/preview-app:manual
helm upgrade --install demo chart/preview-app -n demo --create-namespace \
  --set image.repository=<ecr>/preview-app --set image.tag=manual \
  --set env.name=demo --set basePath=/demo --set ingress.enabled=true
```
**Done when:** `http://<alb-dns>/demo/` shows the app page. The ALB DNS name is in `kubectl get ingress -n demo`.

## Step 7: Per-PR infrastructure with Terraform (one evening, about $0)
- [ ] `envs/preview` (infra repo), taking the variable `pr_number`. It creates:
  - the S3 bucket `eks-lab-pr-<N>-<account-id>`, with `force_destroy = true`;
  - the IAM role `pr-<N>-app`, with the boundary, allowed only `s3:GetObject`, `PutObject` and `ListBucket` on **that** bucket;
  - `aws_eks_pod_identity_association`: namespace `pr-<N>`, service account `preview-app` → that role;
  - the Kubernetes namespace `pr-<N>`, with a ResourceQuota (the Kubernetes provider uses the cluster's endpoint and token).
- [ ] State key: `preview/pr-<N>.tfstate`. Pass it at init with `-backend-config="key=preview/pr-<N>.tfstate"`.
- [ ] Tag everything `pr=<N>`, `env=preview`.

**Done when:** running it by hand with `pr_number=1` creates everything, the app's notes page saves notes to the PR's bucket, and `destroy` removes it all.

## Step 8: The pipeline, the core of the project (one or two evenings)
**In the infra repo:** write two **reusable** workflows (`on: workflow_call`).
- [ ] `.github/workflows/preview.yml`:
  1. Assume `gha-preview` with `aws-actions/configure-aws-credentials`, using the `ci-preview` key the caller passed (`secrets: inherit`). In `oidc` mode, this would use `id-token: write` instead. See [CI-AUTHENTICATION.md](CI-AUTHENTICATION.md).
  2. Check out the **caller** (the app repo) and the infra repo, in a subfolder.
  3. Build the image from `app/` and push it, tagged with the commit SHA.
  4. `terraform apply` in `envs/preview` with `pr_number = github.event.number`.
  5. `helm upgrade --install pr-<N> chart/preview-app -n pr-<N>` with the image, `env.name=pr-<N>`, `basePath=/pr-<N>`, `notesBucket=<bucket>`, `gitSha=<sha>`.
  6. Comment the preview URL on the PR.
- [ ] `.github/workflows/teardown.yml`: `helm uninstall`, then `terraform destroy`, then delete the state object.
- [ ] `concurrency: preview-${{ github.event.number }}`, so two runs of the same PR never apply at the same time.
- [ ] `apply.yml`: applies `envs/platform` on merge to the infra repo's `main`, as `gha-infra-apply`.

**In the app repo:** two thin callers, about 10 lines each. There's an example in the [infra README](https://github.com/elad1122/eks-preview-lab-infra#the-contract-with-the-app-repo).
- [ ] `.github/workflows/preview.yml` on `pull_request: [opened, synchronize, reopened]` → `uses: elad1122/eks-preview-lab-infra/.github/workflows/preview.yml@main`
- [ ] `.github/workflows/teardown.yml` on `pull_request: [closed]` (merged **or** not) → `uses: .../teardown.yml@main`

**Done when:**
- open a PR → a URL appears in about 3 minutes;
- push again → the page shows the new commit;
- close the PR → nothing tagged `pr=<N>` is left.

## Step 9: Guardrails and polish (one evening)
- [ ] `reaper.yml` (infra repo): a scheduled workflow, every night, that destroys `pr-*` environments whose PR is closed or older than 24 hours.
- [ ] `tflint` and `checkov` in the infra repo's `infra-ci.yml`.
- [ ] Tag the infra repo `v1`, and switch the app repo's callers from `@main` to `@v1`. `terraform fmt -check` and `validate` too.
- [ ] Tighten `gha-apply` with **IAM Access Analyzer policy generation**, based on what CloudTrail saw it use.
- [ ] README: architecture diagram, the cost trade-offs table above, and a GIF of a PR going from opened to preview to closed.
- [ ] **Update your CV wording** to match what you built. Examples:
  - "Remote state with S3 native locking (migrated from DynamoDB)."
  - "CI authentication designed for GitHub OIDC (a switchable Terraform module). Run with a least-privilege assume-role-only CI user in an account without identity-provider support."

  Be ready to explain the OIDC trust policy (`aud`, `sub`, `job_workflow_ref`) *and* why the lab used the replacement.

---

## Session routine (every time)
```bash
aws login --remote                       # paste the link into the Chrome window that's signed in to the console
cd eks-preview-lab-infra/envs/platform && terraform apply  # about 12–15 minutes for EKS
# ... work ...
terraform destroy                        # before you stop. Do not skip.
```
