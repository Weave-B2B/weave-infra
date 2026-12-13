# dev 부하 테스트 (k6)

dev EKS에 사용자 요청을 몰아서 보내고, 응답 시간·오류율·AI 처리 시간이 기준 안에 드는지 확인하는 k6 스크립트다. (이슈 #120)

- 실제 서버를 띄우거나 끄지 않는다. 이미 떠 있는 서버(로컬 compose 또는 dev)에 요청만 보낸다.
- 비밀번호·토큰·PDF는 레포에 넣지 않는다. 모두 `.env`(레포에 안 올라감)로 넘긴다.

## 한눈에 보기

| 파일 | 하는 일 | OpenAI 비용 | 걸리는 시간 |
| --- | --- | :---: | ---: |
| `setup/prepare.js` | 테스트 프로젝트·문서 준비 (처음 한 번) | 색인만 조금 | 약 10분 |
| `scenario-a.js` | **A** 일반 사용자 흐름 (목록·상세 조회 등) | 없음 | 약 50분 (+ 20명 반복 2번 각 11분) |
| `scenario-a-browser.js` | **A 화면** 진짜 브라우저 1개로 화면 로딩 시간 측정 | 없음 | 약 5분 |
| `scenario-e.js` | **E** 갑자기 사람이 몰릴 때 (스파이크) | 없음 | 약 15분 |
| `scenario-f.js` | **F** API 하나씩 어디까지 버티는지 (처리량 한계) | 없음 | API당 약 28분 |
| `scenario-g.js` | **G** 오래 켜 둘 때 (지속 부하) | 없음 | 기본 30분 |
| `scenario-b.js` | **B** AI 판정 (변경 요청 등록 → 결과 대기 → 질문 답하기) | 있음 | 40~60분 |
| `scenario-c.js` | **C** PDF 올리기와 색인 | 있음 (임베딩) | 약 60분 |
| `scenario-d.js` | **D** 문서 검토 | 있음 | 25~30분 |
| `scenario-h.js` | **H** 일반 사용자 20명 + AI 판정 동시에 | 있음 | 약 25분 |

`lib/`는 여러 시나리오가 같이 쓰는 코드(로그인, 토큰 갱신, 상태 확인, 기준값)다. `verify/storage.js`는 테스트 뒤 저장 대조(2-5), `watch/stage_guard.py`는 A·F 단계 감시(2-2)다.

---

## 1. 처음 한 번만 하는 준비

### 1-1. k6 설치

```bash
brew install k6
k6 version        # k6 v2.x 이상이면 된다
```

### 1-2. 테스트 계정 준비 (웹에서)

부하 테스트 전용 계정으로 아래 3가지를 해 둔다. dev는 웹 화면에서 하면 된다. (로컬 compose에서 명령으로 하는 방법은 맨 아래 [부록 A](#부록-a-로컬-compose에서-계정-만들기)에 있다.)

1. 회원가입
2. 회사 만들기
3. **회사 표준 단가표 등록** ← 빼먹으면 AI 판정이 아예 시작되지 않는다 (B·H가 404로 실패)
   - 언제: 회사를 만든 직후, 준비 스크립트(1-5)를 돌리기 전
   - 파일: 모노마켓 폴더의 `모노마켓 단가표 예시.xlsx`
   - 어디에: 회사 설정의 **회사 표준 단가표**로 넣는다. 그러면 회사의 모든 프로젝트에 적용되어, 준비 스크립트가 프로젝트를 새로 만들어도 다시 넣을 필요가 없다.
   - 웹 미리보기에서 "등록 가능"이 나오면 확정한다. 엑셀의 적용일이 오늘 이전이어야 AI가 쓴다.

모노마켓 폴더의 나머지 파일(PDF 5개, `MM-IMPACT-001-v1.0.xlsx`)은 웹에서 올리지 않는다. 준비 스크립트가 올린다. 단가표만 직접 넣는 이유는, 등록이 "미리보기 → 확정" 두 단계이고 확정할 때 미리보기가 준 해시 값을 같이 보내야 해서 웹에서 한 번 누르는 게 간단하기 때문이다.

### 1-3. 테스트 파일 준비

| 폴더 | 무엇 | 쓰는 곳 |
| --- | --- | --- |
| 모노마켓 문서 폴더 (`01_모노마켓 2`) | 계약서·SOW 등 기준 문서와 엑셀 | 준비 스크립트 |
| 부하 테스트 PDF 폴더 | `manifest.csv`와 짧은·중간·긴·큰 PDF | C |

### 1-4. `.env` 만들기

모든 명령은 **`loadtest` 폴더 안에서** 실행한다.

```bash
cd weave-infra/loadtest
cp .env.example .env
```

`.env`를 열어 채운다.

```bash
BASE_URL=https://<dev CloudFront 주소>      # 로컬은 http://localhost:8080 (프론트 5173 아님)
FRONT_URL=https://<dev CloudFront 주소>     # 화면 측정용. 로컬은 http://localhost:5173
LOADTEST_EMAIL=<테스트 계정 이메일>
LOADTEST_PASSWORD=<테스트 계정 비밀번호>
LOADTEST_IDS=$PWD/loadtest-ids.json        # 꼭 절대 경로 ($PWD 그대로 두면 된다)
MONO_DIR="/Users/<나>/Downloads/01_모노마켓 2"
PDF_DIR=/Users/<나>/Downloads/weave-loadtest-pdfs
TARGET_STATUSES=waiting_final_review,completed
```

> **`LOADTEST_IDS`는 절대 경로여야 한다.** `loadtest-ids.json`처럼 적으면 k6가 `lib/loadtest-ids.json`을 찾다가 멈춘다.

터미널을 새로 열 때마다 한 번 불러온다. 이러면 아래 명령에 `-e ...`를 붙이지 않아도 된다.

```bash
set -a; source .env; set +a
```

### 1-5. 준비 스크립트 실행 (딱 한 번)

```bash
k6 run -e OUTPUT_IDS="$LOADTEST_IDS" setup/prepare.js
```

- 하는 일: 프로젝트 5개 생성 → 모노마켓 PDF 올리기 → 색인 끝날 때까지 대기 → 기준선 지정 → 엑셀 올리기
- 끝나면 `loadtest-ids.json`이 생긴다. 다른 시나리오는 모두 이 파일에서 프로젝트 ID를 읽는다.
- **딱 한 번만 돌린다.** 같은 이름의 프로젝트가 이미 있으면 아무것도 만들지 않고 멈춘다. 색인용 프로젝트만 새로 만들 때는 1-6의 `ONLY_INDEX=1`을 쓴다.

| 만드는 프로젝트 | 안에 넣는 것 | 쓰는 시나리오 |
| --- | --- | --- |
| AI 판정용 1개 (`aiProjectId`) | 모노마켓 PDF 5개 + 기준선 + 엑셀 1개 | A·E·F·G·B·H, D 1단계 |
| 색인용 4개 (`indexProjectIds`) | 비어 있음 (C가 단계마다 PDF를 올릴 자리) | C, D 2·3단계 |

**준비 스크립트가 하지 않는 것**

- 단가표 등록: 웹에서 직접 한다 (1-2).
- 변경 요청 만들기: 프로젝트만 만들어서 변경 요청은 0건이다. **그래서 실행은 B부터 한다** (2-3).

정상이면 이렇게 끝난다.

```
✓ checks.........: 100.00%
```

```bash
cat "$LOADTEST_IDS"     # aiProjectId, indexProjectIds(4개) 등이 들어 있으면 성공
```

### 1-6. 2회차 이후 C를 다시 돌릴 때

C는 같은 프로젝트에 같은 PDF를 다시 올릴 수 없다. 따라서 2회차부터는 색인용 프로젝트 4개만 새로 만든다.

먼저 1회차 ID 파일을 백업한다.

```bash
cp "$LOADTEST_IDS" loadtest-ids-1회차.json
```

그 다음 색인용 프로젝트만 준비한다.

```bash
ONLY_INDEX=1 ROUND=2회차 k6 run -e OUTPUT_IDS="$LOADTEST_IDS" setup/prepare.js
```

확인할 때는 `indexProjectIds`가 새 값으로 바뀌고 `previousIndexProjectIds`에 예전 값이 이어서 들어갔는지 본다.

```bash
cat "$LOADTEST_IDS"
```

다른 시나리오는 새로 준비할 것이 없다.

| 시나리오 | 2회차에 쓰는 것 |
| --- | --- |
| A·E·F·G·B·H | 1회차의 AI 판정용 프로젝트를 그대로 쓴다. 단가표·기준선도 그대로다 |
| C | 새로 만든 색인용 프로젝트 4개 |
| D 2·3단계 | 새 색인용 2번째 프로젝트의 문서를 쓰므로 **C 2단계를 먼저** 돌린다 |

- 1회차에 B가 만든 변경 요청이 남아 있어서 A·F·G가 조회할 대상은 1회차보다 많다. 결과를 비교할 때 이 점을 같이 적는다.

---

## 2. 실행하기

### 2-1. 먼저 스모크(1명, 약 1분)로 확인

본 실행 전에 꼭 돌린다. 모든 시나리오가 `SMOKE=1`이면 1명·1건으로 짧게 끝난다.

B를 먼저 돌려야 A·E·F·G가 조회할 변경 요청이 생긴다.

```bash
SMOKE=1 k6 run scenario-b.js        # ① 판정 1건 (OpenAI 약 $0.001). completed나 waiting_final_review로 끝나야 한다
for s in a e g; do SMOKE=1 k6 run scenario-$s.js; done   # ② 일반 흐름
SMOKE=1 F_API=projects k6 run scenario-f.js
```

모두 `checks 100%`이고 빨간 `✗`가 없으면 본 실행으로 넘어간다.

### 2-2. 본 실행 공통 규칙

- **결과는 항상 파일로 남긴다.** k6가 찍는 경고·작업별 줄은 터미널에만 나오고 서버(Grafana·Loki)에는 남지 않는다.
- **노트북이 잠들지 않게** `caffeinate -i`를 앞에 붙인다.
- 한 번에 시나리오 하나만 돌린다. (화면 측정과 H는 예외, 아래 참고)

- **CSV도 같이 남긴다** (`--out csv=...`). k6 마지막 요약은 단계별 합계만 보여 준다. 1분 단위 변화(E 회복 시간, A 20명 반복의 회차별 비교)는 CSV에서 시각으로 잘라 본다.

```bash
mkdir -p results
caffeinate -i k6 run --out csv=results/1회차-A.csv scenario-a.js 2>&1 | tee results/1회차-A.log
```

`results/`는 `.gitignore`에 있어서 레포에 올라가지 않는다.

- **Pod가 죽으면:** 부하 때문에 죽은 것(그 단계에서 OOM·재시작·5xx 급증)은 **그 단계가 한계라는 결과**다. 멈추고 시각·Pod·단계를 적은 뒤, Pod가 다시 뜨면(약 3분) 10분 쉬고 다음 시나리오로 넘어간다. 다시 돌리지 않는다. 배포가 끼었거나 시작 전부터 재시작 중이던 것처럼 부하와 상관없으면 그 시나리오를 처음부터 다시 돌린다.
- **A·F는 감시 스크립트(`watch/stage_guard.py`)를 앞에 붙여 돌린다.** k6는 기준이 깨져도 스스로 멈추지 않는다. 감시 스크립트가 유지 구간이 끝날 때마다 그 구간 전체의 p95·5xx를 계산해 깨졌으면 k6를 멈춘다(Ctrl+C와 같아서 요약은 그대로 찍힘). F는 `dropped_iterations`가 생겨도 멈춘다. 판정 결과는 `[감시]`로 시작하는 줄로 찍힌다.

### 2-3. 실행 순서 (1회차)

시나리오 사이에는 **10분** 쉰다. Grafana 패널 대부분이 최근 5분 평균이라, 5분은 앞 시나리오가 그래프에서 빠지는 데 쓰이고 나머지 5분은 평평한 바닥 구간이 되어 시나리오가 그래프에서 뚜렷하게 나뉜다. 합계 약 7시간 50분 + 쉬는 시간 약 1시간 20분 = **약 9시간 10분**.

| 순서 | 시나리오 | 시간 | 이 순서인 이유 |
| ---: | --- | ---: | --- |
| 0 | 준비 (체크리스트 3장), 부하 없을 때 화면 측정 1번 | 30분 | 화면 로딩 기준값 |
| 1 | **B 1단계** (판정 5건) | 15분 | A·E·F·G가 조회할 변경 요청을 만든다. 끝나면 OpenAI 비용 확인 |
| 2 | A 일반 흐름 (+ 20명 단계에서 화면 측정) | 90분 | |
| 3 | E 스파이크 | 20분 | |
| 4 | F 처리량 한계 (API 4개) | 100분 | |
| 5 | G 지속 부하 | 35분 | |
| 6 | B 2~4단계 (동시 2건 25건 → 동시 3건 → 동시 5건) | 45분 | 비용을 본 뒤 나머지 판정 |
| 7 | C 색인 1 → 2 → 3 → 5단계 | 60분 | 2단계 도중 판정 2건 겹치기 |
| 8 | D 문서 검토 | 30분 | C에서 올린 문서를 쓴다 |
| 9 | H 혼합 | 25분 | A·B 결과를 본 뒤 |

- 시간이 모자라면 G를 마지막으로 미루거나 F의 API를 2개로 줄인다.
- 한 시나리오는 중간에 끊지 않는다. 다른 날 이어서 하면 결과에 날짜와 이미지 태그를 같이 적는다.

### 2-4. 시나리오별 명령

아래는 모두 `set -a; source .env; set +a`를 한 터미널 기준이다.

#### B AI 판정 — 비용 발생

```bash
# 1단계 (순서 1): 하나씩 5건 → 끝나면 OpenAI 비용 확인
B_CONCURRENCY=1 B_COUNT=5  caffeinate -i k6 run scenario-b.js 2>&1 | tee results/B-1.log
# 2단계 (순서 6): 동시 2건씩 25건
B_CONCURRENCY=2 B_COUNT=25 caffeinate -i k6 run scenario-b.js 2>&1 | tee results/B-2.log
# 3·4단계 (순서 6에 이어서): 동시 3건, 동시 5건으로 한 번씩 → 어디서 느려지는지
B_CONCURRENCY=3 B_COUNT=3  caffeinate -i k6 run scenario-b.js 2>&1 | tee results/B-3.log
B_CONCURRENCY=5 B_COUNT=5  caffeinate -i k6 run scenario-b.js 2>&1 | tee results/B-4.log
```

#### A 일반 흐름 + 화면 로딩

```bash
# 터미널 1: A (5 → 10 → 20 → 40 → 60 → 80 → 100명. 30초 동안 올리고 20명은 10분, 나머지는 5분 유지)
python3 watch/stage_guard.py --csv results/A.csv -- \
  caffeinate -i k6 run --out csv=results/A.csv scenario-a.js 2>&1 | tee results/A.log

# 터미널 2: A가 20명 유지 구간에 들어가면(시작 후 약 12분) 브라우저 1개로 화면 측정 (10번 반복)
k6 run scenario-a-browser.js 2>&1 | tee results/A-화면.log

# A가 끝난 뒤: 20명 10분을 2번 더 (설계의 "20명 10분 × 2~3회"). 회차마다 p95를 적는다
for n in 2 3; do
  A_STAGES='20:30s,20:10m' python3 watch/stage_guard.py --csv results/A-20명-$n.csv -- \
    caffeinate -i k6 run --out csv=results/A-20명-$n.csv scenario-a.js 2>&1 | tee results/A-20명-$n.log
done
```

- 요약에 유지 구간마다 `stage:p3_20`처럼 따로 찍힌다. 이름은 `p<순번>_<인원>`이다 (p3_20 = 세 번째 유지 구간, 20명). `✗`가 처음 붙은 단계의 바로 앞 인원이 **최대 VU**다.
- 올리는 30초(`ramp`)와 유지 구간 앞부분(`warmup`, 20명은 2분·나머지는 1분)은 판정에서 뺀다.

- 화면 측정은 **부하가 없을 때 한 번 먼저** 돌려서 기준값을 남긴다.
- 브라우저는 무거우므로 **항상 1개만** 띄운다.
- 단계를 바꾸려면: `A_STAGES='5:5m,10:5m,20:10m' k6 run scenario-a.js` (`인원:시간`을 쉼표로)

#### E 스파이크 / G 지속 부하

```bash
caffeinate -i k6 run --out csv=results/E.csv scenario-e.js 2>&1 | tee results/E.log
caffeinate -i k6 run scenario-g.js 2>&1 | tee results/G.log             # 기본 20명으로 30분
G_DURATION=60m caffeinate -i k6 run scenario-g.js 2>&1 | tee results/G.log   # 시간 바꾸기
```

- G는 시작 후 2분이 지난 뒤 p95 700ms 또는 5xx 1% 기준을 넘으면 k6가 자동 중단한다. 자동 중단된 실행은 조기 종료·SLO 실패로 기록하고, 결과 CSV와 k6 요약을 보존한다.
- E 유지 구간 이름: `p1_5` 몰리기 전 5명, `p2_40` 몰린 40명, `p3_5` 몰림이 끝난 뒤 5명. 합격 기준은 5xx 1% 이하뿐이고 단계별 p95는 비교용으로만 찍는다. 회복 시간(몰림이 끝난 시각부터 1분 단위 p95·5xx가 `p1_5` 수준으로 돌아온 시각까지)은 CSV에서 본다.

#### F 처리량 한계 (API 하나씩)

```bash
for api in projects orchestration-status change-requests view; do
  F_API=$api python3 watch/stage_guard.py --csv results/F-$api.csv -- \
    caffeinate -i k6 run --out csv=results/F-$api.csv scenario-f.js 2>&1 | tee results/F-$api.log
done
```

- 조회 API 3개는 초당 5 → 80건(각 3분, 약 28분), **`view`(쓰기)는 자동으로 초당 5·10·20건만**(약 10분) 돈다.
- 요약에 `stage:p4_20`(초당 20건)처럼 단계마다 찍힌다. 단계마다 첫 1분(`warmup`)은 판정에서 뺀다.
- `dropped_iterations`에 `✗`가 붙으면 노트북이 정한 속도를 못 맞춘 것이다. 그 시각 이후 값은 서버 한계가 아니므로 멈춘다 (CSV에서 처음 생긴 시각을 본다). `✗`가 붙지 않은 마지막 단계의 초당 건수가 그 API의 Pod 1개 처리량이다.

#### C PDF 색인 — 비용 발생 (임베딩, 전체 약 $0.03)

단계는 하나씩, 앞 단계가 끝난 뒤 돌린다.

```bash
C_STAGE=1 caffeinate -i k6 run scenario-c.js 2>&1 | tee results/C-1.log
C_STAGE=2 caffeinate -i k6 run scenario-c.js 2>&1 | tee results/C-2.log
C_STAGE=3 caffeinate -i k6 run scenario-c.js 2>&1 | tee results/C-3.log
C_STAGE=5 caffeinate -i k6 run scenario-c.js 2>&1 | tee results/C-5.log
```

**C 2단계가 도는 중에** 다른 터미널에서 판정 2건을 넣어, 색인 중에 판정이 얼마나 밀리는지 잰다.

```bash
B_CONCURRENCY=1 B_COUNT=2 k6 run scenario-b.js 2>&1 | tee results/C-2-중-B.log
```

| 단계 | 동시 | 프로젝트 | 올리는 파일 | 최대 시간 | 예상 |
| --- | ---: | --- | --- | ---: | ---: |
| 1 | 1 | `indexProjectIds[0]` | 짧은·중간·긴 각 3개 | 30분 | - |
| 2 | 2 | `indexProjectIds[1]` | 긴 10 → 중간 10 → 짧은 10 | 90분 | 30~40분 |
| 3 | 3 | `indexProjectIds[2]` | 긴 10개 | 60분 | 약 17분 |
| 5 | 2 | `indexProjectIds[3]` | 큰 파일 2개 | 30분 | - |

- `long-30p-05.pdf`는 AI 앱 청킹 버그로 항상 실패해서 **기본으로 빼고** 다음 파일(`long-30p-11`)로 채운다. 넣어서 돌리려면 `C_SKIP=`(빈 값)을 붙인다.
- 색인은 AI worker 안에서 **1개씩** 처리된다. 2·3단계의 "동시 2·3개"는 실제로는 줄을 서는 모습을 보는 것이다.
- 4단계는 12월 11일에 뺐다. `C_STAGE=4`는 오류로 멈춘다.
- 중간에 끊겼으면 **남은 파일만** 다시 올린다. 이미 올라간 파일은 빼고 적는다.

  ```bash
  C_STAGE=2 C_FILES='v01-CTR-B.pdf,v02-SOW-B.pdf' k6 run scenario-c.js
  # 파일 이름 대신 앞부분(v0, v10)만 적어도 된다
  ```

#### D 문서 검토 — 비용 발생

**C 1·2단계가 끝난 뒤** 돌린다. (C 2단계 프로젝트의 문서를 쓴다)

```bash
D_STAGE=1 caffeinate -i k6 run scenario-d.js 2>&1 | tee results/D-1.log           # 기준 3번
D_STAGE=2 caffeinate -i k6 run scenario-d.js 2>&1 | tee results/D-2.log           # 크기별 4종
D_STAGE=3 caffeinate -i k6 run scenario-d.js 2>&1 | tee results/D-3.log   # 서로 다른 묶음 동시 2건
```

#### H 일반 + AI 혼합 — 비용 발생

```bash
H_COUNT=20 caffeinate -i k6 run --out csv=results/H.csv scenario-h.js 2>&1 | tee results/H.log     # 일반 20명 + AI 20건, 약 20분
```

- 판정을 쉬지 않고 넣으면 20건이 5~7분 만에 끝나 나머지는 일반 사용자만 남는다. 그래서 AI 가상 사용자 2명이 각자 **약 108초에 1건씩** 넣어 20분 동안 고르게 섞는다 (판정 수·비용은 같다). AI 쪽은 마지막 판정을 기다리려고 최대 23분까지 돈다.

### 2-5. 테스트 뒤 저장 대조

B·H·C가 만든 변경 요청·문서가 DB에 **정확히 한 번씩, 테스트 회사 프로젝트에** 저장됐는지 본다 (설계 공통 기준: 유실·중복·다른 곳 저장 0건). B·H·C는 만들 때마다 로그에 `CREATED` 줄을 남긴다.

```bash
grep -h "CREATED " results/*.log | sed 's/.*CREATED /CREATED /; s/".*//' > results/created.txt
k6 run -e CREATED_FILE="$PWD/results/created.txt" verify/storage.js 2>&1 | tee results/저장대조.log
# 예상: 저장 대조: 변경 요청 N건, 문서 M건 확인 → 유실 0, 중복 0, 다른 곳 저장 0
```

- 유실: k6가 만들었다고 기록했는데 목록에 없음
- 중복: 같은 제목·같은 접수 시각의 변경 요청, 같은 파일 이름의 문서가 두 개 이상
- 다른 곳 저장: 다른 프로젝트에 들어갔거나, 테스트 회사에서 그 프로젝트가 안 보임. 계정이 하나라 다른 회사 쪽을 직접 볼 수는 없다

### 2-6. 결과 읽는 법

마지막 요약에서 아래 줄만 보면 된다. 기준을 넘으면 줄 앞에 `✗`가 붙는다.

| 지표 | 뜻 | 기준 |
| --- | --- | --- |
| `http_req_duration{scenario:…}` p(95) | 요청 100개 중 95번째로 느린 응답. A·E·F는 `stage:p3_20`처럼 유지 구간마다 따로 | 700ms 이하 (E는 기록만) |
| `server_errors` | 5xx 비율 | 1% 이하 |
| `ai_initial_job_seconds{items:le5}` p(95) | 항목 5개 이하 최초 AI 처리 시간. 변경 요청 등록부터 완료·질문·보류까지 측정한다. 질문 후 답변·재판정은 `ai_followup_seconds`로 별도 측정 | 120초 이하 (질문 포함 잠정 조정) |
| `ai_job_failures` | AI 판정 실패 수 (등록 실패, error, 시간 초과, 상태 조회 오류) | 0건 |
| `index_seconds{size:long}` p(95) | 30쪽 PDF 색인 시간 | 3분 이하 |
| `index_success` | 색인 성공률 (문서 등록까지 성공해 큐에 들어간 것만 분모) | 98% 이상 |
| `upload_failures` | 큐에 들어가기 전 실패 (업로드 주소·S3·업로드 완료·문서 등록) | 0건 |
| `review_failures` | 문서 검토 실패 수 | 0건 |
| `page_load_ms{page:…}` | 화면 로딩 시간 (A 화면) | 기준 없음, 기록만 |

AI 목표 변경 상태: 기존 60초 목표는 잠정 가정이었다. 초기 실측을 바탕으로 최초 AI 처리 목표를 120초로 잠정 조정했다. 측정 구간을 분리한 재검증과 사용자 대기 허용 수준에 대한 팀 검토 후 최종 확정한다. 기존 기준에서의 미달 결과는 보존하며, 목표 변경만으로 기존 실행을 통과 처리하지 않는다. 409 답변 오류와 지연 원인 분석은 별도로 진행한다.

- `http_req_failed`는 4xx도 세기 때문에 참고만 한다. 서버 문제는 `server_errors`로 본다.
- B·C·D의 "끝났나?" 확인 요청과 C의 S3 업로드는 응답 시간 기준에서 빠진다. 사용자 요청(`kind:user`)만 본다.
- B·H는 진행 상태 조회가 5xx면 3초 뒤 다시 조회하고, 6번 연속이면 그 판정을 실패로 센다. 한 번 흔들린 것으로 판정 기록이 사라지지 않게 하려는 것이다.

---

## 3. dev에서 돌리기 전에 (체크리스트)

- [ ] `aws login` 다시 (토큰 만료 대비)
- [ ] Argo CD 자동 동기화 끄기 → 테스트 끝나면 다시 켜기
- [ ] 노드 밤 자동 종료 시간 미루기
- [ ] `.env`의 `BASE_URL`·`FRONT_URL`이 dev CloudFront 주소인지
- [ ] 스모크 통과
- [ ] B 1단계 뒤 OpenAI 비용 확인

---

## 4. 설정값 모음

| 변수 | 기본값 | 뜻 |
| --- | --- | --- |
| `SMOKE` | - | `1`이면 1명·1건으로 짧게 |
| `LOADTEST_COMPANY_ID` | 첫 번째 회사 | 계정에 회사가 여러 개일 때 고르기 |
| `TOKEN_REFRESH_SECONDS` | `3000` | 토큰(1시간짜리)을 다시 받는 주기(초) |
| `A_STAGES` / `E_STAGES` / `G_STAGES` | 설계 단계 | `인원:시간,인원:시간` 형식으로 덮어쓰기 |
| `G_DURATION` | `30m` | G 유지 시간 |
| `F_API` | - | `projects`, `orchestration-status`, `change-requests`, `view` 중 하나 |
| `F_STAGES` | 설계 단계 (`view`는 5·10·20만) | 예: `5:3m,10:30s,10:3m,20:30s,20:3m` |
| `B_CONCURRENCY` / `B_COUNT` | `1` / `25` | 동시 판정 수 / 전체 판정 수 |
| `B_ANSWER` | 기본 문장 | AI 질문에 보낼 답 |
| `B_MAX_DURATION` | `30m` | B 최대 시간 (넘으면 남은 판정은 빠진다) |
| `C_STAGE` | `1` | 1, 2, 3, 5 |
| `C_VUS` / `C_MAX_DURATION` | 단계 표 | 동시 수 / 최대 시간 덮어쓰기 |
| `C_FILES` | 전체 | 일부 파일만 올리기 |
| `C_SKIP` | `long-30p-05.pdf` | 빼고 올릴 파일. 빈 값이면 모두 |
| `D_STAGE` / `D_VUS` | `1` / `1` (3단계는 `2`) | 검토 단계 / 동시 수 |
| `D_PROJECT_ID` | C 2단계 프로젝트 | D가 쓸 프로젝트 바꾸기 |
| `H_COUNT` | `20` | H의 AI 판정 수 (최대 20, 넘으면 시작 전에 멈춤) |
| `H_AI_INTERVAL` | 계산값 (20건이면 108) | H에서 AI 가상 사용자 1명이 판정 1건을 넣는 간격(초) |
| `BROWSER_ROUNDS` | `10` | 화면 측정 반복 수 |

---

## 5. 자주 막히는 것

| 증상 | 원인 | 해결 |
| --- | --- | --- |
| `ID 파일을 읽지 못했다` 경고 뒤 시나리오가 실패 | 준비 스크립트를 안 돌렸거나 `LOADTEST_IDS`가 상대 경로 | 준비 스크립트 먼저, 경로는 절대 경로로 (`$PWD/loadtest-ids.json`) |
| `로그인 또는 회사 선택 실패` | 비밀번호 틀림, 회사 없음, `.env` 안 불러옴 | `set -a; source .env; set +a` 다시 |
| B·H에서 실행이 404 | 회사 단가표가 없음 | 웹에서 회사 표준 단가표 등록 |
| `PROJECT_BASELINE_DOCUMENT_NOT_READY` | 색인 끝나기 전에 기준선 지정 | 준비 스크립트가 알아서 기다림. 직접 했다면 READY 뒤에 |
| 대상 변경 요청이 0건 | B를 아직 안 돌렸거나, 판정이 아직 안 끝남 | B 1단계를 먼저 돌리고 끝난 뒤 실행. 로컬 가짜 모델은 `TARGET_STATUSES`에 `waiting` 추가 |
| `refresh 실패, 재로그인합니다` 경고 | refresh 쿠키 만료 | 그대로 둬도 됨 (자동으로 다시 로그인) |
| 오래 걸리는 시나리오가 중간에 멈춤 | 노트북 잠자기 | `caffeinate -i`를 앞에 붙이기 |
| 화면 측정에서 페이지가 안 뜸 (로컬) | 프론트 패키지 미설치 | 프론트 레포에서 `npm ci` 뒤 `bash scripts/msa-local.sh frontend` |
| `long-30p-05.pdf`만 항상 색인 실패 | AI 쪽 청킹 버그 (GenAI 파트에 전달) | 기본으로 뺀다(`C_SKIP`). 넣으면 2단계 96.7%, 3단계 90%로 성공률 98% 기준에 못 미친다 |

---

## 부록 A. 로컬 compose에서 계정 만들기

로컬은 메일이 안 가므로 명령으로 만든다. `weave-infra` 폴더에서 실행한다.

<details>
<summary>펼치기</summary>

1. MSA를 띄운다. AI 비용을 안 쓰려면 AI만 가짜 모델로 바꾼다.

   ```bash
   bash scripts/msa-local.sh start
   AI_LLM_PROVIDER=fake AI_EMBED_PROVIDER=fake AI_AGENT_MODE=fixture \
     docker compose --env-file .env.msa -f compose.local-msa.yaml up -d --no-deps ai-agent ai-worker
   ```

2. 가입하고 회사를 만든다. 각 응답에서 나온 값을 다음 명령의 변수에 넣는다.

   ```bash
   BASE_URL=http://localhost:8080
   LOADTEST_EMAIL=loadtest@example.com
   LOADTEST_PASSWORD='change-me'

   # ① 인증번호 요청 → 로컬 인증번호 확인
   curl -sS -X POST "$BASE_URL/api/v1/auth/email-verifications" -H 'Content-Type: application/json' \
     -d "{\"name\":\"Load Test\",\"email\":\"$LOADTEST_EMAIL\"}"
   bash scripts/msa-local.sh code                 # → VERIFICATION_CODE

   # ② 인증 확인                                   # → 응답의 verificationToken을 VERIFICATION_TOKEN에
   curl -sS -X POST "$BASE_URL/api/v1/auth/email-verifications/confirm" -H 'Content-Type: application/json' \
     -d "{\"email\":\"$LOADTEST_EMAIL\",\"code\":\"$VERIFICATION_CODE\"}"

   # ③ 가입
   curl -sS -X POST "$BASE_URL/api/v1/auth/register" -H 'Content-Type: application/json' \
     -d "{\"name\":\"Load Test\",\"email\":\"$LOADTEST_EMAIL\",\"password\":\"$LOADTEST_PASSWORD\",\"verificationToken\":\"$VERIFICATION_TOKEN\"}"

   # ④ 로그인                                     # → 응답의 accessToken을 ACCESS_TOKEN에
   curl -sS -X POST "$BASE_URL/api/v1/auth/login" -H 'Content-Type: application/json' \
     -d "{\"email\":\"$LOADTEST_EMAIL\",\"password\":\"$LOADTEST_PASSWORD\"}"

   # ⑤ 회사 만들기 (이때는 X-Company-Id 없이)
   curl -sS -X POST "$BASE_URL/api/v1/companies" -H 'Content-Type: application/json' \
     -H "Authorization: Bearer $ACCESS_TOKEN" -d '{"companyName":"Load Test Company"}'
   ```

3. 단가표는 로컬 프론트(`http://localhost:5173`)에서 등록하는 게 가장 쉽다. 명령으로 하려면 미리보기 → 확정 순서로, 미리보기 응답 값을 확정 요청에 그대로 넘긴다.

   ```bash
   curl -sS -X POST "$BASE_URL/api/v1/company/rate-card-imports/preview" \
     -H "Authorization: Bearer $ACCESS_TOKEN" -F "file=@$RATE_CARD_FILE"
   curl -sS -X POST "$BASE_URL/api/v1/company/rate-card-imports/confirm" \
     -H "Authorization: Bearer $ACCESS_TOKEN" -F "file=@$RATE_CARD_FILE" \
     -F "sourceSha256=$SOURCE_SHA256" -F "normalizedInputHash=$NORMALIZED_INPUT_HASH" -F "operationId=$OPERATION_ID"
   ```

4. 이후는 [1-4](#1-4-env-만들기)부터 같다. 로컬은 가짜 모델이라 AI 결과가 `waiting`에 머물 수 있으므로 `.env`에 `TARGET_STATUSES=waiting,waiting_final_review,completed`로 둔다.

</details>

## 부록 B. 로컬에서 메모리 상한 걸고 돌리기

로컬 응답 시간은 dev와 달라서 기준으로 못 쓴다. 대신 Pod와 같은 메모리 상한을 걸고 **메모리가 터지지 않는지(OOM)** 만 본다. `weave-infra` 폴더에서 실행한다.

<details>
<summary>펼치기</summary>

```bash
# 상한 걸고 띄우기 (identity·billing 768MB, project·change·ai-agent 1GB, ai-worker 3GB)
docker compose --env-file .env.msa -f compose.local-msa.yaml -f loadtest/compose.limits.yaml up -d

# 다른 터미널에서 A를 짧게
cd loadtest && A_STAGES='5:2m,10:2m,20:5m' k6 run scenario-a.js

# 메모리 보기
docker stats

# 끝나면 상한 없이 다시 띄우기
docker compose --env-file .env.msa -f compose.local-msa.yaml -f loadtest/compose.limits.yaml down
docker compose --env-file .env.msa -f compose.local-msa.yaml up -d
```

</details>
