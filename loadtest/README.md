# dev 부하 테스트

이 폴더는 `chore/#120`의 dev 부하 테스트용 k6 스크립트다. 모든 명령은 이 저장소에서 실행한다. 실제 서버를 자동으로 실행하지 않는다.

## 폴더 구조

- `lib/config.js`: 환경 변수, ID 읽기, 공통 threshold
- `lib/http.js`: 로그인, 50분 토큰 갱신/재로그인, Authorization 헤더
- `lib/targets.js`: `TARGET_STATUSES`에 맞는 변경 요청·검토 버전·요청 항목 대상 수집
- `lib/status.js`: 오케스트레이션 상태 판정과 완료 대기
- `setup/prepare.js`: AI 판정 프로젝트와 색인 프로젝트를 만들고 파일을 준비
- `scenario-a.js`: 설계의 A 일반 흐름
- `scenario-a-browser.js`: 실제 브라우저 1개로 로그인·프로젝트 목록·변경 요청 목록·상세 화면 로딩 측정
- `scenario-e.js`: 설계의 E 스파이크
- `scenario-f.js`: 설계의 F 처리량 한계
- `scenario-g.js`: 설계의 G 지속 부하
- `scenario-b.js`: B AI 판정(변경 요청 등록·상태 대기·질문 답변)
- `scenario-c.js`: C PDF 업로드·색인
- `scenario-d.js`: D 문서 검토
- `scenario-h.js`: H 일반 흐름과 AI 판정 혼합

## 환경 변수

`loadtest/.env.example`을 `.env`로 복사해 `BASE_URL`, `LOADTEST_EMAIL`, `LOADTEST_PASSWORD`, `LOADTEST_IDS`, `MONO_DIR`, `TARGET_STATUSES`를 채운다. k6는 `__ENV`로 셸 환경 변수를 읽으므로 다음처럼 한 번 내보내면 각 명령에 `-e`를 붙이지 않아도 된다.

```bash
set -a; source loadtest/.env; set +a
```

`LOADTEST_COMPANY_ID`를 지정하면 로그인 응답의 해당 회사를 사용하고, 생략하면 첫 번째 회사를 사용한다. 회사가 없거나 지정한 회사가 로그인 응답에 없으면 로그인 단계에서 중단한다. 비밀번호·토큰·문서는 저장소에 넣지 않는다. 준비 스크립트는 `MONO_DIR` 안의 문서를 init 단계에서 읽고 크기·SHA-256을 계산한다. `A_STAGES`, `E_STAGES`, `G_STAGES`는 `5:5m,10:5m,...` 형식으로 기본 단계를 덮어쓰며, G는 `G_DURATION=60m`처럼 지속 시간을 바꿀 수 있다.

토큰은 1시간 유효하며, k6가 기본적으로 반복(iteration)마다 쿠키를 지우므로 A는 `noCookiesReset`을 켜서 VU의 refresh 쿠키를 유지한다. `TOKEN_REFRESH_SECONDS`로 토큰을 다시 받을 주기를 초 단위로 조정할 수 있고, 기본값은 3000초다. F는 API 하나당 단계 합계가 50분을 넘으면 중단한다.

모든 시나리오는 `SMOKE=1`이면 1명·약 1분의 짧은 실행으로 바뀐다. F는 `F_API=projects|orchestration-status|change-requests|view`로 한 API를 고른다.

## 화면 로딩 측정 (A와 함께 실행)

화면 로딩 측정은 k6 브라우저 모듈(`k6/browser`)로 진짜 브라우저 1개(VU 1)를 사용한다. `BROWSER_ROUNDS` 기본값은 10이고, threshold 없이 `page_load_ms`(태그 `page:projects`, `page:change_requests`, `page:change_request_detail`)와 k6가 자동 수집하는 `browser_web_vital_*` 지표만 기록한다. 실행 전 부하가 없을 때 한 번 먼저 확인한다.

로컬에서는 먼저 프론트를 별도 터미널에서 띄운다.

```bash
bash scripts/msa-local.sh frontend
```

그 다음 A 20명 단계에서 다른 터미널로 이 스크립트를 실행한다. `FRONT_URL`은 로컬 Vite 기본값 `http://localhost:5173`, dev에서는 CloudFront 주소로 지정한다.

```bash
FRONT_URL=http://localhost:5173 BROWSER_ROUNDS=10 \
  k6 run -e BASE_URL=http://localhost:8080 \
  -e FRONT_URL=http://localhost:5173 \
  -e LOADTEST_EMAIL="$LOADTEST_EMAIL" -e LOADTEST_PASSWORD="$LOADTEST_PASSWORD" \
  -e LOADTEST_IDS=loadtest-ids.json scenario-a-browser.js
```

