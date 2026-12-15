# Weave MSA 로컬 실행 & 데이터 이전 가이드 (팀원용)

> 적용 범위: 로컬 Docker Desktop 개발 환경. 운영 EKS/RDS에는 사용하지 않습니다.
> 배포 조건: 관련 PR이 모두 dev에 병합되고 전체 전환 E2E 검증이 완료됐다는 팀 공지를 받은 뒤 사용하세요.
> 기존 데이터를 유지하는 가이드입니다. reset, down -v, Docker 볼륨 삭제, 기존 .env 삭제를 하지 마세요.

## STEP 0. 내 환경에 맞는 실행 방법 선택

| 현재 환경 | 실행할 명령 (weave-infra 터미널) |
| --- | --- |
| 기존 모놀리스의 프로젝트·문서·요청 등을 그대로 사용하고 싶음 | `bash scripts/msa-migrate.sh --from-monolith --provider bedrock --both` |
| 기존 데이터 없이 새로 시작함 | `bash scripts/msa-migrate.sh --fresh --provider openai` |
| 이미 MSA로 이전했고 현재 데이터와 설정을 유지함 | `bash scripts/msa-local.sh start` |

Bedrock/OpenAI는 각자 사용 가능한 공급자로 선택합니다. `--both`를 붙이면 두 모델의 누락된 임베딩을 준비합니다. 양쪽 공급자의 인증정보가 없다면 `--both`를 생략하세요. 완전히 신규 환경에서 문서가 없다면 임베딩할 기존 청크도 없습니다.

## STEP 1. 준비 및 최신 dev 코드 받기

### 1-1. 설치 및 폴더 확인

- Docker Desktop 설치 및 실행, Git/GitHub 저장소 접근 권한, Bash, Python 3.9+, Node.js/npm, OpenSSL, curl.
- Windows에서는 Bash가 실행되는 개발 환경이 필요합니다. Windows 전체 전환은 별도 검증이 필요합니다.
- 기존 디자인팀 로컬 실행 환경을 사용했다면 아래 폴더 구조를 유지합니다.

```text
development/
├── weave-infra/
├── weave-ai-agent/
├── weave-frontend/
├── weave-msa/       # 없으면 최초 전환 스크립트가 dev clone
└── weave-backend/   # 기존 모놀리스 데이터 이전 시 보존
```

### 1-2. 각 레포의 최신 dev 받기

관련 단가표 및 MSA 자동화 PR이 모두 병합된 후, VS Code에서 각 레포를 열어 터미널을 실행합니다. 아래 세 줄을 **weave-infra, weave-ai-agent, weave-frontend, weave-msa(이미 존재하는 경우)** 각각에서 실행하세요.

```bash
git status --short
git switch dev
git pull --ff-only origin dev
```

첫 줄에 작업 중인 변경이 표시되면 나머지 명령을 실행하지 말고 먼저 담당자와 변경사항을 보존하는 방법을 확인합니다. 기존 weave-backend는 데이터 이전을 위해 그대로 보존하고, 무조건 최신화하거나 재빌드하지 않습니다.

**인프라 레포만 최신화하면 안 됩니다.** 인프라 스크립트가 AI 레포의 신규 임베딩 모듈과 MSA 레포의 데이터 이관 로직을 호출하므로 호환되는 네 레포 버전이 필요합니다. 스크립트는 기존 레포를 강제 업데이트하지 않습니다.

## STEP 2. 기존 모놀리스 데이터 보존 (이전하는 팀원만)

- 기존 브라우저에서 새 분석/문서 등록을 중단하고 진행 중인 작업이 끝났는지 확인합니다. 프론트 개발 서버는 Ctrl+C로 종료합니다.
- 기존 모놀리스의 DB와 LocalStack 컨테이너를 삭제하거나 재생성하지 마세요. 특히 기존 LocalStack에는 별도 영속 볼륨이 없을 수 있으므로 원본 파일을 먼저 백업해야 합니다. 스크립트가 기존 컨테이너에서 백업한 후 필요한 컨테이너를 정지합니다.
- 이미 MSA 볼륨이 있으면 기존 데이터 보호를 위해 `--from-monolith`가 중단됩니다. 자동 병합은 지원하지 않습니다. 이전 실패 시 임의로 reset하지 마세요.

