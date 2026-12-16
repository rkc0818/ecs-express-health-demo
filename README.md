# AWS Regional Health Dashboard — Amazon ECS Express Mode Demo

Full-stack demo deploying:
- **Frontend:** React (Vite) hosted on AWS Amplify Hosting (`frontend/` monorepo subfolder)
- **Authentication:** Amazon Cognito User Pool
- **Backend:** Python FastAPI running on ARM64 (Graviton) AWS Fargate via `AWS::ECS::ExpressGatewayService`
- **CI/CD:** GitHub Actions workflow (`.github/workflows/deploy-backend.yml`) for automated ARM64 ECR builds and ECS Express rolling deployments
- **Blog Assets:** Publication-ready Markdown draft and architecture diagram in `blog/`

## Quick-Start Deployment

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

## Cleanup

```bash
aws cloudformation delete-stack --stack-name ecs-express-health-demo --region $REGION
```
