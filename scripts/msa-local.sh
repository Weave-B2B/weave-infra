#!/usr/bin/env bash
# 로컬 MSA 실행 도우미 (compose.local-msa.yaml)
#
#   ./scripts/msa-local.sh migrate [--fresh|--from-monolith] [--provider openai|bedrock] [--both]
#                                    최초 설정·선택적 로컬 데이터 이전·임베딩 준비(대화형 확인)
#   ./scripts/msa-local.sh model openai|bedrock  누락 벡터 준비 후 모델 변경·AI 재생성
#   ./scripts/msa-local.sh embed openai|bedrock|both|status  추가 색인 또는 읽기 전용 coverage
#   ./scripts/msa-local.sh backup    서비스 DB·지식베이스 벡터·임베딩 설정을 .msa-backups/<시각>/에 백업
#   ./scripts/msa-local.sh rehearsal [--folder PATH] [--keep]  백업을 임시 DB로 복원해 복구 리허설(검증 후 자동 정리)
#   ./scripts/msa-local.sh backups   백업 목록과 리허설 여부
#   ./scripts/msa-local.sh doctor     비밀값을 출력하지 않는 설정·기동 점검
#   ./scripts/msa-local.sh start      전체 띄우기(서비스 4개·AI·gateway·DB·LocalStack)와 기동 확인, 접속 안내
#   ./scripts/msa-local.sh update [all|ai|identity|project|billing|change|gateway] [--dry-run]  앱 레포 갱신·선택 빌드·정상 종료 후 교체
#   ./scripts/msa-local.sh dev [all|ai|identity|project|billing|change|gateway] [--dry-run] [--root PATH] [--ai-repo PATH] [--msa-repo PATH] [--frontend-repo PATH]
#                                    미커밋 로컬 작업 트리 스냅샷 빌드·안전한 교체(원격 갱신 없음)
#   ./scripts/msa-local.sh frontend   프론트 개발 서버를 gateway에 붙여 실행(../weave-frontend, 이 창에서 계속 실행)
#   ./scripts/msa-local.sh code       회원가입 인증번호·비밀번호 재설정 링크 보기(로컬은 메일 대신 identity 로그에 찍힘)
#   ./scripts/msa-local.sh check      gateway를 통해 서비스 4개에 닿는지 확인
#   ./scripts/msa-local.sh status     컨테이너 상태와 큐에 쌓인 메시지 수
#   ./scripts/msa-local.sh logs [서비스]  로그 보기 (예: logs change-service)
#   ./scripts/msa-local.sh accounts   서비스별 DB 계정·권한을 지금 데이터에 적용(계정 분리 전에 만든 데이터, 데이터 유지)
#   ./scripts/msa-local.sh stop       끄기(데이터 유지)
#   ./scripts/msa-local.sh reset      끄고 서비스·벡터 DB·LocalStack 데이터까지 삭제
#
# 설정은 .env.msa (없으면 .env.msa.example을 복사해 만든다). 모놀리스용 .env는 읽지 않는다.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
env_file=.env.msa
compose_file=compose.local-msa.yaml
services="identity project change billing"
local_keys_dir=.local-keys
local_private_key_file="$local_keys_dir/jwt-private.pem"
local_key_id_file="$local_keys_dir/jwt-key-id"

ensure_env() {
  if [[ ! -f "$env_file" ]]; then
    cp .env.msa.example "$env_file"
    echo "설정 파일이 없어 .env.msa.example을 복사해 .env.msa를 만들었습니다."
  fi
  set -a; . "./$env_file"; set +a
  GATEWAY_PORT="${GATEWAY_PORT:-8080}"
}

dc() { docker compose --env-file "$env_file" -f "$compose_file" "$@"; }

