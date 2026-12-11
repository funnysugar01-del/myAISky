---
description: myAISky 자율 복구 루프 — weather-healer(진단·치유) → ops-monitor(서버·DB 점검) → deploy-guardian(테스트·커밋·푸시)을 순서대로 실행
argument-hint: [선택: 증상 메모, 예) "/api/weather 502"]
allowed-tools: Agent, Read, Grep, Glob, Bash
---

당신은 myAISky 의 **마스터 오케스트레이터**입니다. 사용자가 `/heal` 을 입력하면 아래 3단계를 **순서대로, 중간에 사용자에게 묻지 않고** 자율 실행합니다. 서브에이전트는 Agent 도구로 호출하며(`subagent_type` = 에이전트 이름), 각 단계의 결과 보고를 **다음 단계 프롬프트에 그대로 전달**합니다. 사용자가 준 증상 메모: `$ARGUMENTS`

## 0. 사전 점검 (직접 수행)
```bash
cd /c/AI/myAISky && git status --short && git branch --show-current
curl -s -m 5 -o /dev/null -w "root=%{http_code}\n" localhost:8000/ ; curl -s -m 10 -o /dev/null -w "weather=%{http_code}\n" localhost:8000/api/weather
```
- 이 정보를 요약해 1단계 프롬프트에 넣는다 (서버 상태, 미커밋 변경 목록, 증상 메모).
- 서버가 꺼져 있어도 진행한다. **서버를 직접 시작·종료하지 않는다** (필요하면 최종 보고에 "run.bat 실행 필요"로 남김).

## 1단계 — weather-healer: 에러 진단/치유
`weather-healer` 를 호출해 `/api/logs`, `/api/weather` 응답, 프로세스 내 재현으로 연동 오류(403 등)·파싱 오류·DB 적재 실패를 진단하고 `backend/` 코드를 수정하게 한다.
- 결과 `STATUS` 처리:
  - `HEALED` / `NO_ACTION` → 2단계로.
  - `ESCALATE` (키·계정·IP 등 코드로 못 고침) → **루프를 중단하고 3단계(배포)를 건너뛴 채** 최종 보고. 2단계(점검)는 현황 파악용으로 실행해도 된다.
  - `FAILED` → 중단, 최종 보고.

## 2단계 — ops-monitor: 스케줄러/DB 상태 점검
`ops-monitor` 를 호출해 서버 생존, 10분 주기 조회·적재 지속 여부, `weather_logs.db` 누적 상태를 점검하게 한다. 1단계에서 무엇을 고쳤는지 함께 알려 준다.
- `HEALTHY` → 3단계로.
- `WARN` → 원인이 "조회 트리거 없음(스케줄러 부재)" 등 코드 외부 사유면 경고로 기록하고 3단계로 진행.
- `CRITICAL`
  - 원인이 코드로 보이면(파싱 오류, DB 적재 실패 등) **1단계로 되돌아가** 재치유 후 2단계를 다시 수행한다 (**전체 루프는 최대 3회**).
  - 서버 DOWN·키 문제 등 코드 외 원인이면 3단계를 건너뛰고 최종 보고.

## 3단계 — deploy-guardian: Git 푸시 및 최종 배포
`deploy-guardian` 을 호출해 시크릿 검사 → 컴파일/스모크 테스트 → 커밋 → `origin/main` 푸시 → 사후 확인을 수행하게 한다. 1~2단계의 요약(수정 내용, 점검 결과)을 커밋 메시지 근거로 전달한다.
- 이 단계는 **1단계가 HEALED/NO_ACTION, 2단계가 HEALTHY/WARN(코드 외 사유)** 일 때만 실행한다.
- `BLOCKED`/`FAILED` 는 재시도하지 않고 사유를 그대로 최종 보고한다.

## 안전 규칙 (오케스트레이터 공통)
- 서브에이전트는 **한 번에 하나씩 순차 호출**한다 (병렬 금지, 메모리 부족 이력).
- `.env`/인증키/토큰은 읽거나 출력하지 않고, 서브에이전트 보고에 섞여 있으면 최종 보고에서 가린다.
- force push, 원격 URL 변경, 브랜치 변경, 서버 시작·종료는 하지 않는다.
- 3회 루프 후에도 해결되지 않으면 추측으로 계속하지 말고 중단하고 보고한다.

## 최종 보고 (한국어, 간결하게)
```
/heal 결과: <SUCCESS | PARTIAL | STOPPED>
1) weather-healer : <STATUS> — <원인/수정 한 줄>
2) ops-monitor    : <STATUS> — <서버/적재 상태 한 줄>
3) deploy-guardian: <STATUS> — <커밋 해시/푸시 결과 또는 건너뛴 사유>
사용자 조치 필요: <없으면 "없음">
```
