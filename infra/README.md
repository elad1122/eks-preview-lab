# infra/: your part

This folder is intentionally empty. Building it is the learning. Follow [docs/PLAN.md](../docs/PLAN.md).

Suggested layout:

```
infra/
├── bootstrap/          # Step 2–3: state bucket, GitHub OIDC provider, gha-* roles, permission boundary
├── modules/
│   ├── vpc/            # Step 4: 2 AZs, public + private subnets, no NAT (cost trade-off)
│   └── eks/            # Step 5: cluster, Spot node group, add-ons, access entries, LB controller
└── envs/
    ├── platform/       # Step 5–6: uses modules/vpc + modules/eks, plus the ECR repo
    └── preview/        # Step 7: one per PR. pr_number → bucket, IAM role, Pod Identity, namespace
```

What the app expects from `envs/preview`. Pass these to `helm upgrade --install`:

| Chart value | Comes from |
|---|---|
| `image.repository` / `image.tag` | ECR repo URL / commit SHA |
| `env.name`, `basePath` | `pr-<N>`, `/pr-<N>` |
| `notesBucket` | The bucket `envs/preview` created |
| `serviceAccount.name` | Must equal the service account in your `aws_eks_pod_identity_association` (default `preview-app`) |
| `ingress.enabled=true` | Needs the AWS Load Balancer Controller from Step 5 |
