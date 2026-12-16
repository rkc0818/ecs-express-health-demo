---
title: "From Zero to Full-Stack on AWS: Deploying React, Cognito, and ARM64 FastAPI with Amazon ECS Express Mode"
subtitle: "A step-by-step CloudFormation guide to connecting AWS Amplify Hosting and Amazon Cognito to a low-cost Graviton Fargate backend—without the usual ALB and VPC boilerplate."
seo_title: "Deploy React, Cognito & FastAPI with Amazon ECS Express Mode"
seo_description: "Learn how to deploy a full-stack React, Amazon Cognito, and ARM64 FastAPI app using Amazon ECS Express Mode and AWS CloudFormation on a low-cost Fargate setup."
difficulty: "Intermediate (200-300)"
reading_time: "10 min"
medium_tags:
  - AWS
  - Cloud Computing
  - Docker
  - Python
  - DevOps
builder_center_tags:
  - amazon-ecs
  - aws-fargate
  - aws-amplify
  - amazon-cognito
  - aws-cloudformation
  - containers
  - graviton
  - python
---

# From Zero to Full-Stack on AWS: Deploying React, Cognito, and ARM64 FastAPI with Amazon ECS Express Mode

*A step-by-step CloudFormation guide to connecting AWS Amplify Hosting and Amazon Cognito to a low-cost Graviton Fargate backend—without the usual ALB and VPC boilerplate.*

Deploying a containerized backend on AWS has traditionally come with a familiar "infrastructure tax." Before you can serve a single `GET` request over HTTPS, you have to wire up a VPC, subnets, security groups, an Application Load Balancer (ALB), AWS Certificate Manager (ACM) certificates, target groups, IAM roles, and auto-scaling policies.

**Amazon ECS Express Mode** changes that equation. Designed for web applications and APIs, ECS Express Mode (`AWS::ECS::ExpressGatewayService` in CloudFormation) takes a container image and a port, then automatically provisions and configures the underlying Fargate compute, HTTPS load balancer, TLS certificate, auto-scaling rules, and CloudWatch logging—with zero extra control-plane fees and zero lock-in. Every resource lives transparently inside your AWS account.

In this hands-on guide, we will build and deploy an end-to-end, authenticated **AWS Regional Service Health Dashboard** using a single monorepo and one CloudFormation template:
* **Frontend:** React (Vite) hosted on **AWS Amplify Hosting** from a monorepo subfolder (`frontend/`)
* **Authentication:** **Amazon Cognito** User Pool issuing JWTs
* **Backend:** Python **FastAPI** running on **ARM64 (AWS Graviton)** Fargate via **Amazon ECS Express Mode**
* **CI/CD:** Automated `ARM64` container builds and rolling ECS Express deployments via **GitHub Actions**

> **Prerequisites:** An AWS account with permissions to create IAM, ECS, ECR, Cognito, and Amplify resources; AWS CLI v2 configured locally; Docker Desktop (with `buildx` for `linux/arm64`); and a GitHub account with a Personal Access Token (`repo` scope).

---

## Architecture Overview

![Architecture diagram showing user browser connecting to AWS Amplify Hosting and Amazon Cognito, sending JWT-authenticated API requests to an ARM64 FastAPI container on Amazon ECS Express Mode, which queries the AWS Service Health RSS feed.](./architecture-diagram.png)
*End-to-end request flow: React on AWS Amplify authenticates via Cognito and calls an ARM64 FastAPI service provisioned by Amazon ECS Express Mode.*

Here is how a request flows through the system from login to API response:

1. **Frontend Delivery:** The user loads the React Single-Page Application (SPA) from the generic Amplify URL (`https://main.<app-id>.amplifyapp.com`).
2. **Authentication:** The Amplify UI `<Authenticator>` component signs the user in against a local **Amazon Cognito User Pool**, receiving an `idToken` (JWT).
3. **Authenticated API Request:** React attaches `Authorization: Bearer <JWT>` and calls the HTTPS endpoint automatically provisioned by ECS Express Mode.
4. **ALB to ARM64 Container:** The ECS Express ALB terminates TLS and forwards traffic to our FastAPI container running on a low-cost **0.25 vCPU / 512 MiB ARM64 Fargate** task.
5. **Stateless JWT Verification & Data Fetch:** FastAPI validates the token signature against Cognito's public JWKS endpoint using `PyJWT`, verifies the CORS origin, and fetches live regional status events from the public AWS Service Health feed.

