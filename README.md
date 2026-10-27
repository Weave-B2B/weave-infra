# weave-infra

Weave 실행 환경 설정 저장소. 현재는 **로컬 개발용** Docker Compose만 있다.

> 배포용 설정은 아직 없음. `compose.local.yaml`과 `.env.example`의 값(비밀번호 등)을 배포에 그대로 쓰지 말 것.

## 구성

| 서비스 | 컨테이너 | 이미지 | 호스트 포트 | 용도 |
|---|---|---|---|---|
| `backend` | `weave-backend` | `../weave-backend/Dockerfile`로 빌드 | 8080 | Spring Boot API (`local` 프로필) |
| `postgres` | `weave-postgres` | `postgres:18.6` | 5432 | 메인 DB (`weave`) |
| `vector-db` | `weave-vector-db` | `pgvector/pgvector:0.8.7-pg18` | 5433 | 벡터 검색 DB (`weave_vector`) |

- 백엔드는 `postgres`의 healthcheck가 통과한 뒤에 시작한다.
- `vector-db`는 최초 기동 때 `init/vector-db/01-extension.sql`로 `vector` 확장을 만든다.
- 백엔드는 현재 메인 DB에만 연결된다. `vector-db`를 누가 쓸지(백엔드 / AI 서버)는 미정.

## 사전 준비

1. Docker Desktop 실행
2. `weave-backend`와 `weave-infra`를 **같은 상위 폴더**에 clone (백엔드를 `../weave-backend`에서 빌드함)
   ```
   weave/
   ├── weave-backend/
   └── weave-infra/
   ```
3. (선택) 포트나 계정을 바꾸려면 `.env` 작성. 없으면 기본값을 쓴다.
   ```bash
   cp .env.example .env
   ```

JDK는 필요 없다. 백엔드 빌드는 Docker 안에서 한다.

## 사용법

모든 명령은 `weave-infra` 폴더에서 실행한다.

### 전체 실행
```bash
docker compose -f compose.local.yaml up -d --build
```
`--build`는 백엔드 코드가 바뀌었을 때 이미지를 다시 빌드한다. 코드 변경이 없으면 빼도 된다.

확인:
```bash
docker compose -f compose.local.yaml ps
docker compose -f compose.local.yaml logs backend | grep "Started WeaveApplication"

# 백엔드가 DB에 테이블을 만들었는지 (local 프로필은 ddl-auto: update)
docker exec -it weave-postgres psql -U weave -d weave -c '\dt'
```

### DB만 실행 (백엔드는 IDE에서 실행할 때)
```bash
docker compose -f compose.local.yaml up -d postgres vector-db
```
IDE에서 백엔드를 실행하면 `application.yml` 기본값(`localhost:5432/weave`, `weave`/`weave`)으로 그대로 붙는다.

### 로그 보기
```bash
docker compose -f compose.local.yaml logs -f backend
```

### 백엔드만 다시 빌드
```bash
docker compose -f compose.local.yaml up -d --build backend
```

### 중지
```bash
docker compose -f compose.local.yaml down       # 컨테이너만 삭제, DB 데이터 유지
docker compose -f compose.local.yaml down -v    # DB 데이터(볼륨)까지 삭제
```

## DB 접속 정보 (기본값)

| | 메인 DB | 벡터 DB |
|---|---|---|
| 호스트 (내 PC에서) | `localhost:5432` | `localhost:5433` |
| 호스트 (컨테이너끼리) | `postgres:5432` | `vector-db:5432` |
| DB | `weave` | `weave_vector` |
| 계정 / 비밀번호 | `weave` / `weave` | `weave` / `weave` |

DBeaver, DataGrip처럼 내 PC에서 실행하는 프로그램은 `localhost:5432`(벡터 DB는 `localhost:5433`)로 접속한다. `postgres:5432` 같은 서비스 이름은 컨테이너끼리만 쓸 수 있다.

## 자주 겪는 문제

- **`port is already allocated` (5432)**
  `weave-backend/compose.yaml`의 DB나 로컬에 설치된 PostgreSQL이 이미 5432를 쓰고 있다. 그쪽을 끄거나 `.env`에서 `POSTGRES_PORT`를 바꾼다.
- **`init/vector-db`의 SQL이 실행되지 않음**
  초기화 스크립트는 볼륨이 비어 있는 최초 기동 때만 실행된다. 다시 실행하려면 `down -v` 후 재기동.
- **`.env`에서 DB 이름·계정을 바꿨는데 반영되지 않음**
  위와 같은 이유. 기존 볼륨에는 처음 만든 계정이 그대로 남아 있다. `down -v` 후 재기동.
- **백엔드가 `ddl-auto` 관련 오류로 안 뜸**
  컨테이너는 `local` 프로필(`ddl-auto: update`)로 실행된다. `SPRING_PROFILES_ACTIVE`를 바꾸지 않았는지 확인.

## 참고

- PostgreSQL 18 이미지부터 데이터 경로가 `/var/lib/postgresql/18/docker`로 바뀌어, 볼륨을 `/var/lib/postgresql`에 마운트한다. 예전처럼 `/var/lib/postgresql/data`에 마운트하면 기동에 실패한다.
- 파일 이름은 Docker 권장 형식인 `compose.*`를 따른다. ([Docker 문서](https://docs.docker.com/compose/intro/compose-application-model/))