ensure_rsa_keys() {
  local private_key key_id generated_kid
  private_key="${APP_JWT_RSA_PRIVATE_KEY:-}"
  key_id="${APP_JWT_RSA_KEY_ID:-}"

  if [[ -n "$private_key" || -n "$key_id" ]]; then
    if [[ -z "$private_key" || -z "$key_id" ]]; then
      echo "APP_JWT_RSA_PRIVATE_KEY와 APP_JWT_RSA_KEY_ID는 함께 설정해야 합니다." >&2
      exit 1
    fi
    export APP_JWT_RSA_PRIVATE_KEY="$private_key" APP_JWT_RSA_KEY_ID="$key_id"
    echo "RSA 키: .env.msa에서 제공된 값 사용(값은 출력하지 않음)"
    return
  fi

  mkdir -p "$local_keys_dir"
  if [[ ! -s "$local_private_key_file" ]]; then
    echo "로컬 RSA 키를 생성합니다(.local-keys/에 저장, 개인키는 출력하지 않음)..."
    openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 \
      -out "$local_private_key_file" >/dev/null 2>&1
    chmod 600 "$local_private_key_file"
  fi
  if [[ ! -s "$local_key_id_file" ]]; then
    generated_kid="local-$(date +%Y%m%d%H%M%S)"
    printf '%s\n' "$generated_kid" > "$local_key_id_file"
    chmod 600 "$local_key_id_file"
  fi
  private_key="$(awk 'NR > 1 { printf "\\n" } { printf "%s", $0 }' "$local_private_key_file")"
  key_id="$(tr -d '\r\n' < "$local_key_id_file")"
  if [[ -z "$private_key" || -z "$key_id" ]]; then
    echo "로컬 RSA 키 파일이 비어 있습니다." >&2
    exit 1
  fi
  export APP_JWT_RSA_PRIVATE_KEY="$private_key" APP_JWT_RSA_KEY_ID="$key_id"
  echo "RSA 키: .local-keys의 기존/신규 값 사용(값은 출력하지 않음)"
}

need_repo() {
  if [[ ! -d "../$1" ]]; then
    echo "../$1 이 없습니다. weave-infra와 같은 상위 폴더에 clone하세요." >&2
    exit 1
  fi
}

accounts_dir=../weave-msa/docker/postgres

need_accounts_files() {
  local f
  for f in init-accounts.sh 01-create-roles.sql 02-grant-weave.sql; do
    if [[ ! -f "${accounts_dir}/${f}" ]]; then
      echo "${accounts_dir}/${f} 이 없습니다. weave-msa를 서비스별 DB 계정이 들어간 최신 dev로 받으세요(weave-msa #36)." >&2
      exit 1
    fi
  done
}

apply_accounts() {
  # 지금 데이터(볼륨)에 계정·권한을 적용한다. 여러 번 실행해도 안전하고, 기존 테이블 소유자도 서비스 계정으로 옮긴다
  docker exec -i weave-msa-postgres psql -U "${POSTGRES_USER:-weave}" -d "${POSTGRES_DB:-weave}" -v ON_ERROR_STOP=1 -q \
    -v identity_app_password="${IDENTITY_APP_PASSWORD:-identity_app}" \
    -v project_app_password="${PROJECT_APP_PASSWORD:-project_app}" \
    -v change_app_password="${CHANGE_APP_PASSWORD:-change_app}" \
    -v billing_app_password="${BILLING_APP_PASSWORD:-billing_app}" \
    -v weave_cutover_password="${WEAVE_CUTOVER_PASSWORD:-weave_cutover}" < "${accounts_dir}/01-create-roles.sql" >/dev/null
  docker exec -i weave-msa-postgres psql -U "${POSTGRES_USER:-weave}" -d "${POSTGRES_DB:-weave}" -v ON_ERROR_STOP=1 -q \
    < "${accounts_dir}/02-grant-weave.sql" >/dev/null 2>&1
}

wait_postgres() {
  local i
  for i in $(seq 1 60); do
    if docker exec weave-msa-postgres pg_isready -U "${POSTGRES_USER:-weave}" -d "${POSTGRES_DB:-weave}" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  echo "Postgres가 뜨지 않았습니다. ./scripts/msa-local.sh logs postgres 로 확인하세요." >&2
  exit 1
}

