"""
Idempotent, cost-optimized AWS deployment script for RideMesh (eu-north-1).

Usage:
    python infra/deploy.py [--alert-email you@example.com]
"""

from __future__ import annotations

import argparse
import io
import json
import secrets
import string
import sys
import time
import zipfile
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "eu-north-1"
PREFIX = "ridemesh"
ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
STATE_FILE = Path(__file__).resolve().parent / "deploy_state.local.json"


def _zip_backend() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for py_file in BACKEND_DIR.glob("*.py"):
            if py_file.name == "local_server.py":
                continue
            zf.write(py_file, arcname=py_file.name)
    return buf.getvalue()


def _random_demo_password() -> str:
    chars = string.ascii_letters + string.digits
    return "Rm!" + "".join(secrets.choice(chars) for _ in range(10)) + "9"


def ensure_dynamodb(region: str) -> str:
    ddb = boto3.client("dynamodb", region_name=region)
    table_name = f"{PREFIX}-data"
    try:
        ddb.describe_table(TableName=table_name)
        print(f"[OK] DynamoDB table exists: {table_name}")
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        print(f"[+] Creating DynamoDB table (Always-Free 5 RCU/5 WCU): {table_name}")
        ddb.create_table(
            TableName=table_name,
            AttributeDefinitions=[
                {"AttributeName": "PK", "AttributeType": "S"},
                {"AttributeName": "SK", "AttributeType": "S"},
                {"AttributeName": "GSI1PK", "AttributeType": "S"},
                {"AttributeName": "GSI1SK", "AttributeType": "S"},
            ],
            KeySchema=[
                {"AttributeName": "PK", "KeyType": "HASH"},
                {"AttributeName": "SK", "KeyType": "RANGE"},
            ],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "GSI1",
                    "KeySchema": [
                        {"AttributeName": "GSI1PK", "KeyType": "HASH"},
                        {"AttributeName": "GSI1SK", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                    "ProvisionedThroughput": {"ReadCapacityUnits": 5, "WriteCapacityUnits": 5},
                }
            ],
            ProvisionedThroughput={"ReadCapacityUnits": 5, "WriteCapacityUnits": 5},
        )
        ddb.get_waiter("table_exists").wait(TableName=table_name)

    sys.path.insert(0, str(BACKEND_DIR))
    from storage import seed_dynamodb_if_empty

    seeded = seed_dynamodb_if_empty(table_name, region)
    if seeded:
        print(f"[+] Seeded {seeded} initial KIIT term-break rides into {table_name}")
    return table_name