## STEP 3. 최초 자동 설정 및 MSA 전환

VS Code에서 **weave-infra 폴더를 우클릭 → 통합 터미널에서 열기**를 선택합니다. 현재 위치에 `compose.local-msa.yaml`과 `scripts/`가 있는지 확인하세요.

### 방법 A. 기존 데이터 이전 + 두 모델 준비

```bash
bash scripts/msa-migrate.sh --from-monolith --provider bedrock --both
```

OpenAI만 사용할 경우 `--provider openai`로 바꾸고 `--both`를 생략합니다. 공급자와 데이터 이전 여부를 직접 선택하려면 `bash scripts/msa-migrate.sh`를 실행해도 됩니다.

### 방법 B. 기존 데이터가 필요 없는 신규 환경

모놀리스가 같은 포트를 점유 중이라면 먼저 데이터 보존 여부를 확인한 뒤 종료합니다. 새 데이터만 만들 팀원은 다음 명령으로 시작합니다.

```bash
bash scripts/msa-migrate.sh --fresh --provider openai
```

### 방법 C. 이미 MSA 사용 중

기존 `.env.msa` 및 볼륨을 유지하고 다음만 실행합니다.

```bash
bash scripts/msa-local.sh start
```

기존 설정을 그대로 사용하려면 migrate를 다시 실행할 필요가 없습니다. `.env.msa`만 유실된 경우에는 기존 DB 계정/비밀번호와 Gmail 암호화 키를 먼저 복구한 뒤 담당자와 확인하세요.

### 입력해야 하는 정보

| 설정 | 팀원이 준비할 내용 |
| --- | --- |
| OpenAI | 기존 `.env`에 키가 있으면 이전, 없으면 프롬프트에서 비공개 입력 |
| Bedrock | 승인된 LLM 모델/추론 프로필 ID, AWS Access Key·Secret Key·(임시 키인 경우) Session Token, 필요 시 Region |
| SMTP | 기존 MAIL_HOST·MAIL_USERNAME·MAIL_PASSWORD 등 이전, 없으면 인증번호는 로컬 로그로 확인 |
| Gmail | 기존 OAuth 클라이언트·리디렉션 URI·토큰 암호화 키 이전, 없는 값은 개인/팀 설정에 따라 입력 |
| JWT·서비스 DB | 기존 MSA 스크립트가 로컬 기본 설정과 RSA 키 준비 |

키는 Git/메신저에 올리지 않습니다. Bedrock 권한 또는 Google OAuth 승인이 없으면 팀 담당자에게 요청하세요. AWS CLI 프로필을 이미 인증했다면 `--aws-profile YOUR_PROFILE` 옵션으로 인증정보를 가져올 수 있습니다. 기존 임시 키가 만료됐을 때도 같은 옵션을 사용합니다.

스크립트가 비용이 발생할 수 있는 작업을 안내하면 내용을 확인한 뒤 YES를 입력합니다. 정상 종료 메시지 `MSA ready.`를 확인한 후 다음 단계로 이동합니다.

### 자동 처리 범위

