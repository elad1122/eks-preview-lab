# CI Authentication: OIDC in an Organization, a CI User in This Lab

GitHub Actions needs AWS credentials to build, run `terraform apply` and deploy. There are two ways to provide them:

| | **Target design: organization** | **This lab: replacement** |
|---|---|---|
| How CI logs in | GitHub OIDC → `AssumeRoleWithWebIdentity` | A CI IAM user's access key → `AssumeRole` |
| Long-lived secret in GitHub | ❌ None | ⚠️ One access key per CI user |
| Who creates the identity provider | The **cloud/security team**, in the account baseline | Not available in this account |
| Roles, permissions, boundaries | `gha-infra-plan`, `gha-infra-apply`, `gha-preview` | **The same roles, unchanged** |
| Switching between them | — | One Terraform variable: `ci_auth = "oidc"` or `"iam_user"` |

Everything after the login (the roles, their permissions, the permission boundary and the per-PR environments) is identical in both. Only the **trust policy** of each CI role and the first step of each workflow change.

---

## Part 1: In an organization, the baseline already provides OIDC

In a company with a Landing Zone (AWS Organizations + Control Tower or Account Factory), every new account is created with a **baseline**. The **cloud/security team** owns it, and it usually includes:
- a CloudTrail organization trail, plus GuardDuty and Security Hub;
- SCPs (allowed regions, no IAM users, no leaving the organization);
- **the GitHub OIDC identity provider**: `token.actions.githubusercontent.com` with audience `sts.amazonaws.com`. There is exactly one per account.
- (sometimes) a customized GitHub `sub` claim policy for the whole GitHub organization.

**The platform team doesn't create the provider. It references it:**

```hcl
# The identity provider is part of the account baseline (owned by the cloud/security team).
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

data "aws_iam_policy_document" "trust_infra_apply" {
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["repo:elad1122/eks-preview-lab-infra:ref:refs/heads/main"]
    }
  }
}
```

**The workflow step** (no secrets at all):

```yaml
permissions:
  id-token: write   # lets the job request an OIDC token
  contents: read
steps:
  - uses: aws-actions/configure-aws-credentials@v4
    with:
      role-to-assume: arn:aws:iam::<account-id>:role/gha-infra-apply
      aws-region: eu-north-1
```

[REPOSITORIES.md](REPOSITORIES.md) shows how to make sure only the infra repo's reusable workflows can assume `gha-preview` (`job_workflow_ref` in the `sub` claim).

---

## Part 2: In this lab, the replacement

### Why this is needed
The lab runs in an AWS "new experience" account, which is a member of an AWS-managed organization. In it, **IAM → Identity providers shows "Feature unavailable"** (plan Step 1, Test 3). The only way to unlock it is **"Activate advanced features"**. That requires upgrading to a paid plan, **removes the spend limit**, and **can't be reversed**, so the lab deliberately doesn't do it.

### The replacement: CI IAM users that can only assume roles

```
GitHub secret (access key)                AWS
──────────────────────────                ───
infra repo  ── CI_INFRA key ──▶  IAM user ci-infra    ──AssumeRole──▶ gha-infra-plan / gha-infra-apply
app repo    ── CI_PREVIEW key ─▶ IAM user ci-preview  ──AssumeRole──▶ gha-preview
```

**The rules that keep this safe enough:**
1. **The users have no permissions of their own.** Their only right is `sts:AssumeRole` (plus `sts:TagSession`) on their specific role ARNs. A leaked key is useless without the role, and every action shows up in CloudTrail as the role session.
2. **One user per trust level.** `ci-infra` can't assume `gha-preview`, and `ci-preview` can't assume the infra roles. Its key lives only in the app repo.
3. **The roles are exactly the target-design roles:** same permissions, same `preview-boundary`. Only the trust policy differs.
4. **Short sessions.** Role sessions last 1 hour (`max_session_duration = 3600`).
5. **Protect `apply`** with a GitHub **Environment** (`production`, in the infra repo): `CI_INFRA_*` secrets are *environment* secrets, available only to jobs from `main`, optionally with a required reviewer.
6. **Rotate the keys** every 30–90 days (create a new key → update the GitHub secret → delete the old one). An IAM user can have two keys, so rotation causes no downtime.
7. **No console access** for CI users. In this account type IAM users are programmatic-only anyway.

