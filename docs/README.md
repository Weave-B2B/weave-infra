# docs

weave-infra의 안내·절차 문서 모음이다. 폴더별 설정 설명은 각 폴더의 README에 있다([루트 README의 문서 찾기](../README.md#문서-찾기)).

## 로컬 개발

| 문서 | 내용 | 읽는 사람 |
|---|---|---|
| [local-run-guide.md](local-run-guide.md) | 모놀리스 로컬에서 AI까지 띄워 문서 업로드부터 AI 분석까지 확인하기 | 클라우드·디자인·기획 팀원 |
| [msa-local-migration.md](msa-local-migration.md) | 로컬 MSA 처음 설정, 모놀리스 데이터 이전, OpenAI·Bedrock 모델 전환 | 로컬 MSA를 처음 쓰는 팀원 |
| [msa-local-update.md](msa-local-update.md) | 기존 로컬 MSA에 최신 코드 반영 (`update`, `dev`) | 개발자 |
| [agent-development-loop.md](agent-development-loop.md) | 개발 에이전트의 수정 → 실행 → 검증 절차 | 개발 에이전트, 개발자 |

## dev 배포 설정 반영

| 문서 | 내용 | 읽는 사람 |
|---|---|---|
| [clarifier-env-rollout.md](clarifier-env-rollout.md) | Clarifier 환경 변수 위치와 안전하게 켜는 순서 | AI 팀, 클라우드 팀 |
| [worker-concurrency-rollout.md](worker-concurrency-rollout.md) | AI 워커 동시 처리 4/1/3 설정과 적용 순서 | AI 팀, 클라우드 팀 |
| [dlp-pilot.md](dlp-pilot.md) | 개발 서버 DLP(외부 전송 전 개인정보 보호) 검증과 복구 | AI 팀, 클라우드 팀 |

## 운영

| 문서 | 내용 | 읽는 사람 |
|---|---|---|
| [backup-restore.md](backup-restore.md) | 백업 대상·RPO/RTO, 로컬 백업·복구 리허설, 운영(RDS·S3) 자동 백업 설계 | 클라우드 팀 |

운영 백업 적용 명령은 [eks/backup/README.md](../eks/backup/README.md), 배포 롤백은 [argocd/README.md](../argocd/README.md#롤백)에 있다.
