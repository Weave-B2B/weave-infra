# dev 부하 테스트

이 폴더는 `chore/#120`의 dev 부하 테스트용 k6 스크립트다. 모든 명령은 이 저장소에서 실행한다. 실제 서버를 자동으로 실행하지 않는다.

## 폴더 구조

- `lib/config.js`: 환경 변수, ID 읽기, 공통 threshold
- `lib/http.js`: 로그인, 50분 토큰 갱신/재로그인, Authorization 헤더
- `lib/targets.js`: `TARGET_STATUSES`에 맞는 변경 요청·검토 버전·요청 항목 대상 수집
- `lib/status.js`: 오케스트레이션 상태 판정과 완료 대기
- `setup/prepare.js`: AI 판정 프로젝트와 색인 프로젝트를 만들고 파일을 준비
- `scenario-a.js`: 설계의 A 일반 흐름
- `scenario-e.js`: 설계의 E 스파이크
- `scenario-f.js`: 설계의 F 처리량 한계
- `scenario-g.js`: 설계의 G 지속 부하

## 환경 변수

`loadtest/.env.example`을 `.env`로 복사해 `BASE_URL`, `LOADTEST_EMAIL`, `LOADTEST_PASSWORD`, `LOADTEST_IDS`, `MONO_DIR`, `TARGET_STATUSES`를 채운다. k6는 `__ENV`로 셸 환경 변수를 읽으므로 다음처럼 한 번 내보내면 각 명령에 `-e`를 붙이지 않아도 된다.

```bash
set -a; source loadtest/.env; set +a
```

`LOADTEST_COMPANY_ID`를 지정하면 로그인 응답의 해당 회사를 사용하고, 생략하면 첫 번째 회사를 사용한다. 회사가 없거나 지정한 회사가 로그인 응답에 없으면 로그인 단계에서 중단한다. 비밀번호·토큰·문서는 저장소에 넣지 않는다. 준비 스크립트는 `MONO_DIR` 안의 문서를 init 단계에서 읽고 크기·SHA-256을 계산한다. `A_STAGES`, `E_STAGES`, `G_STAGES`는 `5:5m,10:5m,...` 형식으로 기본 단계를 덮어쓰며, G는 `G_DURATION=60m`처럼 지속 시간을 바꿀 수 있다.

토큰은 1시간 유효하며, k6가 기본적으로 반복(iteration)마다 쿠키를 지우므로 A는 `noCookiesReset`을 켜서 VU의 refresh 쿠키를 유지한다. `TOKEN_REFRESH_SECONDS`로 토큰을 다시 받을 주기를 초 단위로 조정할 수 있고, 기본값은 3000초다. F는 API 하나당 단계 합계가 50분을 넘으면 중단한다.

모든 시나리오는 `SMOKE=1`이면 1명·약 1분의 짧은 실행으로 바뀐다. F는 `F_API=projects|orchestration-status|change-requests|view`로 한 API를 고른다.

## 로컬 compose와 dev 실행

로컬 MSA의 `backend-gateway`는 `GATEWAY_PORT` 기본값 `8080`을 컨테이너 포트 `8080`으로 매핑한다. 따라서 `BASE_URL=http://localhost:8080`을 사용한다. 프론트 개발 서버 주소가 아니라 API 게이트웨이 주소를 사용한다.

로컬 compose에서 다음 순서로 준비한다. 계정과 비밀번호는 셸 환경 변수로만 전달한다. 아래 예시의 `RATE_CARD_FILE`은 실제 단가표 파일 경로로 바꾼다.

1. MSA를 시작한다.

   ```bash
   bash scripts/msa-local.sh start
   ```

2. `.env.msa`가 실제 모델이면 AI 컨테이너만 가짜 모델 fixture 모드로 바꾼다. 이미 가짜 모델이면 생략한다.

   ```bash
   AI_LLM_PROVIDER=fake AI_EMBED_PROVIDER=fake AI_AGENT_MODE=fixture docker compose --env-file .env.msa -f compose.local-msa.yaml up -d --no-deps ai-agent ai-worker
   ```

3. 테스트 계정을 만든다. 이메일 인증번호를 받고, 확인 응답의 `verificationToken`으로 가입한다. 이후 로그인하고 `X-Company-Id` 없이 회사를 만든다.

   ```bash
   BASE_URL=http://localhost:8080
   LOADTEST_EMAIL=loadtest@example.com
   export LOADTEST_PASSWORD='change-me'

   curl -sS -X POST "$BASE_URL/api/v1/auth/email-verifications" \
     -H 'Content-Type: application/json' \
     -d "{\"name\":\"Load Test\",\"email\":\"$LOADTEST_EMAIL\"}"
   bash scripts/msa-local.sh code
   curl -sS -X POST "$BASE_URL/api/v1/auth/email-verifications/confirm" \
     -H 'Content-Type: application/json' \
     -d "{\"email\":\"$LOADTEST_EMAIL\",\"code\":\"$VERIFICATION_CODE\"}"
   # 위 응답의 verificationToken을 사용한다.
   curl -sS -X POST "$BASE_URL/api/v1/auth/register" \
     -H 'Content-Type: application/json' \
     -d "{\"name\":\"Load Test\",\"email\":\"$LOADTEST_EMAIL\",\"password\":\"$LOADTEST_PASSWORD\",\"verificationToken\":\"$VERIFICATION_TOKEN\"}"
   # 로그인 응답의 accessToken을 ACCESS_TOKEN에 넣는다.
   curl -sS -X POST "$BASE_URL/api/v1/auth/login" \
     -H 'Content-Type: application/json' \
     -d "{\"email\":\"$LOADTEST_EMAIL\",\"password\":\"$LOADTEST_PASSWORD\"}"
   curl -sS -X POST "$BASE_URL/api/v1/companies" \
     -H 'Content-Type: application/json' -H "Authorization: Bearer $ACCESS_TOKEN" \
     -d '{"companyName":"Load Test Company"}'
   ```