def ensure_s3_bucket(region: str, bucket_name: str) -> str:
    s3 = boto3.client("s3", region_name=region)
    try:
        s3.head_bucket(Bucket=bucket_name)
        print(f"[OK] S3 bucket exists: {bucket_name}")
    except ClientError:
        print(f"[+] Creating private S3 bucket: {bucket_name}")
        s3.create_bucket(
            Bucket=bucket_name,
            CreateBucketConfiguration={"LocationConstraint": region},
        )
        s3.put_public_access_block(
            Bucket=bucket_name,
            PublicAccessBlockConfiguration={
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        )
    return bucket_name


def ensure_sqs_sns(region: str, alert_email: str | None) -> tuple[str, str, str]:
    sqs = boto3.client("sqs", region_name=region)
    sns = boto3.client("sns", region_name=region)

    q_name = f"{PREFIX}-events"
    q_url = sqs.create_queue(QueueName=q_name)["QueueUrl"]
    q_arn = sqs.get_queue_attributes(QueueUrl=q_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    print(f"[OK] SQS queue ready: {q_name}")

    topic_arn = sns.create_topic(Name=f"{PREFIX}-alerts")["TopicArn"]
    print(f"[OK] SNS topic ready: {PREFIX}-alerts")
    if alert_email:
        sns.subscribe(TopicArn=topic_arn, Protocol="email", Endpoint=alert_email)
        print(f"[+] Subscribed {alert_email} to SNS alerts (confirm via email)")
    return q_url, q_arn, topic_arn


def ensure_location_calculator(region: str) -> str:
    loc = boto3.client("location", region_name=region)
    calc_name = f"{PREFIX}-route-calc"
    try:
        loc.describe_route_calculator(CalculatorName=calc_name)
        print(f"[OK] Location RouteCalculator exists: {calc_name}")
        return calc_name
    except ClientError:
        pass
    try:
        loc.create_route_calculator(
            CalculatorName=calc_name,
            DataSource="Esri",
            Description="RideMesh Bhubaneswar corridor distance and ETA",
        )
        print(f"[+] Created Amazon Location RouteCalculator: {calc_name}")
        return calc_name
    except ClientError as exc:
        print(f"[WARN] Location RouteCalculator skipped ({exc.response['Error']['Code']}); using fallback")
        return ""


def ensure_cognito(region: str) -> tuple[str, str, list[dict[str, str]]]:
    cog = boto3.client("cognito-idp", region_name=region)
    pool_name = f"{PREFIX}-campus-users"
    pool_id = None
    for page in cog.list_pools(MaxResults=50).get("UserPools", []):
        if page["Name"] == pool_name:
            pool_id = page["Id"]
            break

    if not pool_id:
        print(f"[+] Creating Cognito User Pool: {pool_name}")
        resp = cog.create_user_pool(
            PoolName=pool_name,
            UsernameAttributes=["email"],
            AutoVerifiedAttributes=["email"],
            Schema=[
                {"Name": "name", "AttributeDataType": "String", "Mutable": True},
                {"Name": "hostel", "AttributeDataType": "String", "Mutable": True},
            ],
            Policies={
                "PasswordPolicy": {
                    "MinimumLength": 8,
                    "RequireUppercase": True,
                    "RequireLowercase": True,
                    "RequireNumbers": True,
                    "RequireSymbols": False,
                }
            },
        )
        pool_id = resp["UserPool"]["Id"]
    else:
        print(f"[OK] Cognito User Pool exists: {pool_id}")

    clients = cog.list_user_pool_clients(UserPoolId=pool_id, MaxResults=20).get("UserPoolClients", [])
    client_id = None
    for c in clients:
        if c["ClientName"] == f"{PREFIX}-web-client":
            client_id = c["ClientId"]
            break
    if not client_id:
        c_resp = cog.create_user_pool_client(
            UserPoolId=pool_id,
            ClientName=f"{PREFIX}-web-client",
            GenerateSecret=False,
            ExplicitAuthFlows=["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"],
        )
        client_id = c_resp["UserPoolClient"]["ClientId"]

    demo_specs = [
        ("aarav.2205123@kiit.ac.in", "Aarav Verma", "KP-7", "Aarav (KP-7)"),
        ("ananya.2205488@kiit.ac.in", "Ananya Das", "QC-4", "Ananya (QC-4)"),
    ]
    demo_out = []
    for email, name, hostel, label in demo_specs:
        pwd = _random_demo_password()
        try:
            cog.admin_create_user(
                UserPoolId=pool_id,
                Username=email,
                UserAttributes=[
                    {"Name": "email", "Value": email},
                    {"Name": "email_verified", "Value": "true"},
                    {"Name": "name", "Value": name},
                    {"Name": "custom:hostel", "Value": hostel},
                ],
                MessageAction="SUPPRESS",
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] != "UsernameExistsException":
                raise
        cog.admin_set_user_password(UserPoolId=pool_id, Username=email, Password=pwd, Permanent=True)
        demo_out.append({"email": email, "name": name, "hostel": hostel, "label": label, "password": pwd})

    print(f"[OK] Cognito App Client ready: {client_id}")
    return pool_id, client_id, demo_out


def ensure_iam_role(
    region: str,
    account_id: str,
    table_name: str,
    q_arn: str,
    topic_arn: str,
    receipts_bucket: str,
    calc_name: str,
) -> str:
    iam = boto3.client("iam")
    role_name = f"{PREFIX}-lambda-role"
    trust = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }
    try:
        role_arn = iam.get_role(RoleName=role_name)["Role"]["Arn"]
        print(f"[OK] IAM Role exists: {role_name}")
    except ClientError:
        role_arn = iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        print(f"[+] Created IAM Role: {role_name}")
        time.sleep(8)

    resources = [
        f"arn:aws:dynamodb:{region}:{account_id}:table/{table_name}",
        f"arn:aws:dynamodb:{region}:{account_id}:table/{table_name}/index/*",
        q_arn,
        topic_arn,
        f"arn:aws:s3:::{receipts_bucket}/*",
    ]
    if calc_name:
        resources.append(f"arn:aws:geo:{region}:{account_id}:route-calculator/{calc_name}")

    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents"],
                "Resource": f"arn:aws:logs:{region}:{account_id}:log-group:/aws/lambda/{PREFIX}-*:*",
            },
            {
                "Effect": "Allow",
                "Action": [
                    "dynamodb:GetItem",
                    "dynamodb:PutItem",
                    "dynamodb:UpdateItem",
                    "dynamodb:Query",
                    "sqs:SendMessage",
                    "sqs:ReceiveMessage",
                    "sqs:DeleteMessage",
                    "sqs:GetQueueAttributes",
                    "sns:Publish",
                    "s3:PutObject",
                    "geo:CalculateRoute",
                ],
                "Resource": resources,
            },
        ],
    }
    iam.put_role_policy(
        RoleName=role_name,
        PolicyName=f"{PREFIX}-least-privilege",
        PolicyDocument=json.dumps(policy),
    )
    return role_arn


