# Caliper에서 직접 확인한 범위

2026년 12월 27일 오프라인 검증. 이 문서와 offline-check.txt는 초기 구현의 모의 검사 범위를 기록한다. 개인 구독으로 측정한 기록은 공개 저장소에서 제외한다. [Caliper 0faa52a](https://github.com/edonadei/caliper/tree/0faa52af2cc9d2d55f8b1730a9dc693b696de487) 원본은 수정하지 않았다. 작업용 프로그램은 Python으로 따로 구현했고, 공개된 Gemini 시험 기록 한 건과 MIT 사용 허가문은 tests/fixtures/caliper에 포함했다.

## 무엇을 믿을 수 있나?

| 질문 | 원본에서 확인한 동작 | 추가한 검사 |
|---|---|---|
| 사용자가 기다린 시간 | [base.rs 1506행](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/base.rs#L1506-L1518)에서 실행기 호출 직전과 직후의 경과 시간을 잰다. | 같은 방식으로 시스템 시각을 바꿔도 영향을 받지 않는 시계를 쓴다. Docker 준비, 도구 설정과 외부 채점은 제외한다. 실행 중 보조 작업을 기다리고 통합하는 시간은 포함한다. |
| Codex의 추론 | [codex.rs 240행](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/codex.rs#L240-L289)에서 세션들을 순회하며 마지막 모델과 단계만 남긴다. | [스레드별 확인](../skill_eval/codex.py)으로 본체와 보조 작업의 부모 관계, 모델, 추론, 완료를 따로 추적한다. |
| Codex의 사용량 | [가장 최근 turn.completed](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/codex.rs#L323-L349)의 [usage를 정리한다](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/codex.rs#L538-L552). | 요청 번호로 중복을 걷어 내고 누계와 비교한다. 부모로부터 복제된 대화 구간을 빼고 자식 호출을 합산한다. 다른 호출이 섞이면 전체 합계는 보류한다. |
| Claude Code | [첫 결과의 usage](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/claude_code.rs#L306-L363)에 의존한다. [Anthropic의 정의](https://code.claude.com/docs/en/agent-sdk/cost-tracking)상 이 항목은 보조 AI의 사용량을 제외한다. | [응답과 요청 기록](../skill_eval/claude.py)을 합쳐 전체 modelUsage와 대조한다. total_cost_usd는 보조 요청을 포함하는 도구 자체의 추정치라서 별도 표시한다. |
| Gemini | [마지막 모델명](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/antigravity.rs#L95-L118)과 [완료된 단계의 사용량](https://github.com/edonadei/caliper/blob/0faa52af2cc9d2d55f8b1730a9dc693b696de487/crates/caliper-harness/src/backends/antigravity.rs#L387-L410)을 사용한다. Gemini 실행기는 Antigravity CLI다. | [모델 목록, 도구의 설정 조회와 호출별 기록](../skill_eval/gemini.py)을 대조한다. [Google의 이벤트 규격](https://antigravity.google/docs/hooks/?tab=cli)에서 제공하는 호출 번호와 대화 번호로 묶고 백그라운드 작업이 모두 끝났는지 본다. |

모델이 내부에서 실제로 몇 번 생각했는지는 관찰할 수 없다. 측정할 수 있는 것은 사용자가 선택한 단계, 명령 도구에서 모델에 보낸 요청값, 도구가 남긴 기록이다. Codex와 Claude는 컨테이너 내부 전용 HTTP 확인기를 거쳐 API에 보낼 모델과 단계를 매번 대조한다. 다르면 보내기 전에 차단한다. Gemini는 도구의 설정과 호출 이벤트를 이용하며 공급자 서버의 내부 동작까지 확인하지는 않는다.

## 검증된 것과 남은 한계

- Codex CLI 0.157.1, gpt-6-astra에서 Ultra를 고른 초기 검사에서는 세션의 ultra가 요청의 xhigh로 바뀌었다. 같은 도구에 max를 지정하면 요청도 max였다. 해당 설정의 관찰이며 다른 버전으로 일반화하지 않는다. [모델별 지원 범위](https://developers.openai.com/api/docs/guides/reasoning)를 확인하고 별도 작업 방식인 ultra와 persistent를 최고 추론 후보에서 제외한다.
- Codex와 Claude Code는 외부 통신을 끊은 컨테이너에서 각각 실제 프로그램으로 보조 AI를 하나 생성했다. 응답은 시험용 서버가 돌려줬다. 마지막 검사에서 각각 본체 세 번, 보조 한 번의 전송 단계와 기록이 모두 max였다. [실행 로그](offline-check.txt)에 보조 작업까지 합산한 수치가 남아 있다. 시험 토큰과 응답 시간은 실제 모델 성능 자료로 쓸 수 없다.
- Gemini는 agy 1.6.4에서 gemini-4-neon의 최고 단계가 xhigh였고, 외부 연결을 막은 상태의 첫 호출 직전 이벤트에도 같은 값이 남았다. 이전 본체 대화 한 건과 별도 보조 대화 한 건에서 모델과 입력·출력·재사용 토큰을 읽었다. 실제 새 요청의 종료, 보조 작업 연결과 최종 과금은 확인되지 않았다. Google도 [상태 표시 금액을 정가 추정치로 정의한다](https://antigravity.google/docs/cli/statusline/).
- 공급자 과금 자료는 별도 계정에 접속하지 않고 세 공급자의 모의 자료로 계산과 거부 조건을 확인했다. 다른 업무가 섞인 집계를 요청 개수로 나눠 개별 비용을 만들지 않는다. [요금 대조 절차](usage.md#사용료-원본-연결)를 따른다.
- 측정 도구가 통신을 관찰하는 시간과 도구 시작 시간은 두 조건에 공통으로 포함된다. 환경에 따라 요청 형식이 달라지면 성공으로 추정하지 않고 중단한다. 예를 들어 별도 소형 모델의 보조 호출을 반드시 요구하는 기능은 최고 추론 고정 규칙과 충돌할 수 있다.
- 동일한 프롬프트가 아닌 직접 호출 시험에서는 호출 문구가 의도한 유일한 입력 차이다. 설치 여부와 스킬을 실제로 읽은 증거는 구분한다. 터미널에서 간접적으로 자료를 읽는 경우 사용 기록을 놓칠 수 있다.