---

## Three Design Decisions That Keep Costs Low & Deployment Clean

Before diving into the code, three architectural choices make this setup practical for real-world prototypes and developer accounts:

> **1. Verifying Cognito JWTs Inside FastAPI:** Unlike Amazon API Gateway, which offers built-in Cognito authorizers, ECS Express Mode places your container directly behind an Application Load Balancer. Validating the Cognito JWT inside FastAPI (`PyJWT` + `PyJWKClient`) takes ~20 lines of code, caches Cognito's public signing keys in memory, and keeps your API completely portable across container environments.

> **2. Querying the Public AWS Health RSS Feed:** AWS offers a programmatic `health` API via `boto3`, but calling it requires an AWS Business Support+ or Enterprise Support plan. To ensure anyone can run this demo on a standard AWS account without extra support charges, our `/api/aws-health` endpoint parses the public **AWS Service Health Dashboard** feed (`https://status.aws.amazon.com/rss/all.rss`) and filters events for the deployment region (`AWS_REGION`).

> **3. ARM64 Graviton + Lowest-Tier Fargate Sizing:** Setting `Cpu: '256'` (0.25 vCPU), `Memory: '512'` (0.5 GB), and `CpuArchitecture: ARM64` on `AWS::ECS::ExpressGatewayService` puts the container on the lowest Fargate pricing tier while saving roughly 20% compared to `x86_64`.

---

## Repository Structure

Our monorepo keeps frontend, backend, infrastructure, and CI/CD cleanly separated:

```text
ecs-express-health-demo/
├── .github/
│   └── workflows/
│       └── deploy-backend.yml # Automated ARM64 build & ECS Express deploy
├── frontend/                  # React + Vite + Amplify UI
│   ├── package.json
│   ├── vite.config.js
│   ├── index.html
│   └── src/
│       ├── main.jsx
│       └── App.jsx
├── backend/                   # Python FastAPI + Cognito JWT Auth
│   ├── Dockerfile
│   ├── requirements.txt
│   └── main.py
└── infra/
    └── template.yaml          # Unified CloudFormation template
```

---

## Step 1: The FastAPI Backend (`backend/main.py`)

Our backend exposes two routes:
* `GET /health`: An **unauthenticated** endpoint that the ECS Express Mode ALB pings to verify container health. (If this endpoint required a JWT, the ALB would receive `401 Unauthorized` and terminate the task.)
* `GET /api/aws-health`: A **protected** endpoint requiring a valid Cognito JWT.

```python
import os
import xml.etree.ElementTree as ET
import httpx
import jwt
from jwt import PyJWKClient
from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware

app = FastAPI(title="AWS Regional Health API on ECS Express")

FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "*")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_ORIGIN] if FRONTEND_ORIGIN != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["Authorization", "Content-Type"],
)

AWS_REGION = os.getenv("AWS_REGION", "ap-southeast-1")
USER_POOL_ID = os.getenv("COGNITO_USER_POOL_ID")
APP_CLIENT_ID = os.getenv("COGNITO_APP_CLIENT_ID")

JWKS_URL = f"https://cognito-idp.{AWS_REGION}.amazonaws.com/{USER_POOL_ID}/.well-known/jwks.json"
ISSUER = f"https://cognito-idp.{AWS_REGION}.amazonaws.com/{USER_POOL_ID}"

jwks_client = PyJWKClient(JWKS_URL)
security = HTTPBearer()


def verify_cognito_token(credentials: HTTPAuthorizationCredentials = Depends(security)):
    token = credentials.credentials
    try:
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=APP_CLIENT_ID,
            issuer=ISSUER,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired Cognito token: {exc}",
        )


@app.get("/health")
def health_check():
    return {"status": "ok", "region": AWS_REGION}


@app.get("/api/aws-health")
async def get_regional_aws_health(user: dict = Depends(verify_cognito_token)):
    feed_url = "https://status.aws.amazon.com/rss/all.rss"
    regional_events = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        resp = await client.get(feed_url)
        resp.raise_for_status()

    root = ET.fromstring(resp.text)
    for item in root.findall("./channel/item"):
        title = item.findtext("title", "")
        pub_date = item.findtext("pubDate", "")
        description = item.findtext("description", "")
        if AWS_REGION.lower() in title.lower() or AWS_REGION.lower() in description.lower():
            regional_events.append({
                "title": title,
                "published": pub_date,
                "summary": description,
            })

    return {
        "region": AWS_REGION,
        "authenticated_user": user.get("email") or user.get("cognito:username"),
        "status": "OPERATIONAL" if not regional_events else "ACTIVE_EVENTS",
        "event_count": len(regional_events),
        "events": regional_events[:10],
    }
```