4. 회사 단가표를 등록한다. `preview`와 `confirm` 응답값을 다음 요청에 그대로 전달한다. 단가표가 없으면 AI 실행이 시작되지 않는다.

   ```bash
   curl -sS -X POST "$BASE_URL/api/v1/company/rate-card-imports/preview" \
     -H "Authorization: Bearer $ACCESS_TOKEN" \
     -F "file=@$RATE_CARD_FILE"
   curl -sS -X POST "$BASE_URL/api/v1/company/rate-card-imports/confirm" \
     -H "Authorization: Bearer $ACCESS_TOKEN" \
     -F "file=@$RATE_CARD_FILE" \
     -F "sourceSha256=$SOURCE_SHA256" \
     -F "normalizedInputHash=$NORMALIZED_INPUT_HASH" \
     -F "operationId=$OPERATION_ID"
   ```

5. `MONO_DIR` 안의 문서를 준비한 뒤 준비 스크립트를 1회 실행한다. 다시 실행하면 같은 이름의 프로젝트가 새로 생긴다.

   ```bash
   k6 run -e BASE_URL=http://localhost:8080 -e LOADTEST_EMAIL="$LOADTEST_EMAIL" -e LOADTEST_PASSWORD="$LOADTEST_PASSWORD" \
     -e MONO_DIR=/절대경로/모노마켓-문서 -e OUTPUT_IDS=loadtest-ids.json setup/prepare.js
   ```

6. 변경 요청을 몇 개 등록한다. 등록하면 AI 실행이 자동으로 시작된다.

7. A와 F 스모크를 실행한다. 가짜 모델에서 `waiting`에 머무를 수 있으므로 `TARGET_STATUSES`에 실제 수집 대상 상태를 포함한다.

   ```bash
   k6 run -e BASE_URL=http://localhost:8080 -e LOADTEST_EMAIL="$LOADTEST_EMAIL" -e LOADTEST_PASSWORD="$LOADTEST_PASSWORD" \
     -e LOADTEST_IDS=loadtest-ids.json -e TARGET_STATUSES=waiting,waiting_final_review,completed -e SMOKE=1 scenario-a.js
   for F_API in projects orchestration-status change-requests view; do
     k6 run -e BASE_URL=http://localhost:8080 -e LOADTEST_EMAIL="$LOADTEST_EMAIL" -e LOADTEST_PASSWORD="$LOADTEST_PASSWORD" \
       -e LOADTEST_IDS=loadtest-ids.json -e F_API="$F_API" -e TARGET_STATUSES=waiting,waiting_final_review,completed -e SMOKE=1 scenario-f.js
   done
   ```

8. E와 G를 실행한다.

   ```bash
   k6 run scenario-e.js
   G_DURATION=60m k6 run scenario-g.js
   ```

## 메모리 상한 부하

응답 시간은 로컬 환경의 기준값이 아니므로 `loadtest/compose.limits.yaml`을 겹쳐 띄운 뒤 메모리와 OOM만 확인한다.

```bash
docker compose --env-file .env.msa -f compose.local-msa.yaml -f loadtest/compose.limits.yaml up -d
A_STAGES='5:2m,10:2m,20:5m' k6 run scenario-a.js
docker stats
docker compose --env-file .env.msa -f compose.local-msa.yaml -f loadtest/compose.limits.yaml down
docker compose --env-file .env.msa -f compose.local-msa.yaml up -d
```

끝나면 limits 파일 없이 다시 띄워 정상 로컬 구성으로 복귀한다.

로컬 compose에서 준비 스크립트·A·F 스모크를 확인했다(2026-12-10). dev에서도 `BASE_URL`만 CloudFront 주소로 바꿔 같은 명령을 사용한다. 실행 전 Argo CD 자동 동기화를 끄고, 실행 후 다시 켠다.

공통 threshold는 `http_req_duration p95 < 700ms`, `server_errors < 1%`다. `http_req_failed`는 4xx를 포함하므로 참고 지표로만 본다. `purpose: measure`는 B·C의 완료 대기 조회 전용이다. A의 상태 조회는 변경 요청마다 3초 간격 5회다. F의 쓰기 API는 `F_STAGES='5:3m,10:30s,10:3m,20:30s,20:3m'`처럼 짧은 단계로 실행할 수 있다.