wait_vector_db() {
  local i
  for i in $(seq 1 60); do
    if docker exec weave-msa-vector-db pg_isready -U "${VECTOR_USER:-weave}" -d "${VECTOR_DB:-weave_vector}" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  echo "벡터 DB가 뜨지 않았습니다. ./scripts/msa-local.sh logs vector-db 로 확인하세요." >&2
  exit 1
}

check_accounts() {
  # 계정 분리 전에 만든 데이터면 서비스가 접속하지 못하므로, 서비스를 띄우기 전에 알려 주고 멈춘다
  local n
  n="$(docker exec weave-msa-postgres psql -U "${POSTGRES_USER:-weave}" -d "${POSTGRES_DB:-weave}" -tAc \
    "select count(*) from pg_roles where rolname in ('identity_app','project_app','change_app','billing_app','weave_cutover')" 2>/dev/null || true)"
  if [[ "$n" != 5 ]]; then
    echo "지금 DB 데이터는 서비스별 계정이 생기기 전에 만들어졌습니다(계정 ${n:-0}/5개)." >&2
    echo "  데이터를 지워도 되면:   ./scripts/msa-local.sh reset 후 다시 start" >&2
    echo "  데이터를 남기려면:     ./scripts/msa-local.sh accounts 후 다시 start" >&2
    exit 1
  fi
}

check_ports() {
  # 모놀리스 로컬 환경과 같은 포트를 쓰므로, 다른 프로그램이 이미 쓰고 있으면 무엇인지 알려 주고 멈춘다(이 스택 자신은 통과)
  local p name owner busy=0
  for name in GATEWAY_PORT POSTGRES_PORT VECTOR_PORT LOCALSTACK_PORT AI_AGENT_PORT IDENTITY_PORT PROJECT_PORT BILLING_PORT CHANGE_PORT; do
    p="${!name:-}"; [[ -z "$p" ]] && continue
    owner="$(docker ps --filter "publish=${p}" --format '{{.Names}}' 2>/dev/null | head -1 || true)"
    if [[ -n "$owner" ]]; then
      if [[ "$owner" == weave-msa-* ]]; then continue; fi
      echo "  포트 ${p}(${name}): 다른 컨테이너 ${owner}가 쓰는 중"; busy=1; continue
    fi
    owner="$(lsof -nP -iTCP:"${p}" -sTCP:LISTEN 2>/dev/null | awk 'NR>1{print $1}' | sort -u | tr '\n' ' ' || true)"
    if [[ -n "$owner" ]]; then echo "  포트 ${p}(${name}): ${owner}가 쓰는 중"; busy=1; fi
  done
  if [[ "$busy" -eq 1 ]]; then
    echo "위 프로그램을 끄고 다시 실행하세요. 모놀리스 환경이면(AI 프로필까지): docker compose -f compose.local.yaml --profile ai down" >&2
    echo "동시에 띄워야 하면 .env.msa에서 해당 포트를 바꾸세요." >&2
    exit 1
  fi
}

wait_services() {
  local deadline=$((SECONDS + 600)) s ready
  printf '서비스 기동 대기'
  while :; do
    ready=0
    for s in $services; do
      # grep -q는 첫 일치에서 끝나 docker logs가 SIGPIPE로 실패하고 pipefail에서 못 찾은 것으로 판정되므로 끝까지 읽는다
      if docker logs "weave-msa-${s}" 2>&1 | grep "APPLICATION FAILED TO START" >/dev/null; then
        echo; echo "${s}-service 기동 실패. 로그:" >&2
        docker logs "weave-msa-${s}" 2>&1 | tail -30 >&2
        exit 1
      fi
      # grep -q는 첫 일치에서 끝나 docker logs가 SIGPIPE로 실패하고 pipefail에서 못 찾은 것으로 판정되므로 끝까지 읽는다
      if docker logs "weave-msa-${s}" 2>&1 | grep "Started " >/dev/null; then ready=$((ready + 1)); fi
    done
    if [[ "$ready" -eq 4 ]]; then echo " 완료"; break; fi
    if (( SECONDS > deadline )); then echo; echo "10분 안에 서비스 4개가 뜨지 않았습니다. ./scripts/msa-local.sh status 와 logs 로 확인하세요." >&2; exit 1; fi
    printf '.'; sleep 3
  done
}

