# RideMesh

Campus ride-sharing board for hostel students and staff travelling to the station or airport during term breaks.

## Problem

Students leaving campus for Bhubaneswar Railway Station or BBI Airport often pay for separate cabs on the same corridor or coordinate through noisy group chats without pickup confirmation, route overlap matching, or safety reporting.

## Core Features

- **Verified Campus Accounts:** Sign in via Amazon Cognito (with one-click demo access for evaluation).
- **Term-Break Departure Board:** Browse and filter rides grouped by date and departure window.
- **Route Corridor Matching:** Match rides that share overlapping waypoints (not only identical start and end points), powered by Python matching logic and Amazon Location Service.
- **Pickup Point Confirmation:** Select and confirm campus pickup points on an interactive map, with split-fare estimates (no in-app payments).
- **Trip Record & Report Option:** Generate a shared trip record once matched and submit safety or incident reports stored in DynamoDB and routed via SQS/SNS.

## Architecture

```mermaid
flowchart LR
    U[Student Browser] --> CF[CloudFront + S3 Static Web App]
    U -->|JWT Auth| COG[Amazon Cognito]
    CF -->|HTTPS + JWT| APIGW[API Gateway HTTP API]
    APIGW --> L_API[AWS Lambda Python API]
    L_API --> DDB[(Amazon DynamoDB)]
    L_API -->|Cached Route Lookup| LOC[Amazon Location Service]
    L_API --> SQS[Amazon SQS Queue]
    SQS --> L_WRK[AWS Lambda Worker]
    L_WRK --> SNS[Amazon SNS Alerts]
    L_API --> CW[CloudWatch Logs]
```

## AWS Services Used (`eu-north-1`)

- **Amazon S3 & Amazon CloudFront:** Hosts the frontend web app over HTTPS.
- **Amazon Cognito:** Manages verified campus student accounts and JWT authentication.
- **Amazon API Gateway (HTTP API):** Exposes REST endpoints with JWT authorization and CORS.
- **AWS Lambda (Python 3.12):** Runs route-overlap matching, fare-split calculations, trip records, and safety reports.
- **Amazon DynamoDB:** Stores rides, join requests, trip records, reports, and cached route geometry.
- **Amazon Location Service:** Calculates real route distance, duration, and coordinates between campus pickup points and station/airport destinations.
- **Amazon SQS & Amazon SNS:** Handles asynchronous ride-match notifications and safety report alerts.

## Tech Stack

- **Backend:** Python 3.12, `boto3`
- **Frontend:** HTML, CSS, JavaScript, Leaflet
- **Infrastructure:** Python `boto3` deployment scripts (`infra/deploy.py`, `infra/cleanup.py`)

## Setup

Setup and deployment steps will be updated as backend, frontend, and infrastructure scripts are added.
