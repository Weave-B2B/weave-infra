# AGENTS.md — Weave 로컬 MSA 작업 지침

## 적용 범위

이 지침은 weave-infra 및 관련 sibling 레포의 **로컬 개발 환경**에 적용한다. 운영 EKS/RDS 배포·전환에는 로컬 스크립트를 사용하지 않는다. 상세 팀원 안내는 [README.md](README.md)와 [MSA 로컬 실행 & 데이터 이전 가이드](docs/msa-local-migration.md)를 먼저 확인한다.

## 요청별 실행 명령

모든 명령은 `weave-infra` 디렉터리에서 실행한다. 기존 MSA의 일상 실행에 최초 이전 스크립트를 반복 실행하지 않는다.

| 사용자 요청 | 사용할 명령 |
| --- | --- |
| 모놀리스에서 최초 MSA 전환 (기존 데이터 이전) | `bash scripts/msa-migrate.sh --from-monolith --provider openai` 또는 `--provider bedrock` |
| 데이터 없이 새 MSA 환경 구축 | `bash scripts/msa-migrate.sh --fresh --provider openai` 또는 `--provider bedrock` |
| 기존 MSA 실행 | `bash scripts/msa-local.sh start` |
| 최신 앱 PR 반영·선택 빌드·안전한 교체 | `bash scripts/msa-local.sh update` (계획만: `update --dry-run`) |
| 미커밋 로컬 코드·worktree 스냅샷 빌드·안전한 교체 | `bash scripts/msa-local.sh dev` (계획만: `dev --dry-run`) |
| 프론트 실행 (별도 터미널) | `bash scripts/msa-local.sh frontend` |
| OpenAI 전환 | `bash scripts/msa-local.sh model openai` |
| Bedrock 전환 | `bash scripts/msa-local.sh model bedrock` |
| AWS 임시 자격 증명 갱신 및 Bedrock 전환 | `bash scripts/msa-local.sh model bedrock --aws-profile PROFILE` |
| 양쪽 모델의 누락 임베딩 생성 (활성 모델 유지) | `bash scripts/msa-local.sh embed both` |
| 모델별 임베딩 상태 확인 (읽기 전용, API 호출 없음) | `bash scripts/msa-local.sh embed status` |
| 서비스 DB·지식베이스 벡터·문서 원본(MinIO)·임베딩 설정 백업 | `bash scripts/msa-local.sh backup` |
| 백업을 임시 DB로 복원해 복구 검증 (자동 정리) | `bash scripts/msa-local.sh rehearsal` |
| 백업 목록·리허설 여부 확인 | `bash scripts/msa-local.sh backups` |
| 환경·실행 설정 진단 | `bash scripts/msa-local.sh doctor` |
| 컨테이너 및 큐 상태 확인 | `bash scripts/msa-local.sh status` |
| 서비스 경로·JWKS 확인 | `bash scripts/msa-local.sh check` |
| 서비스 로그 | `bash scripts/msa-local.sh logs SERVICE` |
| SMTP 미설정 시 로컬 인증번호 확인 | `bash scripts/msa-local.sh code` |
| 정상 종료 (데이터 유지) | `bash scripts/msa-local.sh stop` |

최초 전환에서 양쪽 임베딩을 미리 준비하려면 `--both`를 추가한다. 공급자 선택, 기존 데이터 이전 여부, API 비용 발생 가능성을 확인하고 실행한다. 기존 MSA 데이터가 있으면 `--from-monolith`를 실행하지 않는다. `embed status`에 필요한 모듈이 이미지에 없으면 최신 AI 코드를 확인한 뒤 `start`로 빌드한다.

## 백업과 복구 리허설