---

## Step 2: The React Frontend (`frontend/src/App.jsx`)

Using `@aws-amplify/ui-react`, we get full sign-up, email verification, and sign-in flows out of the box. Once authenticated, `fetchAuthSession()` grabs the Cognito `idToken` and passes it to our ECS Express backend:

```jsx
import { useEffect, useState } from 'react';
import { Amplify } from 'aws-amplify';
import { fetchAuthSession } from 'aws-amplify/auth';
import { Authenticator } from '@aws-amplify/ui-react';
import '@aws-amplify/ui-react/styles.css';

Amplify.configure({
  Auth: {
    Cognito: {
      userPoolId: import.meta.env.VITE_USER_POOL_ID,
      userPoolClientId: import.meta.env.VITE_USER_POOL_CLIENT_ID,
    },
  },
});

const API_URL = import.meta.env.VITE_API_URL;

function HealthDashboard({ signOut, user }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const loadHealth = async () => {
    setLoading(true);
    setError('');
    try {
      const session = await fetchAuthSession();
      const token = session.tokens?.idToken?.toString();
      const res = await fetch(`${API_URL}/api/aws-health`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setData(await res.json());
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadHealth();
  }, []);

  return (
    <div style={{ maxWidth: 720, margin: '2rem auto', fontFamily: 'sans-serif' }}>
      <header style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        <h2>AWS Regional Health (ECS Express Demo)</h2>
        <button onClick={signOut}>Sign Out ({user?.signInDetails?.loginId})</button>
      </header>
      <button onClick={loadHealth} disabled={loading}>
        {loading ? 'Checking...' : 'Refresh Regional Status'}
      </button>
      {error && <p style={{ color: 'red' }}>Error: {error}</p>}
      {data && (
        <div style={{ marginTop: '1rem', padding: '1rem', border: '1px solid #ccc', borderRadius: 8 }}>
          <p><strong>Region:</strong> {data.region}</p>
          <p><strong>Overall Status:</strong> {data.status}</p>
          <p><strong>Recent Regional Events:</strong> {data.event_count}</p>
          {data.events.length === 0 ? (
            <p>All AWS services in {data.region} are operating normally.</p>
          ) : (
            <ul>
              {data.events.map((ev, idx) => (
                <li key={idx}>
                  <strong>{ev.title}</strong> ({ev.published})<br />
                  <small>{ev.summary}</small>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <Authenticator>
      {({ signOut, user }) => <HealthDashboard signOut={signOut} user={user} />}
    </Authenticator>
  );
}
```

---

## Step 3: CloudFormation Highlights & Two Gotchas Solved

Managing the entire stack in `infra/template.yaml` introduces two classic Infrastructure-as-Code challenges—both solved cleanly in the template:

1. **The ECR Chicken-and-Egg Problem:** `AWS::ECS::ExpressGatewayService` pulls your container image immediately during creation. If the ECR repository is created in the same stack and is still empty, the deployment fails. We solve this with a `DeployBackendService` parameter (`false` on Pass 1 to provision ECR, Cognito, and Amplify; `true` on Pass 2 once the ARM64 image is pushed).
2. **Amplify Monorepo Subfolder Builds:** When deploying an Amplify app from a subfolder (`frontend/`) via CloudFormation, setting `appRoot: frontend` inside the `BuildSpec` alone is not enough. You must also pass `AMPLIFY_MONOREPO_APP_ROOT=frontend` in `EnvironmentVariables` so Amplify locates `package.json` and `node_modules` properly.

Here is the core `AWS::ECS::ExpressGatewayService` resource definition:

