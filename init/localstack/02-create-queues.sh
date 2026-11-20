#!/bin/bash
# LocalStack 준비 완료 후 자동 실행 (/etc/localstack/init/ready.d)
# 백엔드 ↔ AI 비동기 연동에 쓰는 SQS 큐를 만든다. dev(AWS)와 같은 이름·구성이다. 이미 있으면 넘어간다.
#   요청 큐 (BE → AI): weave-dev-index-request, weave-dev-analysis-request
#   결과 큐 (AI → BE): weave-dev-index-result,  weave-dev-analysis-result
#   각 큐마다 DLQ(<이름>-dlq). 3번 받고도 처리되지 않으면 DLQ로 옮긴다
# Visibility Timeout은 로컬 개발용으로 넉넉하게 잡는다 (dev 값은 처리 시간 측정 후 CN과 정한다)
REGION="${AWS_DEFAULT_REGION:-ap-northeast-2}"
MAX_RECEIVE_COUNT=3
REQUEST_VISIBILITY_SEC=300   # AI 워커가 분석·색인하는 시간
RESULT_VISIBILITY_SEC=60     # 백엔드가 결과를 반영하는 시간
DLQ_RETENTION_SEC=1209600    # 14일
MAIN_RETENTION_SEC=345600    # 4일

create_queue() {
  local name="$1" visibility="$2"
  local dlq_url dlq_arn
  dlq_url=$(awslocal sqs create-queue --region "$REGION" --queue-name "${name}-dlq" \
    --attributes "MessageRetentionPeriod=${DLQ_RETENTION_SEC}" --query QueueUrl --output text)
  dlq_arn=$(awslocal sqs get-queue-attributes --region "$REGION" --queue-url "$dlq_url" \
    --attribute-names QueueArn --query Attributes.QueueArn --output text)
  awslocal sqs create-queue --region "$REGION" --queue-name "$name" --attributes "{
    \"VisibilityTimeout\": \"${visibility}\",
    \"MessageRetentionPeriod\": \"${MAIN_RETENTION_SEC}\",
    \"RedrivePolicy\": \"{\\\"deadLetterTargetArn\\\":\\\"${dlq_arn}\\\",\\\"maxReceiveCount\\\":\\\"${MAX_RECEIVE_COUNT}\\\"}\"
  }" > /dev/null
  echo "[init] SQS 큐 준비: $name (+ ${name}-dlq)"
}

create_queue weave-dev-index-request "$REQUEST_VISIBILITY_SEC"
create_queue weave-dev-analysis-request "$REQUEST_VISIBILITY_SEC"
create_queue weave-dev-index-result "$RESULT_VISIBILITY_SEC"
create_queue weave-dev-analysis-result "$RESULT_VISIBILITY_SEC"
