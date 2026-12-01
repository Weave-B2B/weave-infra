# 로컬에서 Weave 전체(AI 포함) 돌려 보기

클라우드·디자인·기획 팀원이 내 PC에서 **문서 업로드 → 변경 요청 → AI 분석·질문·재분석 → 협의안**까지 확인하기 위한 안내입니다.
코드를 고치지 않고 화면만 볼 거라면 dev 배포 환경을 쓰는 편이 더 간단합니다.

## 0. 준비물

| 항목 | 내용 |
|---|---|
| 프로그램 | Docker Desktop(메모리 8GB 이상 권장, 디스크 여유 10GB 이상 — AI 이미지만 약 4.3GB), Node.js 20 이상, git |
| 저장소 | `weave-infra`, `weave-backend`, `weave-ai-agent`, `weave-frontend`를 **같은 상위 폴더**에 clone |
| 팀에서 받을 값 | 팀 공유 OpenAI 키(`LLM_API_KEY`), Google 로그인 클라이언트 ID(선택). **메신저 비공개 채널로만** 주고받고 git·노션 본문에 넣지 않는다 |
| 테스트 자료 | 계약 기준 문서 PDF 묶음(계약서·과업지시서·기능명세서·변경합의서·견적서), 직군·등급 단가표 엑셀. 팀 드라이브에서 받는다 |

```
weave/
├── weave-infra/
├── weave-backend/
├── weave-ai-agent/
└── weave-frontend/
```

각 저장소는 `dev` 브랜치 최신으로 맞춘다 (`git checkout dev && git pull`).

## 1. 설정 파일 만들기 (weave-infra)

```bash
cd weave-infra
cp .env.example .env
```

`.env` 맨 위에 아래를 붙여넣고 값을 채운다. 나머지는 예시 파일 값을 그대로 둔다.

```bash
# ===== 직접 채워야 하는 값 =====
# [필수] 각자 생성: openssl rand -base64 32
APP_JWT_SECRET_BASE64=
# [필수] 팀 공유 OpenAI 키 (비공개 채널에서 받기). AI 분석·문서 색인·PDF 전사에 사용
LLM_API_KEY=
# [선택] Google 로그인용. 비우면 이메일 가입·로그인만 된다
GOOGLE_CLIENT_ID=
# [선택] 비우면 백엔드·AI가 같은 로컬 기본값을 쓴다
INTERNAL_SERVICE_TOKEN=
```

- `AI_AGENT_MODE`는 기본 `llm`(실제 분석)이다. 키 없이 화면 흐름만 보려면 `fixture`로 바꾼다(문서 색인은 되지 않음).
- 예시 파일 아래쪽에 같은 키가 빈 값으로 또 있으면 뒤의 값이 적용된다. 아래쪽 빈 줄은 지운다.

> `.env`는 git에 올라가지 않는다(.gitignore). 키가 들어 있으니 다른 사람에게 파일째 보내지 않는다.
> 키·토큰은 비공개 메신저 채널로만 주고받고, `APP_JWT_SECRET_BASE64`는 각자 만든다.