```yaml
  BackendExpressService:
    Type: AWS::ECS::ExpressGatewayService
    Condition: ShouldDeployService
    DependsOn:
      - EcsExpressExecutionRole
      - EcsExpressInfrastructureRole
    Properties:
      ServiceName: !Sub '${ProjectName}-api'
      Cpu: '256'
      Memory: '512'
      CpuArchitecture: ARM64
      HealthCheckPath: '/health'
      ExecutionRoleArn: !GetAtt EcsExpressExecutionRole.Arn
      InfrastructureRoleArn: !GetAtt EcsExpressInfrastructureRole.Arn
      ScalingTarget:
        MinTaskCount: 1
        MaxTaskCount: 2
        AutoScalingMetric: AVERAGE_CPU
        AutoScalingTargetValue: 70
      PrimaryContainer:
        Image: !Sub '${BackendEcrRepository.RepositoryUri}:${ImageTag}'
        ContainerPort: 8000
        Environment:
          - Name: AWS_REGION
            Value: !Ref AWS::Region
          - Name: COGNITO_USER_POOL_ID
            Value: !Ref CognitoUserPool
          - Name: COGNITO_APP_CLIENT_ID
            Value: !Ref CognitoUserPoolClient
          - Name: FRONTEND_ORIGIN
            Value: !Sub 'https://${GitBranchName}.${AmplifyApp.DefaultDomain}'
```

Notice how `FRONTEND_ORIGIN` is automatically populated with the Amplify domain, while Amplify's `VITE_API_URL` receives `https://${BackendExpressService.Endpoint}`—eliminating manual URL copy-pasting between frontend and backend.

---

## Step 4: Deploying End-to-End

> **Cost Notice:** While running, the Application Load Balancer and `0.25 vCPU / 512 MiB` ARM64 Fargate task cost approximately **$0.03–$0.04/hour**. Run `aws cloudformation delete-stack` immediately after completing the walkthrough to avoid ongoing charges.

Push the repository to GitHub, then run the following commands from your terminal:

```bash
REGION=ap-southeast-1
STACK_NAME=ecs-express-health-demo

# 1. Pass 1: Provision ECR, Cognito, and Amplify Hosting
aws cloudformation deploy \
  --stack-name $STACK_NAME \
  --template-file infra/template.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --region $REGION \
  --parameter-overrides \
    DeployBackendService=false \
    FrontendSubfolder=frontend \
    GitHubRepoUrl=https://github.com/<your-username>/<your-repo> \
    GitHubAccessToken=<your-github-pat>

# 2. Build and push the ARM64 FastAPI image to ECR
ECR_URI=$(aws cloudformation describe-stacks \
  --stack-name $STACK_NAME \
  --query "Stacks[0].Outputs[?OutputKey=='EcrRepositoryUri'].OutputValue" \
  --output text --region $REGION)

aws ecr get-login-password --region $REGION | docker login --username AWS --password-stdin ${ECR_URI%/*}

cd backend
docker build --platform linux/arm64 -t $ECR_URI:latest .
docker push $ECR_URI:latest
cd ..

# 3. Pass 2: Launch the ARM64 ECS Express Service and wire its URL into Amplify
aws cloudformation deploy \
  --stack-name $STACK_NAME \
  --template-file infra/template.yaml \
  --capabilities CAPABILITY_NAMED_IAM \
  --region $REGION \
  --parameter-overrides \
    DeployBackendService=true \
    FrontendSubfolder=frontend \
    GitHubRepoUrl=https://github.com/<your-username>/<your-repo> \
    GitHubAccessToken=<your-github-pat>

# 4. Trigger the Amplify frontend build with the live VITE_API_URL
APP_ID=$(aws amplify list-apps --query "apps[?name=='ecs-express-health-demo-frontend'].appId" --output text --region $REGION)
aws amplify start-job --app-id $APP_ID --branch-name main --job-type RELEASE --region $REGION
```

---

## Step 5 (Optional): Automating Backend Builds with GitHub Actions

While AWS Amplify automatically rebuilds the React frontend whenever changes land in `frontend/`, updating the FastAPI container requires pushing a new `ARM64` image to Amazon ECR and triggering a rolling deployment in ECS Express Mode.

To automate this without storing long-lived AWS access keys in GitHub, we can add a GitHub Actions workflow using **OpenID Connect (OIDC)** and GitHub's native ARM64 runners (`ubuntu-24.04-arm`) so Graviton images build natively without slow QEMU emulation.

### `.github/workflows/deploy-backend.yml`