def ensure_lambda(
    region: str,
    fn_name: str,
    handler: str,
    role_arn: str,
    zip_bytes: bytes,
    env_vars: dict[str, str],
) -> str:
    lam = boto3.client("lambda", region_name=region)
    logs = boto3.client("logs", region_name=region)
    log_group = f"/aws/lambda/{fn_name}"
    try:
        logs.create_log_group(logGroupName=log_group)
    except ClientError:
        pass
    logs.put_retention_policy(logGroupName=log_group, retentionInDays=7)

    try:
        existing = lam.get_function(FunctionName=fn_name)
        fn_arn = existing["Configuration"]["FunctionArn"]
        lam.update_function_code(FunctionName=fn_name, ZipFile=zip_bytes)
        lam.get_waiter("function_updated_v2").wait(FunctionName=fn_name)
        lam.update_function_configuration(
            FunctionName=fn_name,
            Environment={"Variables": env_vars},
            MemorySize=128,
            Timeout=15,
        )
        print(f"[OK] Updated Lambda: {fn_name}")
        return fn_arn
    except ClientError as exc:
        if exc.response["Error"]["Code"] != "ResourceNotFoundException":
            raise
        for attempt in range(5):
            try:
                resp = lam.create_function(
                    FunctionName=fn_name,
                    Runtime="python3.12",
                    Role=role_arn,
                    Handler=handler,
                    Code={"ZipFile": zip_bytes},
                    Timeout=15,
                    MemorySize=128,
                    Environment={"Variables": env_vars},
                )
                print(f"[+] Created Lambda: {fn_name}")
                return resp["FunctionArn"]
            except ClientError as ce:
                if "cannot be assumed" in str(ce) and attempt < 4:
                    time.sleep(5)
                    continue
                raise
    raise RuntimeError(f"Failed creating {fn_name}")


def ensure_sqs_trigger(region: str, q_arn: str, worker_fn: str) -> None:
    lam = boto3.client("lambda", region_name=region)
    existing = lam.list_event_source_mappings(EventSourceArn=q_arn, FunctionName=worker_fn).get(
        "EventSourceMappings", []
    )
    if not existing:
        lam.create_event_source_mapping(
            EventSourceArn=q_arn,
            FunctionName=worker_fn,
            BatchSize=5,
            Enabled=True,
        )
        print(f"[+] Wired SQS -> {worker_fn}")