- .env.msa가 없으면 템플릿을 이용하고 기존 .env에서 OpenAI, SMTP, Google 로그인, Gmail OAuth 및 해당 암호화 키를 필요한 경우만 복사합니다. 기존 MSA의 비어 있지 않은 값을 우선합니다. 없는 값은 개인별로 입력해야 합니다. application-secret.yml 및 다른 레포의 .env는 자동으로 읽거나 복사하지 않습니다.
- OpenAI/Bedrock 설정·키를 로컬에 보관하고 공급자 모델 ID를 별도 프리셋으로 유지합니다. 키와 DB/원본 백업은 Git에서 제외됩니다. 비밀값을 출력하지 않습니다.
- RSA 키, 서비스별 DB 계정, 포트, gateway는 기존 msa-local.sh start를 활용합니다.
- monolith 모드: 대기 중인 SQS 작업 확인 → 쓰기 컨테이너 정지 → public DB 덤프와 LocalStack S3 객체 백업·해시 확인 → 신규 MSA 기동 → 빈 대상 확인 → 기존 cutover SQL과 데이터 대조 → 객체 복원·해시 검증. 원본 컨테이너를 삭제하지 않습니다.
- 현재 MSA의 READY 상태·비삭제 문서의 유효 AI_INDEX 청크만 재임베딩합니다. 수동 근거와 오래된 추출 버전은 제외합니다. 원문 PDF를 다시 파싱하거나 기존 청크 ID를 변경하지 않습니다.
- OpenAI text-embedding-3-small 및 Bedrock Titan v2 모두 1024차원. 각 프로필별 존재하는 동일 해시의 벡터는 재사용하고, 누락된 것만 저장합니다.
- 첫 실행과 모델 변경에서 선택한 LLM 및 임베딩 모델의 소량 합성 입력 호출을 확인합니다. 실제 계약 문서 분석, SMTP 발송, Gmail OAuth 승인, PDF 이미지 전사까지 검증한 것은 아닙니다.

## STEP 4. 프론트 실행 및 실제 동작 확인

기존 터미널에서 MSA가 실행 중인 상태로 weave-infra에서 새 터미널을 열고 실행합니다.

```bash
bash scripts/msa-local.sh frontend
```

브라우저에서 http://localhost:5173 을 엽니다. 로그인 토큰이 만료되거나 RSA 키가 변경됐다면 다시 로그인합니다.

기존 데이터를 이전한 경우, 프로젝트·문서 목록과 실제 PDF/엑셀 다운로드, 기존 변경 요청/견적을 확인합니다. 신규 환경이라면 프로젝트와 문서를 등록합니다. AI 분석 1건을 실제로 실행해 단계별 결과가 정상인지 확인하세요(실제 모델 비용 발생 가능).

SMTP를 설정하지 않았다면 회원가입 인증번호는 다른 weave-infra 터미널에서 확인합니다.

```bash
bash scripts/msa-local.sh code
```

설정과 모델별 임베딩 상태도 확인합니다.

```bash
bash scripts/msa-local.sh doctor
bash scripts/msa-local.sh embed status
```

임베딩 출력의 `schema_ready: true`, `missing: 0`, `conflicts: 0`을 확인합니다. `--both`를 사용하지 않았다면 비활성 모델에 누락이 표시될 수 있습니다. 새 문서가 없는 환경에서는 청크 수가 0일 수 있습니다.

## STEP 5. 평상시 실행 / PR 병합 후 최신 코드 반영

최초 이전은 한 번만 합니다. 이후에는 PR 병합된 레포에서 STEP 1-2의 Git 상태 확인과 dev pull을 하고, weave-infra에서 다음을 실행합니다.

```bash
bash scripts/msa-local.sh start
```

이 명령은 내부적으로 `docker compose up -d --build`를 실행합니다. 변경된 이미지 레이어는 다시 빌드하고 변경되지 않은 레이어는 캐시를 재사용합니다. 일반적인 소스 업데이트에서는 DB·Vector DB·LocalStack 볼륨을 삭제하지 않습니다.

| 변경된 레포 | 반영 방법 |
| --- | --- |
| weave-msa | 최신 dev pull → start (서비스 이미지 재빌드/필요 시 컨테이너 재생성) |
| weave-ai-agent | 최신 dev pull → start (AI 이미지 재빌드, 서버/워커 반영) |
| weave-infra | 최신 dev pull → start (Compose 변경 반영); 스크립트/문서만 변경 시 해당 명령 재실행 |
| weave-frontend | 최신 dev pull → 개발 서버 재실행; package-lock.json이 바뀌면 npm ci 후 실행 |

연관 PR이 연달아 병합됐다면 네 레포를 모두 맞춘 후 start를 한 번만 실행해도 됩니다. 매번 migrate를 실행하거나 재임베딩할 필요는 없습니다. PR에 새로운 DB 마이그레이션 또는 환경변수 안내가 있다면 별도로 확인합니다.

프론트 개발 서버를 종료한 뒤 다시 실행합니다.

