# 로컬 코드 갱신·선택 빌드·컨테이너 교체

기존 MSA 환경에서 사용한다. DB·벡터 DB·LocalStack은 그대로 두고 앱만 교체한다.

```bash
# weave-infra에서 실행
bash scripts/msa-local.sh update --dry-run  # 현재 checkout 기준 계획, fetch/교체 없음
bash scripts/msa-local.sh update            # 앱 레포 최신 dev 받기 + 필요한 앱만 교체
bash scripts/msa-local.sh update ai         # AI API·worker만 교체 대상으로 선택
bash scripts/msa-local.sh update change     # change-service + 작업 보호를 위한 AI 재기동
bash scripts/msa-local.sh update --no-pull   # 원격 갱신 없이 깨끗한 현재 checkout 사용
bash scripts/msa-local.sh dev --dry-run       # 미커밋 로컬 작업 트리·worktree 교체 계획만 확인(원격 갱신·빌드 없음)
bash scripts/msa-local.sh dev                 # 미커밋 로컬 작업 트리 비공개 스냅샷 빌드·안전한 교체
bash scripts/msa-local.sh dev ai --root ../weave-infra --ai-repo ../weave-ai-agent-wt  # 명시적 런타임 루트·worktree 지정
```

## 동작

1. 로컬 Docker, 이 경로의 Compose 스택 소유권, 기존 기반 서비스 상태와 설정·키를 확인한다. 최초 구축·데이터 이전·키 생성은 하지 않는다.
2. sibling `weave-ai-agent`, `weave-msa`, `weave-frontend`가 깨끗한 dev인지 확인하고 origin/dev를 fetch한다. AI·MSA는 먼저 fast-forward하고 FE는 백엔드 교체 성공 후 갱신해, 빌드 실패 시 기존 백엔드에 새 FE가 먼저 붙지 않도록 한다. 미커밋/미추적 변경, 다른 브랜치, 로컬 전용 커밋·분기에서는 중단한다. reset/stash/강제 checkout은 하지 않는다. `--no-pull`은 깨끗한 다른 작업 브랜치도 사용할 수 있다.
3. 빌드 입력의 내용·실행 권한과 Compose 설정의 해시를 비교해 필요한 앱만 선택한다. MSA의 shared-lib·공통 Gradle 변경은 관련 서비스에 함께 반영한다. 성공 이미지에는 소스 해시를, 컨테이너에는 소스·설정 해시를 기록한다. 도입 전 컨테이너에는 이 기록이 없으므로 첫 실행은 선택 범위를 한 번 빌드·교체한다.
4. 기존 서버를 유지한 채 새 이미지를 먼저 빌드한다. 실패하면 컨테이너를 중지하지 않는다. 후보는 변경 가능한 `:local` 태그 대신 별도 `:dev-내용해시`로 빌드하고, 실제 교체 시에는 불변 image ID로 고정한다.
5. worker → AI API → 교체 대상 MSA 순서로 정상 종료를 기다린다. 처리 중에는 나머지 서비스가 살아 있어 worker가 결과 발행·ACK를 마칠 수 있다. 기본 600초이며 `--drain-timeout 1200`처럼 조절한다. Docker 강제 종료 기한은 비활성화하고, 도구의 대기시간을 넘기면 새 worker를 시작하지 않은 채 중단한다. 이전 worker가 뒤늦게 정상 종료할 수 있으므로 status를 확인하고 update를 재실행한다.
6. MSA 기동 확인 → AI API health 확인 → 같은 이미지의 worker 시작 순서로 진행한다. MSA를 교체했으면 Gateway도 재생성해 Nginx의 이전 컨테이너 IP 캐시를 갱신한다. `--no-deps --no-build --pull never`로 지정된 앱만 재생성한다. DB 마이그레이션은 앱의 기존 Flyway 동작을 따르며 이 도구가 SQL·이력을 초기화하거나 repair하지 않는다. 기동 실패 시 자동 DB/이미지 롤백은 하지 않는다. 큐와 데이터는 보존하고 원인을 해결한 뒤 재실행한다.
7. JWKS·서비스 경로·AI health·worker 실행 상태·API/worker image ID 및 기반 컨테이너 ID 유지를 확인한다. 성공 이력은 Git에서 제외된 `.msa-update/last-success.json`에 SHA·해시·이미지/컨테이너 ID만 저장한다. 비밀값과 전체 Compose config는 출력·저장하지 않는다.

`weave-infra` 자체는 실행 중인 도구·설정을 덮어쓰지 않도록 자동 pull하지 않는다. 인프라의 새 변경을 적용할 때는 먼저 이 레포를 안전하게 갱신하고 명령을 실행한다. FE 소스도 갱신하지만 다른 터미널의 Vite 프로세스는 종료하지 않는다. FE 의존성이 바뀌면 `npm ci` 후 개발 서버를 재시작한다.

아무 변경이 없으면 재빌드·재시작하지 않는다. 동시에 두 update를 실행할 수 없다. 빌드 중 소스·checkout·설정/키가 바뀌거나 다른 작업이 컨테이너를 교체하면 중단한다. `weave-verify-*`, `weave-clarify-*`, 모놀리스·운영 환경에는 적용하지 않는다. 기본 이미지·Gateway 버전을 새로 바꿨다면 필요한 외부 이미지가 로컬에 준비돼 있어야 한다(교체 도중 자동 pull하지 않음).

