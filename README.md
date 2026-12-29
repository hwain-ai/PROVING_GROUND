# PROVING_GROUND

**Codex, Claude Code, Gemini에서 스킬과 지침의 효과를 평가하는 도구입니다.**

모델을 업데이트한 뒤에도 기존 스킬이나 지침을 계속 쓸지 판단할 수 있습니다. 모델과 과제는 그대로 두고 스킬이나 지침 하나의 적용 여부만 바꿔 **과제 통과율, 코드 품질, 소요 시간, 비용**을 비교합니다.

예를 들어 코드 설계 스킬을 적용해도 테스트 통과율은 같을 수 있습니다. 이때는 작업 시간이 줄었는지, 수정 범위가 좁아졌는지, 코드가 더 단순해졌는지 살펴보세요. 디자인이나 기획안은 어떤 조건에서 만든 결과물인지 가린 채 비교할 수 있습니다.

[![모의 데이터로 만든 보고서. 같은 모델에서 두 조건의 수치와 점 사이의 간격을 비교합니다.](docs/preview.png)](docs/preview.png)

*화면의 수치는 사용법을 보여 주는 예시입니다. [여러 모델과 날짜를 비교하는 예시 파일](docs/preview.html)은 내려받아 브라우저로 열어 보세요.*

## 먼저 보고서만 열어 보기

[Python 3.11 이상](https://www.python.org/downloads/)이 있으면 됩니다. 저장소를 처음 받는다면 아래 세 줄을 터미널에서 실행하세요. 이미 폴더를 열었다면 마지막 줄만 실행하세요.

```sh
git clone https://github.com/hwain-ai/PROVING_GROUND.git
cd PROVING_GROUND
python -m skill_eval sample
```

터미널에 표시된 `experiments/sample-report/report.html`을 엽니다. 미리 만든 답안을 사용하므로 로그인과 Docker가 필요 없고 모델도 호출하지 않습니다. 다시 만들 때는 `python -m skill_eval sample experiments/sample-2`처럼 새 폴더를 지정하세요.

## 내 스킬 평가하기

### 새 대화에서 AI에 평가 맡기기

이 저장소 폴더에서 **새 대화**를 열고 아래 문장을 붙여 넣으세요. `Codex`와 스킬 경로는 본인 환경에 맞춰 바꾸세요. 별도로 평가용 스킬을 설치할 필요는 없습니다.

> 이 저장소의 skills/skill-eval/SKILL.md를 읽고 Codex에서 내 스킬 하나를 비교해 줘. 스킬 파일은 "내 경로/SKILL.md"야. 자주 하는 일을 먼저 물어보고, 스킬 없이 할 때와 쓸 때 차이가 드러날 문제와 통과 기준을 제안해 줘. 내 기존 구독만 써. 예상 실행 횟수와 시간 제한을 보여 주고 내가 승인할 때까지 모델 평가는 시작하지 마.

### 터미널에서 직접 실행하기

아래 예제는 **Codex 구독**으로 진행합니다. Docker에서 매번 빈 작업 공간을 만들고, 두 조건에 같은 장바구니 코드를 줍니다. [Docker](https://docs.docker.com/get-started/get-docker/)를 Linux 컨테이너 모드로 시작하고 Codex에 구독 계정으로 로그인해 두세요. **다음 세 줄은 평가 모델을 호출하지 않습니다.**

```sh
docker build --target cli -t skill-eval:codex-0180 .
python -m skill_eval init experiments/first --provider codex --skill examples/edge-cases/SKILL.md
python -m skill_eval plan experiments/first/study.json
```

1. 실행 환경을 점검하려면 `python -m skill_eval doctor --provider codex`를 사용하세요. 모델에 문제를 보내지 않습니다.
2. 예제 대신 내 스킬을 쓰려면 두 번째 줄의 `examples/edge-cases/SKILL.md`를 내 파일 경로로 바꿉니다. 공백이 있으면 큰따옴표로 감싸세요.
3. `experiments/first/study.json`에서 요청과 채점 파일을 확인하세요. 기본 설정으로는 한 문제를 스킬 없이 3회, 적용해서 3회 평가합니다(총 6회). 실행당 제한 시간은 600초이며, 실행 중 모델을 여러 번 호출할 수 있습니다.
4. 구독 잔량과 추가 결제 설정을 확인하세요. **다음 줄부터 실제 사용량이 차감됩니다.** 실행하려면 `승인값`을 위에서 출력된 계획 식별값으로 바꾸세요.

```sh
python -m skill_eval run experiments/first/study.json experiments/first/result --approve 승인값
```

결과는 `experiments/first/result/report.html`에서 확인합니다. 실험안이나 입력 파일이 바뀌면 기존 승인값은 사용할 수 없습니다. 기존 결과를 덮어쓰지 않으니 새 실험은 새 폴더에서 시작하세요.

## 보고서에서 확인할 수 있는 것

| 궁금한 점 | 열어 볼 곳 |
|---|---|
| 통과율과 작업 시간, 비용은 어떻게 달라졌나? | `report.html`에서 지표별 그래프와 두 조건의 수치를 비교합니다. |
| 둘 다 통과했다면 어떤 코드가 더 관리하기 쉬울까? | `quality.html`에서 고친 파일, 테스트 변경, 조건이 많은 함수와 예외 처리를 확인합니다. 함수와 예외 분석은 Python만 지원합니다. |
| 어느 답안이나 화면이 더 좋은가? | `blind.html`에서 제공한 코드·글·이미지·영상을 비교하고 선택 이유를 적은 뒤 조건을 공개합니다. |
| 어떤 실행이 빠졌나? | `evidence.html`에서 중단 사유, 실행 시간, 추론 설정, 보조 작업과 사용량 기록을 봅니다. |

장바구니 문제는 사용법을 익히기 위한 예제입니다. 스킬의 효과를 판단할 때는 평소 자주 겪는 문제를 여러 개 골라 비교하세요. 비용 탭의 **API 환산액**은 사용량을 공개 단가로 계산한 추정치입니다. 작업별 결제 자료가 없으면 **실청구액은 미확인**으로 남깁니다.

## 추가 안내

- [Claude Code·Gemini 설정, 지침 단독 비교, 내 문제와 채점 파일 사용](docs/usage.md)
- [어려운 코드 수정 문제에서 비교하기](docs/harbor-study.md) · Terminal-Bench 4.1의 세 과제와 문제별 채점기를 사용합니다.
- [측정 방식과 검증 한계](docs/audit.md) · 시간, 추론 단계, 보조 작업과 비용을 어디까지 확인하는지 설명합니다.
- [새 대화용 평가 절차](skills/skill-eval/SKILL.md) · 평가를 맡은 에이전트가 읽는 짧은 안내입니다.

**자료를 공유하기 전에 확인하세요.** `experiments/`에는 선택한 스킬과 과제 사본, 답안, 코드가 남습니다. Git에서는 기본적으로 제외됩니다. 실제 평가에서는 선택한 내용이 모델 제공사로 전송될 수 있으니 비밀값과 개인정보를 뺀 사본만 사용하세요. 결과 폴더 전체를 공개 저장소에 올리지 마세요.