```bash
bash scripts/msa-local.sh frontend
```

## STEP 6. OpenAI ↔ Bedrock 모델 변경 및 임베딩 추가

MSA가 실행 중이고 분석/색인 작업이 없는 상태에서 weave-infra 터미널에서 실행합니다.

```bash
# OpenAI로 변경
bash scripts/msa-local.sh model openai

# Bedrock으로 변경
bash scripts/msa-local.sh model bedrock

# AWS 임시 키 갱신과 Bedrock 전환을 함께 실행
bash scripts/msa-local.sh model bedrock --aws-profile YOUR_PROFILE
```

현재 모델을 그대로 두면서 양쪽 임베딩만 준비할 때:

```bash
bash scripts/msa-local.sh embed both
bash scripts/msa-local.sh embed status
```

embed status는 외부 모델 호출을 하지 않습니다. 새 모듈이 포함된 AI 이미지를 먼저 빌드해야 합니다(start 또는 model 명령). embed both는 현재 활성 모델을 변경하지 않습니다. model은 선택 모델의 누락된 임베딩을 먼저 채우고, LLM·임베딩·PDF 전사 공급자를 함께 바꾼 후 AI 컨테이너를 재생성합니다. 단순 docker restart는 변경된 환경변수를 반영하지 않습니다. 두 프로필이 이미 완전하면 문서 재임베딩은 생략되지만 연결 확인용 소량 호출은 발생합니다.

## STEP 7. 사용 종료

프론트 터미널에서 Ctrl+C를 누른 후 weave-infra에서:

```bash
bash scripts/msa-local.sh stop
```

다음 사용 시에는 start와 frontend만 다시 실행합니다. reset이나 down -v는 사용하지 않습니다.

## STEP 8. 백업과 복구 리허설

중요한 변경 전이나 정기적으로 서비스 DB·지식베이스 벡터·문서 원본·임베딩 설정을 백업하고, 최근 백업이 실제로 복원되는지 확인합니다. 자세한 대상·검증 항목은 [백업·복구 가이드](backup-restore.md)를 따릅니다.

```bash
bash scripts/msa-local.sh backup     # .msa-backups/<시각>/ 에 DB·벡터·원본(MinIO objects)·.env.msa·manifest 저장
bash scripts/msa-local.sh rehearsal  # 임시 PG 컨테이너에 복원→스키마·행 수·읽기 전용 검증→자동 정리
bash scripts/msa-local.sh backups    # 목록과 리허설 여부
```

실행 중인 스택을 멈추지 않으며, 임시 컨테이너는 자동 삭제됩니다. 리허설은 백업 시점의 스키마·행 수와 대조하므로 백업 이후 새 데이터가 생겼으면 실패할 수 있습니다. 이 때는 라이브를 초기화하지 말고 새 백업으로 다시 실행합니다. `.msa-backups/`는 비밀값을 포함하므로 공유하지 않습니다.

문서 원본(PDF/엑셀)은 최신 dev에서 MinIO(`weave-msa-minio`, 버킷 `weave-dev-files`)에 있으므로 백업이 함께 `objects/<key>`로 저장하고 리허설에서 키·크기·SHA-256을 대조합니다. MinIO가 실행 중이어야 `backup`이 동작합니다.

## 오류 해결 가이드