이는 **한 번의 명령으로 갱신·교체하는 자동화**다. 파일 저장 감시, 주기적 pull, Git hook, 백그라운드 업데이트는 설치하지 않는다. 업데이트 중 새 분석·업로드를 시작하지 않는 것이 좋다. 작업 도중 로컬 스택의 일시적인 API 중단은 발생한다.

## 미커밋 로컬 개발 모드 (`dev`)

`update`와 달리 `dev`는 깨끗한 `dev` 브랜치를 요구하지 않으며, 원격 `fetch`/`pull`이나 파일 감시(watch) 없이 지정한 작업 트리의 현재 상태(미커밋 수정, 새 추적 안 된 파일, 삭제 반영, 작업 브랜치/worktree)를 반영한다.

- **명시적 런타임 루트 및 소스 경로:** `--root PATH`로 기존 `weave-local-msa` 스택(`.env.msa`, `compose.local-msa.yaml`)을 지정하고, `--ai-repo`, `--msa-repo`, `--frontend-repo`로 Git 최상위(top-level) 작업 경로를 지정할 수 있다(미지정 시 `--root`의 형제 디렉터리).
  `msa-local.sh`는 먼저 인프라 디렉터리로 이동하므로 상대 경로도 그 위치를 기준으로 해석한다. 에이전트는 혼동을 피하도록 옵션에 절대 경로를 사용한다.
- **비공개 스냅샷 빌드:** 원본 작업 디렉터리에서 직접 빌드하지 않고, Dockerfile `COPY` 범위와 `.dockerignore`(중첩 패턴·부정 `!` 포함)를 적용하고 비밀 파일(`.env`, `.env.*`, `application-secret*.yml/yaml`, 키 파일), 캐시·빌드 산출물(`__pycache__`, `build`, `.gradle`), 런타임 데이터(`data/index`, `*.sqlite*`), `.git`을 제외한다. 빌드 대상 심볼릭 링크는 거절한다. 스냅샷 루트는 호스트에서 `0700`으로 보호하며, 내부 파일·디렉터리는 이미지의 일반 사용자도 읽을 수 있게 `0644`/`0755`로 정규화한다. Dockerfile과 `.dockerignore`는 빌드 제어 파일로 반드시 포함하고, 스냅샷 내용·실행 권한 해시가 계획과 같은지 빌드 전에 검증한다.
- **빌드 중 변경 감지 및 안전 교체:** 후보 이미지 빌드 중 소스 수정/추가/삭제, HEAD 이동, `.env.msa`/`.local-keys` 변경 또는 컨테이너 교체가 감지되면 컨테이너를 중지하지 않고 즉시 중단한다. `update`와 동일한 `.msa-update/update.lock`으로 직렬화되며, 정상 종료 대기(`--drain-timeout`), API/worker 동일 불변 image ID, MSA 변경 시 Gateway 재기동, 기반 컨테이너(`postgres`, `vector-db`, `localstack`) 보존, 자동 DB 롤백 미수행 원칙을 그대로 따른다.
- **프론트엔드 및 이력:** `weave-frontend`는 경로·HEAD·상태만 보고하며 기존 로컬 Vite 프로세스를 중지하거나 의존성을 설치하지 않는다. 성공 시 `.msa-update/last-success.json`에 `mode: "dev"`, 소스 경로/HEAD/해시, 이미지·컨테이너 ID만 기록한다(비밀값·원본 설정 제외). 실제 업무 E2E 검증은 기동 확인 후 별도로 수행한다.

MSA 공통 코드(`shared-lib`, 공통 Gradle 등)를 수정했다면 `dev all`을 사용해 영향을 받는 모든 서비스를 함께 반영한다. 단일 서비스 선택은 해당 서비스만 수정했을 때 사용한다.

현재 레포의 Dockerfile 구성을 지원하며, MSA의 HTTPS 원격 `ADD`(OTEL agent)는 로컬 파일 복사 없이 유지한다. 전체 컨텍스트 `COPY . .`, COPY 경로 변수/복잡한 escape·문자 클래스, 로컬 `ADD`, RUN mount/heredoc, Dockerfile별 `.dockerignore`, 추가 컨텍스트·build secrets/SSH 등은 안전하게 해석하지 못하면 중단한다. `.dockerignore`의 escape·문자 클래스 패턴도 지원 전까지 거절한다. 새 환경 생성·다른 Compose 프로젝트 자동 선택·파일 감시 기능은 제공하지 않는다. 앱의 기존 Flyway 기동 마이그레이션은 실행될 수 있으며, 기동 실패 시 DB/이미지를 자동 롤백하지 않는다.

## 검증

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p 'test_msa_*.py' -v
# 선택: 실제 AI 이미지 안의 synthetic worker로 정상 종료 검증. 네트워크·DB·실제 큐 사용 없음.
WEAVE_UPDATE_DOCKER_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p 'test_msa_update_docker.py' -v
# 선택: 로컬에 이미 있는 AI 이미지를 바탕으로 임시 스냅샷 빌드 및 일반 사용자 읽기 검증.
# 임시 이미지·컨테이너만 사용하며 네트워크·DB·실제 큐/앱 교체는 사용하지 않음.
WEAVE_DEV_DOCKER_TESTS=1 PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s scripts -p 'test_msa_dev_docker.py' -v
```

실제 provider 호출·메일 발송·문서 재색인은 update의 기동 검사에 포함되지 않는다. 새 버전의 업무 E2E는 별도 신규 가상 데이터로 검증한다.
