# scripts

로컬 MSA 환경을 다루는 도우미 스크립트와 그 테스트다. dev(EKS) 배포에는 쓰지 않는다.
명령별 사용법은 [루트 README의 MSA 로컬 실행](../README.md#msa-로컬-실행-composelocal-msayaml)과 [AGENTS.md](../AGENTS.md)에 있다.

## 스크립트

진입점은 `msa-local.sh` 하나다. 나머지 Python 파일은 `msa-local.sh`가 명령에 따라 부른다.

| 파일 | `msa-local.sh` 명령 | 하는 일 |
|---|---|---|
| `msa-local.sh` | `start`, `stop`, `reset`, `status`, `logs`, `check`, `code`, `frontend`, `accounts` | 로컬 MSA 띄우기·끄기·상태 확인. 아래 명령을 Python 스크립트로 넘긴다 |
| `msa-migrate.sh` | (`migrate`의 단축 명령) | `bash scripts/msa-migrate.sh ...`는 `msa-local.sh migrate ...`와 같다 |
| `msa-maintenance.py` | `migrate`, `model`, `embed`, `doctor` | 최초 MSA 설정·모놀리스 데이터 이전, 모델(OpenAI·Bedrock) 전환, 임베딩 준비·상태 확인, 환경 진단 |
| `msa-update.py` | `update` | 앱 레포 최신 dev 받기 → 바뀐 앱만 빌드 → 진행 중 작업 종료 대기 → 교체 |
| `msa-dev.py` | `dev` | 커밋하지 않은 로컬 코드·worktree를 스냅샷으로 빌드해 교체 (원격 pull 없음) |
| `msa-backup.py` | `backup`, `backups`, `rehearsal` | 서비스 DB·지식베이스 벡터·문서 원본(MinIO) 백업, 백업 목록, 일회용 DB로 복구 리허설 |

- `reset` 말고는 DB·볼륨·큐를 지우거나 다시 만들지 않는다. 기존 데이터가 있거나 상태가 맞지 않으면 멈추고 이유를 알려 준다.
- 비밀값(`.env.msa`, `.local-keys/`, `.msa-backups/`)은 출력하거나 Git에 올리지 않는다.
- Python 3.9 이상이 필요하다.

## 테스트

모두 오프라인 테스트다. 임시 Git 저장소와 가짜 데이터를 쓰고, 실제 `.env.msa`·DB·큐·클러스터는 건드리지 않는다.

```bash
# weave-infra 폴더에서
python3 -m unittest discover -s scripts -p 'test_*.py'
```

| 테스트 | 대상 | 필요한 것 |
|---|---|---|
| `test_msa_maintenance.py` | `msa-maintenance.py` | |
| `test_msa_update.py` | `msa-update.py` | git |
| `test_msa_dev.py`, `test_msa_dev_review.py` | `msa-dev.py` | git |
| `test_msa_backup.py` | `msa-backup.py` | |
| `test_worker_concurrency_config.py` | 로컬 Compose와 dev Kustomize의 워커 슬롯 4/1/3 | PyYAML, docker compose, kubectl |
| `test_mail_dlp_config.py` | dev ai-agent DLP 설정 렌더링 | PyYAML, kubectl |
| `test_msa_update_docker.py` | 임시 컨테이너로 정상 종료 확인 | Docker, `WEAVE_UPDATE_DOCKER_TESTS=1`일 때만 실행 |
| `test_msa_dev_docker.py` | 스냅샷 이미지 빌드·실행 | Docker, `WEAVE_DEV_DOCKER_TESTS=1`일 때만 실행 |

- PyYAML이 없으면 설정 렌더링 테스트 2개가 `ModuleNotFoundError: No module named 'yaml'`로 실패한다. 다른 테스트에는 영향이 없다.
- Docker 테스트 2개는 기본으로 건너뛴다. 켜려면 환경 변수를 붙인다: `WEAVE_UPDATE_DOCKER_TESTS=1 python3 -m unittest discover -s scripts -p 'test_msa_update_docker.py'`

관측 알림 규칙 테스트는 [`eks/observability/tests/`](../eks/observability/README.md#알림-규칙-테스트)에 따로 있다.
