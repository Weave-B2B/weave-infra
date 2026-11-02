#!/bin/bash
# LocalStack 준비 완료 후 자동 실행 (/etc/localstack/init/ready.d)
# 백엔드(local 프로필)가 쓰는 버킷을 만든다. 이미 있으면 넘어간다.
BUCKET=weave-dev-files

if awslocal s3api head-bucket --bucket "$BUCKET" 2>/dev/null; then
  echo "[init] S3 버킷 있음: $BUCKET"
else
  awslocal s3 mb "s3://$BUCKET" --region "${AWS_DEFAULT_REGION:-ap-northeast-2}"
  echo "[init] S3 버킷 생성: $BUCKET"
fi