Docker로 전체를 띄우면 백엔드·AI 설정은 compose가 넣어 준다. 레포를 각자 직접 실행(개발자용)할 때 채울 값은 [부록](#부록-레포를-직접-실행할-때-채울-환경-변수)을 본다.

## 2. 백엔드·AI·DB·큐 띄우기

```bash
docker compose -f compose.local.yaml --profile ai up -d --build
```

- 처음에는 AI 이미지(PDF 파서 포함) 빌드 때문에 **10~20분** 걸린다. 다음부터는 코드가 바뀐 이미지만 다시 빌드한다.
- 뜨는 것: 백엔드(8080), AI 서버(8000)·AI 워커, 메인 DB(5432), 벡터 DB(5433), LocalStack S3·SQS(4566)
- AI 없이 백엔드만 쓸 때는 `--profile ai`를 뺀다.

정상 확인:

```bash
docker compose -f compose.local.yaml --profile ai ps            # 모두 running(healthy)
curl http://localhost:8000/health                                # {"status":"ok"}
docker compose -f compose.local.yaml logs backend | grep "Started WeaveApplication"
docker compose -f compose.local.yaml logs ai-worker | grep "워커 시작"
```

## 3. 프런트 띄우기 (weave-frontend)

```bash
cd ../weave-frontend
npm install
WEAVE_BACKEND_URL=http://127.0.0.1:8080 npm run dev
```

브라우저에서 <http://localhost:5173> 을 연다.

## 4. 가입·로그인

1. 첫 화면에서 **이메일로 회원가입**한다.
2. 로컬은 메일을 보내지 않고 인증번호를 백엔드 로그에 찍는다.
   ```bash
   docker compose -f compose.local.yaml logs backend | grep "메일 미설정"
   ```
3. 인증번호를 입력하고 새 워크스페이스(회사)를 만들면 홈으로 들어간다. 워크스페이스를 만든 사람은 소유자(OWNER)가 된다.

## 5. 프로젝트·문서·단가표 준비

1. 홈 › **새 프로젝트 생성**으로 프로젝트를 만든다.
2. 프로젝트 상세 › **문서** 탭에서 계약 기준 문서 PDF를 업로드한다.
   - 업로드하면 AI 워커가 문서를 색인한다. 문서마다 수십 초~몇 분 걸리며, 색인이 끝나야 AI가 계약 근거를 찾는다.
3. 같은 화면에서 업로드한 문서로 **기준선**을 지정한다.
4. **설정 › 단가표**에서 직군·등급 단가표 엑셀을 등록한다. 단가표가 없으면 영향 산정에서 금액이 나오지 않는다.
   - 현재 이 화면은 관리자(ADMIN) 역할에만 등록 버튼을 보여 준다. 워크스페이스를 만든 소유자(OWNER)에게 버튼이 안 보이면 백엔드 담당자에게 단가표 등록을 요청한다(알려진 문제).

## 6. AI 흐름 확인

1. 프로젝트 상세 › **변경 요청**에서 요청을 직접 등록한다. 예:
   > 추천 결과 정렬 기준을 거리순 외 다른 기준으로 바꾸고, 추천 관광지 찜 목록 기능도 추가해 주세요. 회원만 쓸지는 아직 정하지 못했습니다. 비용과 일정을 알려 주세요.
2. 등록하면 AI가 자동으로 분석을 시작한다. **AI 작업 및 판단** 화면에서 단계가 하나씩 진행된다(1~3분).
3. 결과
   - 확인이 필요한 정보는 질문 카드(선택지 + 기타 입력)나 '가정'으로 남는다.
   - 질문에 답하거나 항목별 판단을 고친 뒤 **AI 재분석 시작**을 누르면 영향 산정만 다시 한다.
   - 모든 항목의 판단을 확정한 뒤 **판단 확정**(최종 승인)을 누르면 협의안(견적서)이 만들어진다. '보류' 판단이 있으면 승인되지 않는다(API 명세 E-01·E-02 규칙).

## 7. 자주 막히는 곳

| 증상 | 원인 · 해결 |
|---|---|
| 백엔드가 계속 재시작 | `.env`의 `APP_JWT_SECRET_BASE64`가 비어 있다 |
| 문서가 계속 '처리 중' | `ai-worker`가 안 떴거나 `LLM_API_KEY`가 비었다. `docker compose -f compose.local.yaml logs ai-worker`로 확인 |
| AI 분석이 '분석 전'에서 진행되지 않음 | `--profile ai` 없이 띄웠다. 위 2번 명령으로 다시 띄운다 |
| 금액이 계산되지 않음(보류) | 단가표가 없거나 적용일이 지나지 않았다. 설정 › 단가표 확인 |
| 포트가 이미 사용 중 | 다른 DB·LocalStack이 떠 있다. `weave-backend`의 `compose.yaml`(S3만 있는 예전 구성)과 함께 띄우지 않는다. 포트는 `.env`에서 바꿀 수 있다 |
| PDF 일부 쪽의 글자가 깨짐 | 품질 낮은 쪽은 OpenAI로 이미지 전사한다. AWS 자격 증명으로 Bedrock을 쓰려면 `.env`에 `AI_PDF_TRANSCRIBE_PROVIDER=bedrock`과 AWS 자격 증명을 넣는다 |

## 8. 끄기·초기화

```bash
docker compose -f compose.local.yaml --profile ai down      # 컨테이너만 삭제(데이터 유지)
docker compose -f compose.local.yaml --profile ai down -v   # DB·벡터 DB까지 삭제
```

코드를 새로 받은 뒤에는 `up -d --build`로 다시 띄우면 바뀐 이미지만 다시 빌드한다.

## 부록. 레포를 직접 실행할 때 채울 환경 변수

Docker 대신 백엔드(`./gradlew bootRun`)·AI(`uvicorn`, `python -m app.worker`)·프런트(`npm run dev`)를 각자 실행하는 개발자용이다.
DB·벡터 DB·LocalStack은 weave-infra에서 `docker compose -f compose.local.yaml up -d postgres vector-db localstack`으로 띄운다.
각 파일 맨 위에 붙여넣고 값을 채운다. 나머지는 예시 파일 값을 그대로 둔다.

### weave-backend — `src/main/resources/application-secret.yml`

```bash
cp src/main/resources/application-secret.example.yml src/main/resources/application-secret.yml
```

```yaml
# ===== 직접 채워야 하는 값 =====
DB_USERNAME: weave            # weave-infra .env의 POSTGRES_USER와 같게
DB_PASSWORD: weave            # weave-infra .env의 POSTGRES_PASSWORD와 같게
GOOGLE_CLIENT_ID: ""          # 팀 공유 값. 없으면 빈 문자열
APP_JWT_SECRET_BASE64:        # openssl rand -base64 32 결과
INTERNAL_SERVICE_TOKEN:       # openssl rand -base64 32 결과 (AI의 BACKEND_INTERNAL_TOKEN과 같은 값)
```

예시 파일의 `<db-username>`처럼 `<...>`로 된 줄은 지우거나 위 값으로 바꾼다.

### weave-ai-agent — `.env`

```bash
cp .env.example .env
```

```bash
# ===== 직접 채워야 하는 값 =====
# [필수] 팀 공유 OpenAI 키
LLM_API_KEY=
# [필수] 백엔드 INTERNAL_SERVICE_TOKEN과 같은 값
BACKEND_INTERNAL_TOKEN=
# [필수] PDF 전사: 기본(bedrock)은 AWS 자격 증명이 필요 → 없으면 openai
PDF_R2_TRANSCRIBE_PROVIDER=openai
# [필수] 위 LLM_API_KEY와 같은 값 (자동으로 이어받지 않음)
PDF_R2_OPENAI_API_KEY=
```

예시 파일 아래쪽의 `LLM_API_KEY=`, `BACKEND_INTERNAL_TOKEN=`, `PDF_R2_TRANSCRIBE_PROVIDER=bedrock`, `PDF_R2_OPENAI_API_KEY=` 줄은 지운다(뒤의 값이 적용되므로).

실행:

```bash
python3.11 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt
uvicorn app.main:app --reload      # 터미널 1
python -m app.worker               # 터미널 2
```

### weave-frontend — `.env`

```bash
cp .env.example .env
```

```bash
# [선택] 백엔드 GOOGLE_CLIENT_ID와 같은 값. 비우면 Google 로그인만 안 된다
VITE_GOOGLE_CLIENT_ID=
```

실행: `WEAVE_BACKEND_URL=http://127.0.0.1:8080 npm run dev`

### 꼭 맞춰야 하는 값

- 백엔드 `INTERNAL_SERVICE_TOKEN` = AI `BACKEND_INTERNAL_TOKEN`
- DB 계정: weave-infra 예시 파일은 `db.user`·`vector.db.user`, 백엔드·AI 예시 파일은 `weave`를 쓴다. 직접 실행할 때는 weave-infra `.env`의 `POSTGRES_USER`·`POSTGRES_PASSWORD`·`VECTOR_USER`·`VECTOR_PASSWORD`를 모두 `weave`로 바꾸는 게 가장 간단하다. (이미 다른 계정으로 DB를 만들었다면 `down -v`로 지운 뒤 다시 띄운다)
