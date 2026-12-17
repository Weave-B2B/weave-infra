# AI 워커 4/1/3 설정 반영

로컬 MSA와 dev 배포의 프로세스별 전체 상한은 4, 색인 전용 슬롯은 1, 분석 전용 슬롯은 3이다.
큐·워커 Pod·AWS 노드 수는 유지한다. 큐별 슬롯은 메시지 수신 전에 확보하고 서로 공유하지 않는다.

| 경로 | 전체 | 색인 | 분석 |
|---|---|---|---|
| 로컬 `.env.msa` / `.env.msa.example` 호스트 키 | `AI_WORKER_CONCURRENCY=4` | `AI_WORKER_INDEX_CONCURRENCY=1` | `AI_WORKER_ANALYSIS_CONCURRENCY=3` |
| Compose가 API/worker로 전달하는 키 | `WORKER_CONCURRENCY=4` | `WORKER_INDEX_CONCURRENCY=1` | `WORKER_ANALYSIS_CONCURRENCY=3` |
| dev `k8s/overlays/dev/ai-agent/config.env` | `WORKER_CONCURRENCY=4` | `WORKER_INDEX_CONCURRENCY=1` | `WORKER_ANALYSIS_CONCURRENCY=3` |

개인 `.env.msa`는 Git에 올리지 않는다. 예시 변경만으로 기존 개인 파일은 갱신되지 않는다.
로컬 MSA는 `weave-ai-agent/.env`를 읽지 않으므로 Compose 전달과 컨테이너 재생성이 필요하다.
모놀리스 로컬 Compose의 기존 전체 2 설정도 동일한 호스트 키/기본값 4/1/3으로 동기화한다.

## 적용 순서

1. **이 인프라 설정을 먼저 반영한다.** 기존 AI 이미지도 전체 4 설정은 읽고 신규 큐별 키는 무시하므로 먼저 올릴 수 있다.
2. [AI 워커 변경](https://github.com/Weave-B2B/weave-ai-agent/issues/203)을 병합하고 새 이미지가 빌드·기동 확인을 통과하도록 한다.
3. dev AI API와 worker에 동일한 새 이미지 태그가 적용됐는지 확인한다. 기존 전체 2 설정에 새 워커만 올리면 슬롯 합계 4와 충돌해 기동이 거부된다.
4. 로컬은 `bash scripts/msa-local.sh dev ai --dry-run`으로 경로·대상을 확인한 뒤 같은 명령에서 `--dry-run`을 빼고 반영한다. 새 수신 중단 → 진행 중 작업/저장·발행/ACK 완료 → API와 worker 재생성 순서다.

## 클라우드팀 전달사항

- 워커 IAM 역할에 **기존 색인/분석 요청 큐의 `sqs:SendMessage`** 권한이 있는지 확인한다. 신규 워커는 정상 Lease 대기가 수신 한도를 소진하면 동일 큐에 지연 재등록한 뒤 원본을 ACK한다. 기존 Receive/Delete/ChangeVisibility 권한도 유지한다. 암호화 큐는 KMS 전송 권한도 확인한다.
- **`WORKER_MAX_RECEIVE_COUNT`(기존 기본값 3)와 실제 요청 큐의 `RedrivePolicy.maxReceiveCount`를 맞춘다.** 정책은 이 PR에서 자동 변경하지 않는다.
- API/worker의 이미지 태그와 ConfigMap 값 4/1/3을 함께 확인한다. ConfigMap 이름 해시 변경에 따라 Pod 교체가 발생할 수 있다.
- 워커는 기존 `Recreate`, Pod 1개, 종료 유예 300초를 유지한다. 유예가 실제 진행 작업의 저장/발행·ACK까지 충분한지는 배포 전 확인한다. 강제 종료로 교체하지 않는다.
- 정상 대기는 실패 결과를 발행하지 않는다. 일반 작업 실패의 기존 재시도/`give_up`/DLQ 처리는 유지한다. 재등록 전송 실패·DLQ·메모리·CPU·provider 제한을 확인한다.
- 서로 다른 신규 가상 run 3건 동시 시작, 색인 중 분석 전용 슬롯 유지, 동일 run 중복 메시지의 결과 중복 저장 여부를 배포 후 확인한다.

실제 AWS IAM/KMS/Redrive와 배포 E2E는 로컬 설정 렌더링·합성 테스트로 대신할 수 없다.
Lease(기존 기본 600초)를 넘는 모델 실행의 갱신/회수 정책과 실제 운영 부하는 별도 검토 대상이다.
운영 AWS 리소스 변경·노드/Pod 증설·유료 모델 호출은 이 설정 작업에 포함하지 않는다.
