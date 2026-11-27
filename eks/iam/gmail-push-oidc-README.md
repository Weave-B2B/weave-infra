# Gmail Pub/Sub push 검증 — AWS 쪽에서 필요한 게 있는가
결론: **없다.** 푸시 알림 인증은 GCP 쪽에서 끝나고, AWS IAM 리소스는 필요하지 않다.

## 동작 방식 (코드 확인 기준)
- Pub/Sub 푸시 구독이 GCP 서비스 계정(`gmail-push-invoker@wise-bongo-470112-g6.iam.gserviceaccount.com`)으로 OIDC 토큰을 만들고
  `Authorization: Bearer <토큰>`으로 웹훅 `POST /api/v1/mail/gmail/webhook`을 부른다.
- `PubSubTokenVerifier`는 `GoogleIdTokenVerifier`로 서명을 직접 확인한다.
  JWKS(`https://www.googleapis.com/oauth2/v3/certs`)를 Google에서 가져와 검증하므로
  **AWS IAM OIDC 공급자·역할을 만들 필요가 없다.**
- 이어서 audience(`GMAIL_PUSH_AUDIENCE`)와 토큰의 `email`(`GMAIL_PUSH_SERVICE_ACCOUNT`), `email_verified`를 비교한다.

## 그래서 GCP 쪽에서만 맞춰야 하는 것
| 항목 | 값 |
|---|---|
| 푸시 구독 인증 | OIDC 토큰 사용 (서비스 계정 `gmail-push-invoker`) |
| audience | `https://d1lrs3fw18miu9.cloudfront.net/api/v1/mail/gmail/webhook` |
| 토큰의 email | `gmail-push-invoker@wise-bongo-470112-g6.iam.gserviceaccount.com` |
| 토픽 | `projects/wise-bongo-470112-g6/topics/gmail-push` (`GMAIL_PUBSUB_TOPIC`) |

세 값 중 하나라도 config.env와 다르면 웹훅이 403을 돌려준다(`PubSubTokenVerifier`).

## 확인
```bash
# 토큰 없이 부르면 403 (enabled=true면)
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://d1lrs3fw18miu9.cloudfront.net/api/v1/mail/gmail/webhook
# 푸시 테스트 후 로그에 검증 실패가 없고 204인지 확인
kubectl --context weave-shared-eks -n weave-dev-backend logs deploy/weave-backend --tail=200 | grep -i "push 토큰"
```
