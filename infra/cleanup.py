"""
Teardown script for RideMesh AWS resources (run ONLY after 16 December evaluation).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

REGION = "eu-north-1"
PREFIX = "ridemesh"
STATE_FILE = Path(__file__).resolve().parent / "deploy_state.local.json"


def _empty_and_delete_bucket(s3: object, bucket: str) -> None:
    try:
        paginator = s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket):
            objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
            if objs:
                s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})
        s3.delete_bucket(Bucket=bucket)
        print(f"[DEL] S3 bucket: {bucket}")
    except ClientError as exc:
        print(f"[SKIP] S3 {bucket}: {exc.response['Error']['Code']}")


def main() -> None:
    sts = boto3.client("sts", region_name=REGION)
    account_id = sts.get_caller_identity()["Account"]
    state = json.loads(STATE_FILE.read_text(encoding="utf-8")) if STATE_FILE.exists() else {}

    cf = boto3.client("cloudfront")
    s3 = boto3.client("s3", region_name=REGION)
    apigw = boto3.client("apigatewayv2", region_name=REGION)
    lam = boto3.client("lambda", region_name=REGION)
    ddb = boto3.client("dynamodb", region_name=REGION)
    sqs = boto3.client("sqs", region_name=REGION)
    sns = boto3.client("sns", region_name=REGION)
    cog = boto3.client("cognito-idp", region_name=REGION)
    loc = boto3.client("location", region_name=REGION)
    iam = boto3.client("iam")
    logs = boto3.client("logs", region_name=REGION)

    # 1. API Gateway
    api_id = state.get("apiId")
    if api_id:
        try:
            apigw.delete_api(ApiId=api_id)
            print(f"[DEL] API Gateway: {api_id}")
        except ClientError:
            pass

    # 2. Lambda & Event Source Mappings
    for fn in (f"{PREFIX}-api", f"{PREFIX}-worker"):
        try:
            for esm in lam.list_event_source_mappings(FunctionName=fn).get("EventSourceMappings", []):
                lam.delete_event_source_mapping(UUID=esm["UUID"])
            lam.delete_function(FunctionName=fn)
            print(f"[DEL] Lambda: {fn}")
        except ClientError:
            pass
        try:
            logs.delete_log_group(logGroupName=f"/aws/lambda/{fn}")
        except ClientError:
            pass

    # 3. CloudFront (must disable before delete)
    dist_id = state.get("distributionId")
    if dist_id:
        try:
            cfg = cf.get_distribution_config(Id=dist_id)
            etag = cfg["ETag"]
            d_cfg = cfg["DistributionConfig"]
            if d_cfg["Enabled"]:
                d_cfg["Enabled"] = False
                resp = cf.update_distribution(Id=dist_id, IfMatch=etag, DistributionConfig=d_cfg)
                etag = resp["ETag"]
                print("[..] Waiting for CloudFront distribution to disable...")
                cf.get_waiter("distribution_deployed").wait(Id=dist_id)
                etag = cf.get_distribution_config(Id=dist_id)["ETag"]
            cf.delete_distribution(Id=dist_id, IfMatch=etag)
            print(f"[DEL] CloudFront: {dist_id}")
        except ClientError as exc:
            print(f"[WARN] CloudFront {dist_id}: {exc}")

    # 3b. Amplify App (if used)
    amp_id = state.get("amplifyAppId")
    if amp_id:
        try:
            boto3.client("amplify", region_name=REGION).delete_app(appId=amp_id)
            print(f"[DEL] Amplify App: {amp_id}")
        except ClientError:
            pass

    # 4. S3 Buckets
    for b in (f"{PREFIX}-web-{account_id}", f"{PREFIX}-receipts-{account_id}"):
        _empty_and_delete_bucket(s3, b)

    # 5. SQS & SNS
    if state.get("queueUrl"):
        try:
            sqs.delete_queue(QueueUrl=state["queueUrl"])
            print("[DEL] SQS queue")
        except ClientError:
            pass
    if state.get("topicArn"):
        try:
            sns.delete_topic(TopicArn=state["topicArn"])
            print("[DEL] SNS topic")
        except ClientError:
            pass

    # 6. Cognito, Location, DynamoDB, IAM
    if state.get("userPoolId"):
        try:
            cog.delete_user_pool(UserPoolId=state["userPoolId"])
            print("[DEL] Cognito User Pool")
        except ClientError:
            pass

    try:
        loc.delete_route_calculator(CalculatorName=f"{PREFIX}-route-calc")
        print("[DEL] Location RouteCalculator")
    except ClientError:
        pass

    try:
        ddb.delete_table(TableName=f"{PREFIX}-data")
        print("[DEL] DynamoDB table")
    except ClientError:
        pass

    try:
        iam.delete_role_policy(RoleName=f"{PREFIX}-lambda-role", PolicyName=f"{PREFIX}-least-privilege")
        iam.delete_role(RoleName=f"{PREFIX}-lambda-role")
        print("[DEL] IAM role")
    except ClientError:
        pass

    if STATE_FILE.exists():
        STATE_FILE.unlink()
    print("Cleanup finished.")


if __name__ == "__main__":
    main()