def ensure_cloudfront_and_s3_website(region: str, account_id: str, web_bucket: str) -> tuple[str, str]:
    cf = boto3.client("cloudfront")
    s3 = boto3.client("s3", region_name=region)

    oac_name = f"{PREFIX}-s3-oac"
    oac_id = None
    for item in cf.list_origin_access_controls().get("OriginAccessControlList", {}).get("Items", []):
        if item["Name"] == oac_name:
            oac_id = item["Id"]
            break
    if not oac_id:
        oac_id = cf.create_origin_access_control(
            OriginAccessControlConfig={
                "Name": oac_name,
                "SigningProtocol": "sigv4",
                "SigningBehavior": "always",
                "OriginAccessControlOriginType": "s3",
            }
        )["OriginAccessControl"]["Id"]

    origin_domain = f"{web_bucket}.s3.{region}.amazonaws.com"
    dist_id = None
    dist_domain = None
    for d in cf.list_distributions().get("DistributionList", {}).get("Items", []):
        if d.get("Comment") == f"{PREFIX}-web":
            dist_id = d["Id"]
            dist_domain = d["DomainName"]
            break

    if not dist_id:
        resp = cf.create_distribution(
            DistributionConfig={
                "CallerReference": f"{PREFIX}-{int(time.time())}",
                "Comment": f"{PREFIX}-web",
                "Enabled": True,
                "DefaultRootObject": "index.html",
                "Origins": {
                    "Quantity": 1,
                    "Items": [
                        {
                            "Id": "s3-web",
                            "DomainName": origin_domain,
                            "OriginAccessControlId": oac_id,
                            "S3OriginConfig": {"OriginAccessIdentity": ""},
                        }
                    ],
                },
                "DefaultCacheBehavior": {
                    "TargetOriginId": "s3-web",
                    "ViewerProtocolPolicy": "redirect-to-https",
                    "AllowedMethods": {
                        "Quantity": 2,
                        "Items": ["GET", "HEAD"],
                        "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
                    },
                    "Compress": True,
                    # AWS Managed CachingOptimized & SecurityHeadersPolicy
                    "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",
                    "ResponseHeadersPolicyId": "67f7725c-6f97-4210-82d7-5512b31e9d03",
                },
                "CustomErrorResponses": {
                    "Quantity": 2,
                    "Items": [
                        {"ErrorCode": 403, "ResponsePagePath": "/index.html", "ResponseCode": "200", "ErrorCachingMinTTL": 10},
                        {"ErrorCode": 404, "ResponsePagePath": "/index.html", "ResponseCode": "200", "ErrorCachingMinTTL": 10},
                    ],
                },
            }
        )
        dist_id = resp["Distribution"]["Id"]
        dist_domain = resp["Distribution"]["DomainName"]
        print(f"[+] Created CloudFront distribution: https://{dist_domain}")
    else:
        print(f"[OK] CloudFront distribution exists: https://{dist_domain}")

    # Allow ONLY this CloudFront distribution to read the private S3 web bucket
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "AllowCloudFrontServicePrincipalReadOnly",
                "Effect": "Allow",
                "Principal": {"Service": "cloudfront.amazonaws.com"},
                "Action": "s3:GetObject",
                "Resource": f"arn:aws:s3:::{web_bucket}/*",
                "Condition": {
                    "StringEquals": {
                        "AWS:SourceArn": f"arn:aws:cloudfront::{account_id}:distribution/{dist_id}"
                    }
                },
            }
        ],
    }
    s3.delete_public_access_block(Bucket=web_bucket)
    s3.put_public_access_block(
        Bucket=web_bucket,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": False,
            "RestrictPublicBuckets": True,
        },
    )
    s3.put_bucket_policy(Bucket=web_bucket, Policy=json.dumps(policy))
    return dist_id, f"https://{dist_domain}"


