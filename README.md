# PROVING_GROUND

**한국어** · [English](README.en.md)

**Codex, Claude Code, Gemini에서 스킬과 지침의 효과를 평가하는 도구입니다.**

모델을 업데이트한 뒤에도 기존 스킬이나 지침을 계속 쓸지 판단할 수 있습니다. 모델과 과제는 그대로 두고 스킬이나 지침 하나의 적용 여부만 바꿔 **과제 통과율, 코드 품질, 소요 시간, 비용**을 비교합니다.

예를 들어 코드 설계 스킬을 적용해도 테스트 통과율은 같을 수 있습니다. 이때는 작업 시간이 줄었는지, 수정 범위가 좁아졌는지, 코드가 더 단순해졌는지 살펴보세요. 디자인이나 기획안은 어떤 조건에서 만든 결과물인지 가린 채 비교할 수 있습니다.

[![모의 데이터로 만든 보고서. 같은 모델에서 두 조건의 수치와 점 사이의 간격을 비교합니다.](docs/preview.png)](docs/preview.png)

*화면의 수치는 사용법을 보여 주는 예시입니다. [여러 모델과 날짜를 비교하는 예시 파일](docs/preview.html)은 내려받아 브라우저로 열어 보세요.*

## 내 스킬이나 지침 평가하기

**실제 평가는 Docker가 필요합니다.** 한 번 풀 때마다 새 작업 공간을 만들고, 답안은 별도 Docker 환경에서 채점합니다.

