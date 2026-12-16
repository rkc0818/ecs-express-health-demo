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
