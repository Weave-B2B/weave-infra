# GitHub Actions용 IAM 역할

GitHub Actions가 AWS에 접근할 때 쓰는 IAM 역할입니다. 액세스 키를 저장하지 않고 GitHub OIDC로 임시 권한을 받습니다.
OIDC 공급자(`token.actions.githubusercontent.com`)는 계정에 이미 있습니다.

| 역할 | 쓰는 저장소·브랜치 | 권한 | 정책 파일 |
|---|---|---|---|
| `weave-github-actions-ecr` | weave-msa, weave-ai-agent, weave-backend (dev, main) | ECR 이미지 푸시 (weave-msa는 서비스별 저장소 `weave-<서비스>`) | 콘솔에서 만듦 (이 저장소에 없음) |
| `weave-github-actions-frontend-deploy` | weave-frontend (dev) | 프론트 S3 버킷 쓰기·삭제, CloudFront 캐시 무효화 | `iam/frontend-deploy-*.json` |

## 신뢰 정책의 `sub` 형식

이 조직의 저장소는 OIDC `sub`에 **조직·저장소 ID**가 들어가는 형식(immutable subject)을 씁니다.

```
repo:Weave-B2B@344709034/weave-frontend@1442694307:ref:refs/heads/dev
```

`repo:Weave-B2B/weave-frontend:ref:...`처럼 이름만 쓰면 역할을 받지 못합니다. 저장소별 형식은 다음 명령으로 확인합니다.

```bash
gh api repos/Weave-B2B/<저장소>/actions/oidc/customization/sub   # sub_claim_prefix 값
```

## 프론트 배포 역할 (`weave-github-actions-frontend-deploy`)

`dev` 브랜치에 머지되면 dev 환경(아래 S3·CloudFront)에 배포합니다. 신뢰 정책은 `dev` 브랜치만 이 역할을 쓰도록 제한합니다.
`main`은 아직 운영 환경이 없어서 CI(검사·빌드)만 실행합니다. 운영 환경을 만들면 운영용 역할을 따로 만들고 `main`을 연결합니다.

배포 대상

| 리소스 | 값 |
|---|---|
| S3 버킷 | `weave-dev-frontend-054554729280-ap-northeast-2-an` (퍼블릭 차단, CloudFront OAC로만 읽기) |
| CloudFront 배포 | `E12S57CXOLJEDK` (`https://d1lrs3fw18miu9.cloudfront.net`) |

권한은 배포에 필요한 것만 줍니다.
- `s3:ListBucket`: `aws s3 sync`가 버킷 안의 파일을 비교할 때 필요
- `s3:PutObject`, `s3:DeleteObject`: 새 파일 올리기, 이전 빌드 파일 지우기(`--delete`)
- `cloudfront:CreateInvalidation`, `cloudfront:GetInvalidation`: 배포 후 `index.html` 캐시 무효화

S3 버킷은 SSE-S3(AES256)라 KMS 권한은 필요 없습니다.

### 만드는 방법 (콘솔)

1. IAM → 정책 → 정책 생성 → JSON에 `iam/frontend-deploy-policy.json` 내용을 붙여 넣기 → 이름 `weave-github-actions-frontend-deploy`
2. IAM → 역할 → 역할 생성 → **사용자 지정 신뢰 정책** → `iam/frontend-deploy-trust-policy.json` 내용을 붙여 넣기
3. 1에서 만든 정책 연결 → 역할 이름 `weave-github-actions-frontend-deploy`
4. 태그: `Project=weave`, `Environment=dev`, `Owner=CN`, `ManagedBy=console`
5. weave-frontend 저장소 → Settings → Secrets and variables → Actions → **Variables**에 등록

| 변수 | 값 |
|---|---|
| `AWS_ROLE_ARN` | `arn:aws:iam::054554729280:role/weave-github-actions-frontend-deploy` |
| `FRONTEND_BUCKET` | `weave-dev-frontend-054554729280-ap-northeast-2-an` |
| `CLOUDFRONT_DISTRIBUTION_ID` | `E12S57CXOLJEDK` |

비밀값이 아니므로 Secrets가 아니라 Variables에 넣습니다. 세 변수가 모두 있어야 워크플로가 배포를 실행합니다.