```yaml
name: Build and Deploy ARM64 Backend to ECS Express

on:
  push:
    branches:
      - main
    paths:
      - 'backend/**'
      - '.github/workflows/deploy-backend.yml'
  workflow_dispatch:

permissions:
  id-token: write   # Required for keyless AWS OIDC authentication
  contents: read

env:
  AWS_REGION: ap-southeast-1
  ECR_REPOSITORY: ecs-express-health-demo-api
  ECS_SERVICE_NAME: ecs-express-health-demo-api

jobs:
  deploy:
    name: Build ARM64 Image & Update ECS Express Service
    runs-on: ubuntu-24.04-arm

    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Configure AWS credentials via OIDC
        uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: ${{ secrets.AWS_GITHUB_ACTIONS_ROLE_ARN }}
          aws-region: ${{ env.AWS_REGION }}

      - name: Login to Amazon ECR
        id: login-ecr
        uses: aws-actions/amazon-ecr-login@v2

      - name: Build, tag, and push ARM64 image to Amazon ECR
        env:
          ECR_REGISTRY: ${{ steps.login-ecr.outputs.registry }}
          IMAGE_TAG: ${{ github.sha }}
        run: |
          docker build -t $ECR_REGISTRY/$ECR_REPOSITORY:$IMAGE_TAG -t $ECR_REGISTRY/$ECR_REPOSITORY:latest ./backend
          docker push $ECR_REGISTRY/$ECR_REPOSITORY:$IMAGE_TAG
          docker push $ECR_REGISTRY/$ECR_REPOSITORY:latest

      - name: Trigger new ECS Express deployment
        run: |
          CLUSTER_ARN=$(aws ecs describe-express-gateway-service \
            --service-arn arn:aws:ecs:${{ env.AWS_REGION }}:$(aws sts get-caller-identity --query Account --output text):service/default/${{ env.ECS_SERVICE_NAME }} \
            --query "service.cluster" --output text 2>/dev/null || echo "default")

          aws ecs update-service \
            --cluster "$CLUSTER_ARN" \
            --service "${{ env.ECS_SERVICE_NAME }}" \
            --force-new-deployment \
            --region "${{ env.AWS_REGION }}"
```

> **How It Works:** Because `AWS::ECS::ExpressGatewayService` points to the `:latest` image tag in ECR, pushing a fresh `:latest` build and running `aws ecs update-service --force-new-deployment` triggers a zero-downtime rolling replacement of your Fargate task—complete with automated rollback if the `/health` check fails.

### Setting Up the GitHub OIDC Trust in AWS
1. Create an IAM OIDC Identity Provider for `https://token.actions.githubusercontent.com` (audience: `sts.amazonaws.com`).
2. Create an IAM Role scoped to `repo:<your-username>/ecs-express-health-demo:ref:refs/heads/main` with permissions to push images to `ecs-express-health-demo-api` in ECR and call `ecs:UpdateService` / `ecs:DescribeExpressGatewayService`.
3. Store the resulting Role ARN in your GitHub repository under **Settings → Secrets and variables → Actions** as `AWS_GITHUB_ACTIONS_ROLE_ARN`.

---

## Testing & Inspecting What ECS Express Built

Once the Amplify build finishes, open your `FrontendUrl` from the CloudFormation Outputs tab:
1. Create an account via the Cognito sign-up screen and verify your email code.
2. Once logged in, the dashboard automatically sends a `GET` request with your Cognito JWT to `/api/aws-health` and renders the live status of your AWS region.
3. Open the **EC2 → Load Balancers**, **Certificate Manager**, and **ECS** consoles in AWS. You will see the ALB, ACM certificate, target group, security groups, and Fargate service created on your behalf—completely accessible if you ever need to customize listener rules or inspect metrics.

---

## Cost & Clean-Up

While running, an Application Load Balancer plus a single `0.25 vCPU / 512 MiB` ARM64 Fargate task costs roughly **$0.03–$0.04 per hour** (or around **$22–$26/month** if left running 24/7). Amplify Hosting and Cognito fall well within AWS Free Tier limits for demos.

When you finish testing, tear down every resource—including the ECR images—with one command (enabled by `EmptyOnDelete: true` in our template):

```bash
aws cloudformation delete-stack --stack-name ecs-express-health-demo --region $REGION
```

---

## Conclusion

Amazon ECS Express Mode removes the heavy boilerplate of deploying containerized APIs on AWS without hiding the underlying infrastructure. Paired with AWS Amplify Hosting, Amazon Cognito, GitHub Actions, and ARM64 Fargate, you can take a full-stack application from a local monorepo to a TLS-secured, auto-scaling cloud deployment in minutes.