별도 터미널에서 일반 흐름 A를 20명 단계로 실행하는 예시는 다음과 같다.

```bash
A_STAGES='5:5m,10:5m,20:10m' k6 run scenario-a.js
```

브라우저는 무거우므로 이 측정 스크립트는 항상 1개만 실행한다.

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

## AI 시나리오 B·C·D·H

실행 전 `LOADTEST_IDS`의 `aiProjectId`와 C 단계별 `indexProjectIds`를 준비한다. C는 `PDF_DIR`의 `manifest.csv`와 PDF를 init에서 읽고, D는 해당 프로젝트의 문서 목록 API에서 버전 ID를 찾는다. `SMOKE=1`은 모든 시나리오를 동시 1·1건으로 줄인다. B·C·D·H는 dev에서 OpenAI 비용이 드므로 1회차에서만 돌린다. B는 1단계 5건 뒤 비용을 확인한다. 로컬은 가짜 모델이라 B가 `waiting`으로 끝날 수 있다.

단계는 한 번에 하나씩 실행한다.

```bash
# B: 기준 5건, 이후 목표 동시 2건 25건 (질문 답변은 B_ANSWER로 변경)
k6 run -e B_CONCURRENCY=1 -e B_COUNT=5 scenario-b.js
k6 run -e B_CONCURRENCY=2 -e B_COUNT=25 scenario-b.js

# C: 설계 단계 1~5 (PDF_DIR는 manifest.csv가 있는 절대 경로)
PDF_DIR=/Users/mac/Downloads/weave-loadtest-pdfs C_STAGE=1 k6 run scenario-c.js
PDF_DIR=/Users/mac/Downloads/weave-loadtest-pdfs C_STAGE=2 k6 run scenario-c.js
PDF_DIR=/Users/mac/Downloads/weave-loadtest-pdfs C_STAGE=3 k6 run scenario-c.js
PDF_DIR=/Users/mac/Downloads/weave-loadtest-pdfs C_STAGE=5 k6 run scenario-c.js

# C 2단계 도중 다른 터미널에서 B 판정 2건을 하나씩 실행해 색인 중 판정 시간을 잰다.
B_CONCURRENCY=1 B_COUNT=2 k6 run scenario-b.js

# C: 끊기거나 실패한 파일만 재실행(이미 같은 프로젝트에 올라간 파일은 빼고 넣는다)
PDF_DIR=/Users/mac/Downloads/weave-loadtest-pdfs C_STAGE=2 C_FILES='v01-CTR-B.pdf,v02-SOW-B.pdf' k6 run scenario-c.js
# C_FILES는 파일명 또는 접두어(v0, v10)를 쉼표로 지정할 수 있다.

# D는 C 1·2단계를 완료한 뒤 실행한다. 기본 D 프로젝트는 C 2단계 프로젝트이며 D_PROJECT_ID로 덮어쓸 수 있다.
# D: 기준 3회, 크기별 4종, 서로 다른 조합 동시 2건
D_STAGE=1 D_COUNT=3 k6 run scenario-d.js
D_STAGE=2 D_COUNT=4 k6 run scenario-d.js
D_STAGE=3 D_VUS=2 D_COUNT=2 k6 run scenario-d.js

# H: 일반 20명과 AI 최대 20건, 기본 20분
H_COUNT=20 k6 run scenario-h.js
```

C 단계의 구성과 프로젝트 매핑은 다음과 같다. 색인은 worker 안에서 1개씩 처리되므로 2단계의 동시 2개와 3단계의 동시 3개는 실제로 큐에 줄을 서는 형태다.

| 단계 | 동시 VU | 프로젝트 | 올리는 문서 | 최대 시간 | 예상 시간 |
| --- | ---: | ---: | --- | ---: | ---: |
| 1 | 1 | `indexProjectIds[0]` | 짧은·중간·긴 각 3개 | 30분 | - |
| 2 | 2 | `indexProjectIds[1]` | 긴 10개 → 중간 10개 → 짧은 10개 | 90분 | 약 30~40분 |
| 3 | 3 | `indexProjectIds[2]` | 긴 10개 | 60분 | 약 17분 |
| 5 | 2 | `indexProjectIds[3]` | 큰 파일 2개 | 30분 | - |

4단계는 12월 11일에 제거했다. `C_STAGE=4`는 오류로 중단된다. 전체 예상 시간은 B 40~60분, C 약 60분, D 25~30분, H 25분이며 단계별 실제 대기 시간과 큐 상태에 따라 달라진다. `C_MAX_DURATION`으로 단계별 최대 시간을 덮어쓸 수 있다. `MONO_DIR=/Users/mac/Downloads/01_모노마켓 2`는 준비 데이터가 필요한 기존 시나리오에서만 사용한다.