| 증상 | 확인 및 해결 |
| --- | --- |
| scripts 파일이 없거나 신규 AI 모듈을 찾지 못함 | 관련 레포의 dev 병합 및 pull 여부를 확인하고 start로 이미지를 다시 빌드 |
| 포트 사용 중 | 기존 모놀리스 또는 다른 로컬 서비스 확인. 데이터 이전 전에는 기존 컨테이너를 삭제하지 않음 |
| Existing MSA volumes/DB detected | 이미 MSA 볼륨이 존재함. 자동 이전 중단. 기존 데이터 확인 후 담당자에게 문의 |
| SQS 대기/실행 작업 있음 | 새 작업 등록 중단, 기존 작업 종료 확인 후 재시도 |
| 원본 파일 누락 또는 DB 스키마 불일치 | 초기화하지 말고 백업 및 원본 상태를 담당자와 확인 |
| Bedrock 권한/인증 오류 | 승인 모델·Region·IAM 권한·키 만료 여부 확인; AWS CLI 사용 시 --aws-profile로 갱신 |
| embed status에서 missing이 0보다 큼 | 현재 모델 또는 두 모델의 누락분만 embed 명령으로 생성 |
| conflicts가 0보다 큼 | 청크와 기존 벡터 정보 불일치. 강제 덮어쓰기나 삭제 대신 담당자에게 문의 |
| 인증번호가 오지 않음 | SMTP 미설정이면 msa-local.sh code로 확인 |
| Backup ready는 나왔으나 rehearsal가 실패 | 백업 이후 라이브 데이터가 바뀌었을 수 있음. 라이브 초기화 금지, 새 backup 후 rehearsal 재실행 |
| rehearsal 도중 임시 컨테이너 종료 | `weave-dr-check-*` 컨테이너·`weave.local.check` 라벨 볼륨/네트워크만 정리; 라이브는 시작/종료하지 않음 |
| 로그인 또는 Gmail 연결 오류 | 다시 로그인하고 OAuth 설정과 기존 토큰 암호화 키 확인 |
| 최신 코드가 화면에 반영되지 않음 | dev pull 후 start 및 frontend 재실행; 프론트 의존성 변경 시 npm ci |

문제가 발생하면 weave-infra 터미널에서 `bash scripts/msa-local.sh doctor`, `bash scripts/msa-local.sh status`를 실행하고 비밀값이 포함되지 않은 오류 내용만 팀에 공유합니다.

## 안전 및 실패 처리

- 팀원마다 개인 AWS/OpenAI 키, 승인 모델과 OAuth 설정이 필요할 수 있습니다. IAM 권한 생성·Google OAuth 승인을 대신하지 않습니다.
- 작업 중에는 화면에서 새로운 분석/색인을 실행하지 마세요. 큐의 대기/실행 중 메시지가 있으면 중단합니다. 임시 AWS 키가 만료되면 --aws-profile로 갱신합니다.
- 이미 사용 중인 MSA 데이터가 있으면 --from-monolith는 중단합니다. 기존 MSA를 유지하려면 start 또는 --fresh를 사용합니다. 자동 병합 및 데이터 삭제는 지원하지 않습니다.
- 기존 LocalStack이 삭제되었거나 원본 파일이 사라진 경우 DB만으로 PDF/엑셀 원본을 복원할 수 없습니다. 원본 파일을 복구한 뒤 재시도해야 합니다.
- DB 버전/스키마 차이, 중복 직군, 데이터 검증 불일치, 원본 객체 유실 등이 발생하면 안전하게 중단합니다. 원본 백업은 .msa-backups/에 저장됩니다. 이 폴더는 실제 데이터/비밀값을 포함할 수 있으므로 공유하지 않습니다. 이전 중 실패한 MSA에는 부분 데이터가 남을 수 있어 자동 재실행하지 않습니다. reset 또는 down -v를 사용하지 말고 담당자와 확인합니다.
- Gmail 연결 토큰이 있다면 기존 GMAIL_TOKEN_KEY_BASE64의 일치가 필요합니다. 값의 출처를 확인할 수 없으면 이전을 중단합니다. OAuth redirect URI는 로컬 gateway 포트와 등록된 Google Console 설정에 맞아야 합니다.
- 257건은 특정 개발자의 기존 사례일 뿐이며 실제 청크 수는 각 팀원 DB에 따라 달라집니다.

## PR 전 검증

```bash
bash -n scripts/msa-local.sh
bash -n scripts/msa-migrate.sh
python3 -m unittest discover -s scripts -p 'test_msa_maintenance.py'
python3 -m unittest discover -s scripts -p 'test_msa_backup.py'
python3 -m py_compile scripts/msa-maintenance.py scripts/msa-backup.py
```

별도의 폐기 가능한 로컬 Docker 환경에서 fresh/monolith 전환, 누락 벡터 재생성, 양쪽 공급자 전환, OAuth/SMTP/PDF 및 실제 CR 분석을 검증한 뒤 팀에 배포합니다.