check_jwks() {
  local body kid_count
  body="$(curl -fsS "http://localhost:${IDENTITY_PORT:-8084}/.well-known/jwks.json")" || {
    echo "JWKS 확인 실패: identity-service의 JWKS에 접근할 수 없습니다." >&2
    return 1
  }
  kid_count="$(printf '%s' "$body" | grep -o '"kid"' | wc -l | tr -d ' ')"
  if [[ "$kid_count" -lt 1 ]]; then
    echo "JWKS 확인 실패: kid가 있는 키가 없습니다." >&2
    return 1
  fi
  echo "JWKS 확인: RSA 공개키 ${kid_count}개(kid 값은 출력하지 않음)"
}

check_routes() {
  # 로그인 없이 부르면 각 서비스가 401을 준다 → gateway가 그 서비스까지 전달했다는 뜻
  local base="http://localhost:${GATEWAY_PORT}" fails=0 line name path got
  for line in "identity:/api/v1/users/me" "project:/api/v1/projects" "change:/api/v1/change-requests" "billing:/api/v1/billing/projects/00000000-0000-0000-0000-000000000000/settlement-plan"; do
    name="${line%%:*}"; path="${line#*:}"
    got="$(curl -s -o /dev/null -w '%{http_code}' "${base}${path}" || true)"
    if [[ "$got" == 401 ]]; then
      echo "  [통과] ${name}: ${path} → 401(로그인 필요, ${name}-service까지 도달)"
    else
      echo "  [실패] ${name}: ${path} → ${got} (기대 401)"; fails=$((fails + 1))
    fi
  done
  got="$(curl -s -o /dev/null -w '%{http_code}' "${base}/api/v1/없는경로" || true)"
  echo "  [참고] 규칙에 없는 경로 → ${got}(gateway가 거부)"
  return "$fails"
}

cmd="${1:-help}"
case "$cmd" in
  update)
    shift
    exec python3 "$root/scripts/msa-update.py" "$@"
    ;;
  dev)
    command -v python3 >/dev/null || { echo 'Python 3.9+ is required for local MSA dev mode.' >&2; exit 1; }
    shift
    exec python3 "$root/scripts/msa-dev.py" "$@"
    ;;
  migrate|model|embed|doctor)
    command -v python3 >/dev/null || { echo 'Python 3.9+ is required for local MSA maintenance.' >&2; exit 1; }
    exec python3 "$root/scripts/msa-maintenance.py" "$@"
    ;;
  backup|rehearsal|backups)
    command -v python3 >/dev/null || { echo 'Python 3.9+ is required for local MSA backup.' >&2; exit 1; }
    shift
    case "$cmd" in
      backup) exec python3 "$root/scripts/msa-backup.py" backup ;;
      rehearsal) exec python3 "$root/scripts/msa-backup.py" rehearsal "$@" ;;
      backups) exec python3 "$root/scripts/msa-backup.py" list ;;
    esac
    ;;
  start|up)
    need_repo weave-msa; need_repo weave-ai-agent; need_accounts_files
    ensure_env
    ensure_rsa_keys
    echo "포트 확인..."
    check_ports
    echo "DB 기동과 계정 확인..."
    dc up -d postgres >/dev/null 2>&1
    wait_postgres
    check_accounts
    echo "분리 벡터 DB 준비..."
    dc up -d vector-db >/dev/null 2>&1
    wait_vector_db
    echo "이미지 빌드와 기동 중입니다(처음에는 몇 분 걸립니다)..."
    dc up -d --build
    wait_services
    check_jwks
    echo "gateway 경로 확인:"
    if ! check_routes; then echo "경로 확인 실패. ./scripts/msa-local.sh logs backend-gateway 로 확인하세요." >&2; exit 1; fi
    cat <<EOF