- `backup`은 실행 중인 스택을 멈추지 않고 서비스 DB(`public` 제외)·지식베이스 벡터 테이블·**문서 원본(MinIO `weave-dev-files`, `objects/<key>`)**·`.env.msa`와 임베딩 프로필을 `.msa-backups/<시각>/`에 `manifest.json`(해시·테이블·행 수·스키마·객체 목록)과 함께 저장한다. 폴더는 0700, 파일은 0600이며 Git에서 제외된다.
- `rehearsal`은 백업 파일 해시를 manifest와 대조한 뒤, 라이브와 같은 PostgreSQL 메이저의 일회용 컨테이너에 복원해 스키마·행 수를 비교하고 쓰기가 거부되는지(읽기 전용) 확인한다. 원본 객체는 키·크기·SHA-256을 manifest와, 객체 목록을 라이브 MinIO와 대조한다. 결과는 `rehearsal.json`에 남기고 임시 컨테이너·네트워크·볼륨은 자동 삭제한다. 라이브 DB·볼륨·MinIO는 건드리지 않는다.
- 백업 이후 라이브에 새 데이터가 쌓이면 행 수가 달라 리허설이 실패할 수 있다(스키마 일치·해시 일치가 핵심). 실패 시 라이브를 초기화하지 말고 새 백업으로 다시 실행한다.
- 최신 dev의 로컬 S3→MinIO 전환(#132)으로 원본 문서는 MinIO에 있다. MinIO 접근은 `localstack/localstack:3.8` 이미지의 `aws` CLI를 일회용 컨테이너(`--network container:weave-msa-minio`)로 띄워 사용하며, 자격증명은 `.env.msa`의 `MINIO_ROOT_USER/PASSWORD`(없으면 compose 기본값)를 프로세스 안에서만 쓴다. 비밀번호를 로그·문서·manifest에 남기지 않는다.
- 운영(EKS/RDS·S3)의 자동 백업 설계와 절차는 [백업·복구 가이드](docs/backup-restore.md)를 따른다. 운영 리소스 생성·복원은 사용자 승인 없이 실행하지 않는다.

## 최신 PR 반영

- 관련 PR의 dev 병합 및 호환 버전을 확인한다. `weave-infra`, `weave-ai-agent`, `weave-msa`, `weave-frontend`는 별도 레포다. 인프라만 업데이트해서 나머지 레포도 반영되었다고 가정하지 않는다.
- 각 레포에서 `git status --short`로 작업 중인 변경을 확인한다. 사용자 변경이 있다면 덮어쓰거나 강제 checkout/reset하지 않는다. 사용자가 최신 dev 반영을 요청한 경우 깨끗한 레포에서 `git switch dev`, `git pull --ff-only origin dev`를 사용한다.
- 최초 전환 스크립트는 weave-msa가 없을 때만 clone한다. 기존 레포는 자동 갱신하지 않는다. 기존 모놀리스 데이터 이전을 위해 weave-backend와 기존 컨테이너를 보존한다.
- 기존 환경의 최신 앱 PR 반영은 `bash scripts/msa-local.sh update`를 사용한다. 미커밋 변경이 없는 앱 레포의 dev를 fast-forward하고 변경된 앱만 빌드·정상 종료·재생성한다. AI API·worker는 같은 이미지로 교체하고 DB·큐는 유지한다. 인프라 자체는 자동 pull하지 않는다. 상세 범위·중단 복구는 [갱신 안내](docs/msa-local-update.md)를 따른다. 최초/전체 기동은 기존 `start`, 프론트는 의존성 변경 시 npm ci 후 개발 서버를 재실행한다.
- 환경변수 변경은 단순 docker restart로 반영되지 않는다. 모델 전환 스크립트의 검증 및 컨테이너 재생성 기능을 사용한다.

## 개발 에이전트의 수정·검증

- [공통 개발·검증 절차](docs/agent-development-loop.md)에 따라 **관련 테스트 → 작업 코드 반영·안전한 교체 → 기동 확인·E2E → 결함 수정·재검증**을 진행한다. 문서만 바뀌면 실행 서버를 교체하지 않는다.
- 현재 `update`와 `update --no-pull`은 깨끗한 checkout 전용이다. 미커밋 수정 코드나 별도 worktree를 반영할 때는 `bash scripts/msa-local.sh dev [--root PATH] [--ai-repo PATH] [--msa-repo PATH] [--frontend-repo PATH] [--dry-run]`을 사용한다(임시 커밋·stash/reset으로 `update`를 우회하지 않는다). `dev` 모드는 원격 pull·파일 감시 없이 명시한 작업 트리의 비공개 스냅샷을 빌드해 기존 `weave-local-msa` 스택의 변경된 앱만 안전하게 교체하며, FE는 기존 로컬 Vite 서버를 유지하고 실제 업무 E2E는 별도 검증한다.
- 기존 작업·데이터와 승인 범위를 보존하고, 실제 수정 코드의 검증 결과와 미실행 범위를 구분해 보고한다. 별도 요청 없이 커밋·push·PR·병합·운영 배포는 하지 않는다.

## 데이터 및 비밀정보 보호

- 사용자 명시 승인 없이 데이터 이전, 유료 모델 호출, 서비스 중단, 외부 배포, commit/push/PR/merge를 수행하지 않는다. 특히 이전 및 모델 변경 중에는 새로운 분석·색인 요청을 발생시키지 않는다.
- `reset`, `down -v`, Docker 볼륨 삭제/prune, 기존 DB 덮어쓰기, 강제 초기화는 기본 해결책으로 사용하지 않는다. 기존 모놀리스의 LocalStack 원본 파일은 백업 전 제거/재생성하지 않는다.
- `.env.msa`, `.env`, `.local-keys/`, `.msa-backups/`의 비밀값 및 사용자 데이터를 출력·커밋·공유하지 않는다. 기존 설정과 백업을 보존한다. IAM 자격 증명 및 OAuth 설정을 임의 생성하거나 외부로 전송하지 않는다.
- OpenAI와 Bedrock의 임베딩은 모두 1024차원이지만 서로 다른 프로필로 저장한다. 기존 벡터를 삭제하지 않고 누락분만 생성한다. 충돌이 발생하면 덮어쓰지 말고 중단한다. 개인 환경의 청크 수를 다른 팀원 환경에 가정하지 않는다.
- 이관 대상에 기존 데이터가 있거나 원본 파일 유실, SQS 작업 진행 중, 스키마 불일치, 인증 실패가 발생하면 중단하고 원인을 보고한다. 실패한 이전을 초기화로 해결하지 않는다.
- 실제 수행한 명령과 검증 결과, 미검증 항목을 구분해서 보고한다. 정적 검사만 통과했다고 전체 데이터 이전이나 실제 AI 분석이 성공했다고 주장하지 않는다.