[Terminal-Bench 4.1의 66개 문제](https://github.com/harbor-framework/terminal-bench/tree/4070d6cef56a7d20cb5dc98d5e10ada88a6b9440/tasks)와 [SWE-bench Pro V2 HARD의 51개 문제](https://github.com/scaleapi/SWE-bench_Pro-os/tree/66f92766bba642462d4bbe5479e83f91f9211862/v2)에서 평가할 파일과 관련 있는 고난도 문제를 찾습니다. 예를 들어 데이터베이스 복구 지침에는 서버가 중간에 멈췄을 때 저장이 끝난 기록만 되살리는 문제를 제안합니다.

### 새 대화에서 맡기기

저장소를 내려받아 폴더를 연 뒤, 새 대화에 다음 문장을 붙여 넣으세요. 도구 이름과 파일 경로를 바꾸면 됩니다. 평가용 스킬은 따로 설치할 필요가 없습니다.

> skills/skill-eval/SKILL.md를 읽고 Codex에서 "내 경로/SKILL.md" 하나를 평가해 줘. 두 벤치마크에서 관련 있는 어려운 문제를 고르고, 선정 이유와 채점 기준, 총 실행 횟수를 먼저 보여 줘. 내가 OK 하면 기존 구독으로만 실행해.

### 직접 실험 설계하기

실험 설계에는 Git과 Python 3.11 이상이 필요합니다. Terminal-Bench 문제가 선정되면 채점기 점검과 실제 평가에 Python 3.13과 Harbor 0.31.0이 필요합니다. 처음에는 인터넷으로 공식 문제 자료를 받습니다. **여기까지 모델 호출은 없습니다.**

```sh
git clone https://github.com/hwain-ai/PROVING_GROUND.git
cd PROVING_GROUND
python -m skill_eval design experiments/first --skill examples/edge-cases/SKILL.md --providers codex
```

1. 마지막 줄의 `examples/edge-cases/SKILL.md`를 본인의 스킬 파일 경로로 바꾸세요. 지침만 비교하려면 `--skill` 대신 `--instruction`을 쓰고, 스킬 호출을 뺀 `AGENTS.md`, `CLAUDE.md`, `GEMINI.md` 중 하나의 사본을 지정하세요. 예시 파일은 [examples/instruction.md](examples/instruction.md)입니다.
2. `experiments/first/design.html`을 여세요. 선정한 문제와 출처, 제외한 이유, 두 조건과 모델 설정이 보입니다. 관련 문제가 부족하면 더 적게 고르거나 멈춥니다. 원하는 작업과 다르면 새 폴더에 `--focus "데이터베이스 장애 복구"`처럼 평가할 동작을 지정해 다시 설계하세요.
3. 기본값은 한 문제에 조건별 3회, 풀이당 최대 1시간입니다. 3문제를 Codex로만 풀면 18회, `--providers codex claude gemini`로 세 도구를 선택하면 54회입니다. 준비와 채점 시간은 별도입니다.

### 승인한 실험 실행하기

[Docker 설치와 구독 설정, 실행 준비](docs/automatic.md#3-승인한-계획-실행하기)를 마친 뒤 설계 하단의 식별값을 아래 `승인값` 자리에 넣습니다. **첫 줄은 채점기 점검만 합니다. 두 번째 줄부터 구독 사용량이 차감됩니다.** 실행 중 한 번의 풀이에 여러 요청이 나갈 수 있습니다.

```sh
python -m skill_eval evaluate experiments/first --approve 승인값 --checks-only
python -m skill_eval evaluate experiments/first --approve 승인값
```

두 조건에 같은 원본과 채점기를 씁니다. Terminal-Bench는 Harbor로 출제자의 채점 프로그램을 실행하고, SWE-bench Pro는 Scale AI의 필수 테스트를 실행합니다. 정해진 시간 안에 만점을 받아야 통과합니다. 특정 도구를 썼거나 지침을 외웠다는 이유로 점수를 더하지 않습니다.

**예시 보고서를 먼저 보려면** 저장소 폴더에서 `python -m skill_eval sample`을 실행하세요. 터미널에 표시된 `experiments/sample-report/report.html`을 엽니다. 다시 만들 때는 `python -m skill_eval sample experiments/sample-2`처럼 새 폴더를 지정하세요.

## 보고서에서 확인할 수 있는 것

| 궁금한 점 | 열어 볼 곳 |
|---|---|
| 통과율과 작업 시간, 비용은 어떻게 달라졌나? | `report.html`에서 지표별 그래프와 두 조건의 수치를 비교합니다. |
| 둘 다 통과했다면 어떤 코드가 더 관리하기 쉬울까? | `quality.html`에서 고친 파일, 테스트 변경, 조건이 많은 함수와 예외 처리를 확인합니다. 함수와 예외 분석은 Python만 지원합니다. |
| 어느 답안이나 화면이 더 좋은가? | `blind.html`에서 제공한 코드·글·이미지·영상을 비교하고 선택 이유를 적은 뒤 조건을 공개합니다. |
| 어떤 실행이 빠졌나? | `evidence.html`에서 중단 사유, 실행 시간, 추론 설정, 보조 작업과 사용량 기록을 봅니다. |

비용 탭의 **API 환산액**은 사용량을 공개 단가로 계산한 추정치입니다. 작업별 결제 자료가 없으면 **실청구액은 미확인**으로 남깁니다.

## 추가 안내

- [Claude Code·Gemini 설정, 지침 단독 비교, 내 문제와 채점 파일 사용](docs/usage.md)
- [자동 선정 기준, 승인, 공식 채점과 재개 방법](docs/automatic.md)
- [기존 실험과 같은 Terminal-Bench 세 문제를 직접 지정하기](docs/harbor-study.md)
- [측정 방식과 검증 한계](docs/audit.md) · 시간, 추론 단계, 보조 작업과 비용을 어디까지 확인하는지 설명합니다.
- [새 대화용 평가 절차](skills/skill-eval/SKILL.md) · 평가를 맡은 에이전트가 읽는 짧은 안내입니다.

**자료를 공유하기 전에 확인하세요.** `experiments/`에는 선택한 스킬과 과제 사본, 답안, 코드가 남습니다. Git에서는 기본적으로 제외됩니다. 실제 평가에서는 선택한 내용이 모델 제공사로 전송될 수 있으니 비밀값과 개인정보를 뺀 사본만 사용하세요. 결과 폴더 전체를 공개 저장소에 올리지 마세요.