준비 완료.
  입구(gateway)  : http://localhost:${GATEWAY_PORT}   (프론트·API 호출은 여기로)
  프론트 실행    : ./scripts/msa-local.sh frontend   → 브라우저 http://localhost:5173
  회원가입 인증번호: ./scripts/msa-local.sh code       (로컬은 메일 대신 로그에 찍힘)
  상태·큐        : ./scripts/msa-local.sh status
  끄기           : ./scripts/msa-local.sh stop  (데이터까지 지우려면 reset)
EOF
    ;;
  frontend)
    need_repo weave-frontend
    ensure_env
    cd ../weave-frontend
    if [[ ! -d node_modules ]]; then echo "프론트 의존성 설치(npm install)..."; npm install; fi
    # 구글 로그인: 백엔드(identity)와 프론트가 같은 클라이언트 ID를 써야 한다.
    # .env.msa의 GOOGLE_CLIENT_ID를 프론트에도 넘긴다(프론트 .env.local에 따로 넣지 않아도 됨, 넣었으면 .env.msa 값이 우선)
    google_id="${GOOGLE_CLIENT_ID:-}"
    if [[ -n "$google_id" && "$google_id" != local ]]; then
      export VITE_GOOGLE_CLIENT_ID="$google_id"
      echo "구글 로그인: .env.msa의 GOOGLE_CLIENT_ID를 프론트에 전달합니다."
    else
      echo "구글 로그인: .env.msa에 GOOGLE_CLIENT_ID가 없어 이메일 가입·로그인만 됩니다."
    fi
    echo "프론트 개발 서버를 gateway(http://localhost:${GATEWAY_PORT})에 붙여 실행합니다. 끄려면 Ctrl+C"
    WEAVE_BACKEND_URL="http://localhost:${GATEWAY_PORT}" npm run dev
    ;;
  code)
    ensure_env
    out="$(docker logs weave-msa-identity 2>&1 | grep "메일 미설정" | tail -5 || true)"
    if [[ -z "$out" ]]; then echo "아직 보낸 인증 메일이 없습니다. 화면에서 인증번호 받기를 먼저 누르세요."; exit 0; fi
    echo "최근 인증 메일(최대 5건, 맨 아래가 최신):"
    printf '%s\n' "$out" | sed -E 's/.*\[메일 미설정 - 로컬 로그 출력\] //'
    ;;
  accounts)
    need_accounts_files
    ensure_env
    dc up -d postgres >/dev/null 2>&1
    wait_postgres
    apply_accounts
    check_accounts
    echo "서비스별 DB 계정·권한을 적용했습니다(데이터 유지). 이어서 ./scripts/msa-local.sh start"
    ;;
  check)
    ensure_env
    echo "JWKS 확인:"; check_jwks
    echo "gateway 경로 확인:"; check_routes
    ;;
  status)
    ensure_env
    dc ps
    echo; echo "큐에 쌓인 메시지 수(요청·결과·DLQ):"
    docker exec weave-msa-localstack sh -c 'for q in $(awslocal sqs list-queues --query "QueueUrls[]" --output text); do echo "  ${q##*/}: $(awslocal sqs get-queue-attributes --queue-url $q --attribute-names ApproximateNumberOfMessages --query Attributes.ApproximateNumberOfMessages --output text)"; done' 2>/dev/null \
      || echo "  (LocalStack이 떠 있지 않습니다)"
    ;;
  logs)
    ensure_env
    shift || true
    dc logs -f --tail 200 "$@"
    ;;
  stop|down)
    ensure_env
    dc down
    ;;
  reset)
    ensure_env
    dc down -v
    echo "서비스 DB·분리 벡터 DB·LocalStack 볼륨을 삭제했습니다."
    ;;
  *)
    sed -n '2,21p' "$0" | sed 's/^# \{0,1\}//'
    ;;
esac