**What you lose compared with OIDC, and should say so in interviews:**

| OIDC gives you | The CI user gives you |
|---|---|
| No stored secret | A stored secret that must be protected and rotated |
| AWS checks *which repo/branch/workflow* is asking (`sub`, `job_workflow_ref`) | AWS only sees "someone with this key". Repo and branch restrictions are enforced on the **GitHub** side (secret scoping, environments, branch protection). |
| Tokens expire in minutes | Keys never expire until rotated or deleted |

### Terraform: one module, both modes

Write the CI roles once and choose the trust with a variable, so moving to OIDC later is a one-line change:

```hcl
variable "ci_auth" {
  description = "How GitHub Actions authenticates: \"oidc\" (target design) or \"iam_user\" (lab replacement)."
  type        = string
  default     = "iam_user"
  validation {
    condition     = contains(["oidc", "iam_user"], var.ci_auth)
    error_message = "ci_auth must be \"oidc\" or \"iam_user\"."
  }
}

# Lab mode: a CI user with no permissions of its own
resource "aws_iam_user" "ci_preview" {
  count = var.ci_auth == "iam_user" ? 1 : 0
  name  = "ci-preview"
  path  = "/ci/"
}

resource "aws_iam_user_policy" "ci_preview_assume" {
  count = var.ci_auth == "iam_user" ? 1 : 0
  user  = aws_iam_user.ci_preview[0].name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["sts:AssumeRole", "sts:TagSession"]
      Resource = aws_iam_role.gha_preview.arn
    }]
  })
}

# The trust policy switches between the two modes
data "aws_iam_policy_document" "trust_preview" {
  dynamic "statement" {
    for_each = var.ci_auth == "oidc" ? [1] : []
    content {
      actions = ["sts:AssumeRoleWithWebIdentity"]
      principals {
        type        = "Federated"
        identifiers = [data.aws_iam_openid_connect_provider.github[0].arn]
      }
      condition {
        test     = "StringEquals"
        variable = "token.actions.githubusercontent.com:aud"
        values   = ["sts.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "token.actions.githubusercontent.com:sub"
        values   = local.preview_allowed_subs # see REPOSITORIES.md
      }
    }
  }

  dynamic "statement" {
    for_each = var.ci_auth == "iam_user" ? [1] : []
    content {
      actions = ["sts:AssumeRole", "sts:TagSession"]
      principals {
        type        = "AWS"
        identifiers = [aws_iam_user.ci_preview[0].arn]
      }
    }
  }
}

data "aws_iam_openid_connect_provider" "github" {
  count = var.ci_auth == "oidc" ? 1 : 0
  url   = "https://token.actions.githubusercontent.com"
}
```

**Don't create the access key with Terraform.** `aws_iam_access_key` would store the secret in the Terraform state. Create it once in the console (IAM → Users → `ci-preview` → Security credentials → **Create access key** → "Third-party service") and paste it straight into GitHub as a secret.

### The workflow step in lab mode

```yaml
steps:
  - uses: aws-actions/configure-aws-credentials@v4
    with:
      aws-access-key-id: ${{ secrets.CI_PREVIEW_AWS_ACCESS_KEY_ID }}
      aws-secret-access-key: ${{ secrets.CI_PREVIEW_AWS_SECRET_ACCESS_KEY }}
      role-to-assume: arn:aws:iam::<account-id>:role/gha-preview
      role-duration-seconds: 3600
      aws-region: eu-north-1
```

The action first signs in as the user, then assumes the role. All the later steps use the role's temporary credentials.

**With reusable workflows across repos:** a called workflow can't read the infra repo's secrets. The **caller** (the app repo) passes its own secrets with `secrets: inherit`, or by naming them explicitly. That's why the `ci-preview` key lives in the **app** repo.

### Moving to OIDC later
1. Get the identity provider: on an account with advanced features, or from your organization's baseline.
2. Set `ci_auth = "oidc"` and `terraform apply`. The trust policies switch, and the CI users and their policies are destroyed.
3. In the workflows, replace the two `aws-access-key-id` / `aws-secret-access-key` lines with `permissions: id-token: write`.
4. Delete the GitHub secrets.