def ensure_http_api(
    region: str,
    account_id: str,
    api_fn_arn: str,
    pool_id: str,
    client_id: str,
    allowed_origin: str,
) -> tuple[str, str]:
    apigw = boto3.client("apigatewayv2", region_name=region)
    lam = boto3.client("lambda", region_name=region)
    api_name = f"{PREFIX}-http-api"

    api_id = None
    for item in apigw.get_apis(MaxResults="50").get("Items", []):
        if item["Name"] == api_name:
            api_id = item["ApiId"]
            break

    cors_cfg = {
        "AllowOrigins": [allowed_origin],
        "AllowMethods": ["GET", "POST", "OPTIONS"],
        "AllowHeaders": ["Content-Type", "Authorization"],
        "MaxAge": 3600,
    }
    if not api_id:
        resp = apigw.create_api(Name=api_name, ProtocolType="HTTP", CorsConfiguration=cors_cfg)
        api_id = resp["ApiId"]
        print(f"[+] Created API Gateway HTTP API: {api_id}")
    else:
        apigw.update_api(ApiId=api_id, CorsConfiguration=cors_cfg)
        print(f"[OK] API Gateway HTTP API exists: {api_id}")

    # Integration
    integrations = apigw.get_integrations(ApiId=api_id).get("Items", [])
    integ_id = integrations[0]["IntegrationId"] if integrations else None
    if not integ_id:
        integ_id = apigw.create_integration(
            ApiId=api_id,
            IntegrationType="AWS_PROXY",
            IntegrationUri=api_fn_arn,
            PayloadFormatVersion="2.0",
        )["IntegrationId"]

    # Cognito JWT Authorizer
    auths = apigw.get_authorizers(ApiId=api_id).get("Items", [])
    auth_id = auths[0]["AuthorizerId"] if auths else None
    if not auth_id:
        auth_id = apigw.create_authorizer(
            ApiId=api_id,
            Name="cognito-jwt",
            AuthorizerType="JWT",
            IdentitySource=["$request.header.Authorization"],
            JwtConfiguration={
                "Issuer": f"https://cognito-idp.{region}.amazonaws.com/{pool_id}",
                "Audience": [client_id],
            },
        )["AuthorizerId"]

    routes_spec = [
        ("GET /health", False),
        ("GET /hubs", False),
        ("GET /rides", False),
        ("GET /route-preview", False),
        ("POST /rides", True),
        ("POST /rides/{rideId}/join", True),
        ("POST /rides/{rideId}/requests/{reqId}/approve", True),
        ("POST /rides/{rideId}/requests/{reqId}/reject", True),
        ("GET /my/activity", True),
        ("GET /trips/{rideId}", True),
        ("POST /reports", True),
        ("POST /sos/{rideId}", True),
        ("POST /watchlist", True),
    ]
    existing_routes = {r["RouteKey"]: r["RouteId"] for r in apigw.get_routes(ApiId=api_id).get("Items", [])}
    for key, needs_auth in routes_spec:
        if key in existing_routes:
            continue
        kwargs = {
            "ApiId": api_id,
            "RouteKey": key,
            "Target": f"integrations/{integ_id}",
        }
        if needs_auth:
            kwargs["AuthorizationType"] = "JWT"
            kwargs["AuthorizerId"] = auth_id
        apigw.create_route(**kwargs)

    # Default stage with throttling
    stages = {s["StageName"] for s in apigw.get_stages(ApiId=api_id).get("Items", [])}
    stage_kwargs = {
        "ApiId": api_id,
        "StageName": "$default",
        "AutoDeploy": True,
        "DefaultRouteSettings": {
            "ThrottlingBurstLimit": 20,
            "ThrottlingRateLimit": 10.0,
        },
    }
    if "$default" not in stages:
        apigw.create_stage(**stage_kwargs)
    else:
        apigw.update_stage(**stage_kwargs)

    try:
        lam.add_permission(
            FunctionName=api_fn_arn,
            StatementId=f"{PREFIX}-apigw-invoke",
            Action="lambda:InvokeFunction",
            Principal="apigateway.amazonaws.com",
            SourceArn=f"arn:aws:execute-api:{region}:{account_id}:{api_id}/*/*",
        )
    except ClientError:
        pass

    return api_id, f"https://{api_id}.execute-api.{region}.amazonaws.com"


