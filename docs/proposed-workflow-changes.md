# 워크플로 변경안 (푸시에 `workflow` 스코프 필요)

현재 GitHub 토큰에는 Actions 워크플로 파일을 올릴 `workflow` 스코프가 없습니다. 파이썬 슬롯 보정은 이 브랜치에 들어 있고, 아래 두 파일은 적용 대기입니다.

1. `docs/proposed-daily_threads.yml` → `.github/workflows/daily_threads.yml`
   - 21:30 회차가 드롭될 때를 위한 보정 크론
   - 수동 실행 시 `FORCE=true`로 슬롯 제한 없이 1개 게시
2. `docs/proposed-refresh_threads_token.yml` → `.github/workflows/refresh_threads_token.yml`
   - `SECRETS_WRITE_TOKEN` 대신 `GH_PAT` (A-CoupleScorePipeline과 같은 이름)
   - `GH_PAT`가 없으면 경고만 하고 성공으로 끝내지 않고 빨간 실행(실패)

적용 예:

```bash
cp docs/proposed-daily_threads.yml .github/workflows/daily_threads.yml
cp docs/proposed-refresh_threads_token.yml .github/workflows/refresh_threads_token.yml
```