def upload_frontend_to_s3(
    region: str,
    web_bucket: str,
    dist_id: str,
    api_url: str,
    pool_id: str,
    client_id: str,
    demo_users: list[dict[str, str]],
) -> None:
    s3 = boto3.client("s3", region_name=region)
    cf = boto3.client("cloudfront")
    mime_map = {
        ".html": "text/html; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8",
    }
    for file_path in FRONTEND_DIR.iterdir():
        if not file_path.is_file():
            continue
        if file_path.name == "config.js":
            runtime_cfg = {
                "mode": "aws",
                "region": region,
                "apiBaseUrl": api_url,
                "cognitoClientId": client_id,
                "cognitoUserPoolId": pool_id,
                "demoStudents": demo_users,
            }
            body = f"window.RIDEMESH_CONFIG = {json.dumps(runtime_cfg, indent=2)};\n".encode("utf-8")
        else:
            body = file_path.read_bytes()

        s3.put_object(
            Bucket=web_bucket,
            Key=file_path.name,
            Body=body,
            ContentType=mime_map.get(file_path.suffix, "application/octet-stream"),
            CacheControl="no-cache" if file_path.name in {"index.html", "config.js"} else "public, max-age=3600",
        )
    cf.create_invalidation(
        DistributionId=dist_id,
        InvalidationBatch={"Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(int(time.time()))},
    )
    print(f"[+] Uploaded frontend assets to S3 ({web_bucket}) and invalidated CloudFront cache")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy RideMesh to AWS eu-north-1")
    parser.add_argument("--alert-email", default=None, help="Optional email for SNS safety/match alerts")
    args = parser.parse_args()

    sts = boto3.client("sts", region_name=REGION)
    account_id = sts.get_caller_identity()["Account"]
    print(f"Deploying RideMesh in {REGION} (account ending ...{account_id[-4:]})")

    table_name = ensure_dynamodb(REGION)
    web_bucket = ensure_s3_bucket(REGION, f"{PREFIX}-web-{account_id}")
    receipts_bucket = ensure_s3_bucket(REGION, f"{PREFIX}-receipts-{account_id}")
    q_url, q_arn, topic_arn = ensure_sqs_sns(REGION, args.alert_email)
    calc_name = ensure_location_calculator(REGION)
    pool_id, client_id, demo_users = ensure_cognito(REGION)
    role_arn = ensure_iam_role(REGION, account_id, table_name, q_arn, topic_arn, receipts_bucket, calc_name)

    dist_id, site_url = ensure_cloudfront_and_s3_website(REGION, account_id, web_bucket)
    zip_bytes = _zip_backend()

    api_env = {
        "DYNAMODB_TABLE_NAME": table_name,
        "LOCATION_CALCULATOR_NAME": calc_name,
        "SQS_QUEUE_URL": q_url,
        "SNS_TOPIC_ARN": topic_arn,
        "RECEIPTS_BUCKET_NAME": receipts_bucket,
        "ALLOWED_ORIGIN": site_url,
        "LOCAL_DEV_MODE": "false",
    }
    api_fn_arn = ensure_lambda(REGION, f"{PREFIX}-api", "api_handler.lambda_handler", role_arn, zip_bytes, api_env)
    worker_fn_arn = ensure_lambda(REGION, f"{PREFIX}-worker", "worker_handler.lambda_handler", role_arn, zip_bytes, api_env)
    ensure_sqs_trigger(REGION, q_arn, f"{PREFIX}-worker")

    api_id, api_url = ensure_http_api(REGION, account_id, api_fn_arn, pool_id, client_id, site_url)
    upload_frontend_to_s3(REGION, web_bucket, dist_id, api_url, pool_id, client_id, demo_users)

    state = {
        "region": REGION,
        "siteUrl": site_url,
        "apiUrl": api_url,
        "apiId": api_id,
        "distributionId": dist_id,
        "webBucket": web_bucket,
        "receiptsBucket": receipts_bucket,
        "tableName": table_name,
        "queueUrl": q_url,
        "topicArn": topic_arn,
        "calculatorName": calc_name,
        "userPoolId": pool_id,
        "clientId": client_id,
        "apiLambda": f"{PREFIX}-api",
        "workerLambda": f"{PREFIX}-worker",
        "roleName": f"{PREFIX}-lambda-role",
    }
    STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
    print("\n=== DEPLOYMENT COMPLETE ===")
    print(f"Live URL: {site_url}")
    print(f"API URL:  {api_url}")
    print("Keep running until the night of 16 December, then run: python infra/cleanup.py")


if __name__ == "__main__":
    main()
