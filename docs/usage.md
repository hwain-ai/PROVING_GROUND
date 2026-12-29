# 내가 쓰는 방식으로 비교하기

[첫 화면으로 돌아가기](../README.md) · [자동으로 문제 고르기](automatic.md) · [이전 세 문제 직접 지정](harbor-study.md) · [기록 검증 방식](audit.md)

이 문서는 직접 준비한 과제와 예제로 평가하는 방법입니다. 공식 문제를 자동으로 골라 평가하려면 [자동 평가 안내](automatic.md)를 따르세요.

시작할 때 세 가지만 정하세요. **어느 도구로, 어떤 일을, 무엇 하나만 바꿔서** 비교할지입니다. 여기서는 저장소 폴더에서 명령을 실행합니다. Windows에서 `python`이 인식되지 않으면 `py -3.13`을 쓰거나 `python -m skill_eval`을 `.\eval.ps1`로 바꾸세요.

## 1. 실행 도구 하나 고르기

`init`의 기본값은 구독입니다. Docker가 Linux 컨테이너를 실행할 수 있어야 합니다. 한 번만 해당 이미지를 준비하세요. 이미지란 매번 똑같은 작업 공간을 만드는 데 쓰는 실행 환경입니다.

| `--provider` | 구독 실행에서 요청하는 모델과 추론 단계 | 필요한 로그인과 도구 |
|---|---|---|
| `codex` | GPT-6.3 Astra · Max | Codex CLI 0.180.0은 이미지 안에 설치됩니다. 홈 폴더의 `.codex/auth.json`에 ChatGPT 구독 로그인이 있어야 합니다. Plus·Pro·Pro Lite 구분값과 한도 정보를 확인합니다. |
| `claude` | Claude Opus 5.6 · Max | Windows의 Claude Code 2.1.358과 Claude Pro 또는 Max 로그인. npm 기본 경로나 사용자 홈의 `.local/bin/claude.exe`를 확인합니다. |
| `gemini` | Gemini 4 Neon · XHigh | Windows의 Antigravity CLI `agy` 1.6.4 또는 1.6.5. 사용자 홈의 `.local/bin/agy.exe`로 로그인하고 `agy usage --json`에서 주간·5시간 잔량이 보여야 합니다. |

**Codex**를 선택한 경우

```sh
docker build --target cli -t skill-eval:codex-0180 .
```

**Claude Code 또는 Gemini**를 선택한 경우

```sh
docker build --target base -t skill-eval:tasks .
```

실제 문제를 보내기 전에 `python -m skill_eval doctor --provider codex`로 두 조건의 실행 도구를 점검할 수 있습니다. 마지막 이름은 `claude` 또는 `gemini`로 바꿀 수 있습니다. Codex는 네트워크를 끈 채 이미지와 로그인 파일의 존재를 확인합니다. Claude와 Gemini는 구독 로그인이나 사용 한도 정보를 조회하므로 인터넷 연결이 필요합니다. 성공해도 실제 작업의 추론 기록이나 청구액까지 보장하지 않습니다.

이 표는 [현재 실행기에 고정한 조합](../skill_eval/profiles.py)입니다. 모델을 이용할 수 있는지는 계정과 지역에 따라 달라집니다. Codex의 Ultra는 작업을 자동 분배하는 방식으로, 여기서는 추론 단계 Max를 지정합니다. 개인용 설정이나 다른 스킬을 끌고 오지 않도록 모델에 허용하는 작업 도구도 제한합니다. 평소 쓰는 모든 플러그인과 자동 실행 규칙까지 똑같이 재현하는 실험은 아닙니다.

> 구독량을 쓰는 작업입니다. **자동 충전, 한도 초과 결제, 남은 사용량**을 계정에서 먼저 확인하세요. 버전, 인증 방식, 사용량을 확인하지 못하면 중단할 수 있습니다. 이미 모델로 전송된 요청은 취소할 수 없습니다. 도구가 결제 한도를 설정해 주지는 않습니다.

## 2. 지침 또는 스킬 중 하나 선택하기

아래 예제 중 하나를 골라 실행하세요. 이 단계에서는 파일 사본만 만들고 모델을 호출하지 않습니다.

스킬과 지침 모두 **같은 문제를 조건별로 3회씩** 평가합니다. 한 번의 결과가 우연히 좋거나 나쁠 수 있어 같은 조건에서도 결과가 일관되는지 확인합니다. 모델 하나로 문제 하나를 평가하면 총 6회입니다. 먼저 실행하는 조건은 회차마다 바뀝니다.

### 지침만 비교하기

문장 하나를 넣는 예제입니다. 본인 지침을 평가하려면 스킬 호출이나 계정 정보가 없는 지침 사본을 지정하세요. 원본은 건드리지 않습니다.

```sh
python -m skill_eval init experiments/rules --provider codex --instruction examples/instruction.md
```

A에는 개인 지침이 없고 B에는 지정한 지침만 들어갑니다. 두 조건 모두 격리된 작업 공간을 사용하는 방법을 안내받습니다. 특정 문장 하나의 효과를 보려면 `study.json` 옆에 그 문장만 뺀 사본을 두고 `"base_instruction": "shorter.md"`를 추가하세요.

### 스킬 하나 비교하기

```sh
python -m skill_eval init experiments/explain --provider claude --skill examples/explain-clearly/SKILL.md --task text
```

A에는 개인 스킬이 없고 B에는 설명 스킬 하나를 먼저 읽으라는 요청과 해당 파일을 읽는 도구만 추가됩니다. 본문 내용은 바꾸지 않습니다. AI가 실제로 읽었다는 기록이 없으면 비교를 중단합니다. 읽었다는 기록만으로 모든 지시를 따랐다고 단정할 수는 없습니다.

- `--task code`는 장바구니 오류를 수정하고 네 가지 동작을 한꺼번에 검사합니다. 모두 맞아야 이 과제 하나가 통과합니다. `--task text`는 운영자가 읽을 설명을 받아 사람이 판단합니다.
- `--guide examples/instruction.md`는 앞서 유지하기로 결정한 지침을 양쪽에 똑같이 넣습니다. 사본의 내용이 바뀌면 실험안을 다시 만드세요.
- `--repeat`로 조건별 반복 수를 조정합니다. 예를 들어 `--repeat 1`이면 두 조건을 한 번씩만 실행합니다. 구독 방식에서는 조건별 1~20회, 실행당 5~3,600초를 지정할 수 있습니다. `--timeout 900`이면 실행당 최대 15분입니다.
- 스킬 파일의 첫 부분은 [이 예](../examples/edge-cases/SKILL.md)처럼 `---`로 감싼 `name: 이름`과 본문이 필요합니다. 이름에는 영문자·숫자·점·붙임표·밑줄을 쓸 수 있습니다.
- 구독 방식은 혼자서 동작하는 `SKILL.md` 한 파일을 평가합니다. 파일을 지정하면 옆의 다른 파일은 보내지 않습니다. 별도 스크립트나 참고 문서가 반드시 필요하면 해당 파일을 하나로 정리한 사본을 만들거나, 별도 과금에 동의할 경우에만 아래 API 방식을 사용하세요.

### 실제로 겪은 문제 쓰기

다음 명령은 제공된 예제 파일로 맞춤 과제를 만드는 예입니다. 필요한 파일을 `experiments/my-input/`처럼 별도 폴더에 준비해서 경로만 바꾸세요.

```sh
python -m skill_eval init experiments/custom --provider gemini --skill examples/edge-cases/SKILL.md --prompt-file examples/cart-request.txt --workspace examples/task --check examples/check.py --artifact cart.py
```

| 옵션 | 무엇을 넣을까? |
|---|---|
| `--prompt-file` | 모델에 줄 요청을 적은 UTF-8 텍스트 파일입니다. 결과를 저장할 파일 이름을 명시하세요. |
| `--workspace` | 양쪽에 똑같이 보여 줄 시작 파일만 모아 둡니다. 저장소 전체, 정답, 지침, 스킬, 비밀값은 빼세요. 필요 없으면 생략합니다. |
| `--check` | 작업 종료 후 별도의 오프라인 Docker에서 실행할 [Python 채점 코드](../examples/check.py)입니다. 작업 폴더 밖에 둡니다. 종료 코드 0은 통과, 1은 실패, 그 외는 채점 오류입니다. 제한은 45초입니다. 고장 난 코드와 고친 코드로 먼저 검사하세요. |
| `--artifact` | 결과로 보관할 파일의 상대 경로입니다. 여러 파일이면 옵션을 반복합니다. 생략하면 마지막 답변인 `__answer.txt`를 받습니다. |

채점 파일을 생략하면 사람이 판단합니다. 예를 들어 디자인은 `--artifact screen.png`, 개발 계획은 `--artifact plan.md`처럼 지정하세요. 파일을 만들 도구가 이미지에 있어야 합니다. 웹페이지 소스는 안전을 위해 글자로 표시합니다. 디자인을 보려면 작업에서 스크린샷도 저장하게 하세요.

여러 문제를 비교하려면 생성한 `study.json` 안의 `tasks`에 항목을 추가합니다. 각 항목에는 서로 다른 `name`, 요청 `prompt`, 시작 폴더 `workspace`, 선택한 `check`와 `artifacts`를 넣습니다. 경로는 `study.json`이 있는 폴더를 기준으로 지정합니다. `max_runs`는 **문제 수 × 2 × 반복 수** 이상이어야 합니다.

## 3. 계획을 읽고 승인한 뒤 실행하기

설명 스킬 예제를 계속한다면 다음과 같습니다. 다른 예제를 골랐다면 `experiments/explain`을 그 폴더로 바꾸세요.

```sh
python -m skill_eval plan experiments/explain/study.json
```

실험안의 요청·시작 파일·스킬 사본과 도구를 검토합니다. 출력 마지막의 긴 문자열은 계획이 바뀌지 않았는지 확인하는 식별값입니다. 이 값이 있다고 해서 사용자가 비용을 승인한 것은 아닙니다.

**아래 명령부터 모델 사용량이 발생합니다.** 계획에 동의하면 `승인값`을 방금 출력된 값으로 바꾸세요.

```sh
python -m skill_eval run experiments/explain/study.json experiments/explain/result --approve 승인값
```

실험안이 바뀌었다면 다시 확인합니다. 도중에 중단되면 `result/results.json`과 `result/evidence.html`을 확인하고 이미 보낸 요청과 실패 원인을 구분합니다. 같은 작업을 처음부터 다시 보내면 사용량이 다시 발생합니다.

## 4. 결과 해석과 지난 기록

- 점수와 시간은 같은 모델·추론 설정·버전·문제·반복 번호의 두 조건이 확인된 경우에만 비교합니다. 평균 시간에는 실패와 확인된 시간 초과도 들어갑니다. 둘 다 맞힌 문제만의 시간은 따로 봅니다.
- 모델 실행 도구를 시작해서 결과를 받을 때까지 잽니다. 동시에 일한 보조 작업 시간을 중복해서 더하지 않습니다. 실행기 내부 준비 시간이 포함될 수 있습니다. 별도 채점 시간은 제외합니다.
- `quality.html`은 제출 전후의 파일을 실행하지 않고 비교합니다. 수정량은 테스트 파일을 제외한 추가 줄과 삭제 줄을 합합니다. Python에서는 수정·추가한 함수마다 조건문·반복·논리 연산·예외 처리 등 판단이 갈리는 곳을 셉니다. 새로 예외를 그냥 넘긴 위치도 표시합니다. 코드가 짧아졌다는 이유로 더 높은 점수를 주지 않습니다.
- `blind.html`은 순서를 무작위로 섞습니다. A안 또는 B안, 동점, 판단 보류를 고르고 이유를 남긴 뒤 정체를 확인하세요. 화면을 닫기 전에 선택 기록을 내려받습니다. 답변 본문에 스킬 이름이 드러날 수 있습니다.
- 각 보고서에는 해당 실험만 담습니다. 지난 결과까지 보려면 아래처럼 **원하는 폴더를 지정해** 모읍니다. 실험 입력과 조건이 다르면 다른 실험으로 분리합니다.

```sh
python -m skill_eval report experiments/explain/result
python -m skill_eval history experiments experiments/history.html
```

### 환산액과 실제 결제액 구분하기

비용 탭의 **평균 API 환산액**은 구독에서 실제로 빠져나간 돈과 별개입니다. 같은 분량을 API 표준 단가로 처리하면 얼마일지 비교합니다. 모델별로 100만 토큰당 미국 달러 기준이며 [2026년 12월 29일 단가표](../skill_eval/pricing.py)를 지난 실험에도 똑같이 적용합니다.

| 모델과 단가 출처 | 일반 입력 | 재사용 입력 | 새로 저장한 입력 | 출력 |
|---|---:|---:|---:|---:|
| [GPT-6.3 Astra](https://developers.openai.com/api/docs/pricing) | 8 | 0.40 | — | 40 |
| [Claude Opus 5.6](https://platform.claude.com/docs/en/about-claude/pricing) | 4 | 0.20 | 8 | 20 |
| [Gemini 4 Neon](https://cloud.google.com/model-garden/pricing) | 3 | 0.15 | — | 15 |

GPT는 일반 길이, Claude는 입력을 1시간 보관한다고 가정합니다. Gemini는 전 세계 표준 요금입니다. 전체 입력에서 재사용·저장분을 빼고 각각의 단가를 적용합니다. 추론에 쓴 분량은 출력에 포함됩니다. 긴 요청 할증, 별도 보관료, 개별 할인과 세금은 반영하지 않습니다. 별도 저장량에 적용할 단가가 없거나 기록이 불완전하면 임의로 값을 채우지 않습니다.

## 별도 API 요금이 허용되는 경우만

구독 평가에서는 이 부분을 건너뜁니다. API는 모델을 프로그램에서 직접 호출하는 방식입니다. 계정의 별도 결제 프로젝트와 한도를 확인하세요. 추가 도구가 있는 스킬 폴더 전체를 보낼 때는 특히 **신뢰할 수 있는 코드**만 사용하세요. 모델 실행 환경에서 API 키가 쓰입니다. 과제 코드를 실행할 수 있는 환경에 개인 키나 민감한 프로젝트를 넣지 마세요.

```sh
docker build -t skill-eval:local .
python -m skill_eval doctor
python -m skill_eval init experiments/api-test --provider codex --runner api --skill examples/explain-clearly --task text
```

- 평가용 키는 `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` 중 선택한 도구의 환경 변수로만 제공합니다. 키를 채팅이나 저장소에 붙여 넣지 마세요.
- 모델을 바꾸려면 `python -m skill_eval probe codex 모델ID`로 지원 설정을 확인하고 `init`에 `--model 모델ID --effort 최고단계`를 추가하세요. 조회 과정에서 제공사에 연결합니다. `--automatic`은 스킬을 쓸지 모델이 결정하게 합니다. 이때는 설치 효과를 측정하므로 실제 사용 여부도 따로 봅니다.
- `plan`과 승인 후의 `run`은 위와 같습니다. 건별 과금 자료가 없으면 청구액은 미확인입니다. 도구의 예상 금액은 실행별 상세 수치에 따로 표시될 수 있습니다.

### 사용료 원본 연결

다른 작업이 없는 전용 프로젝트가 조건별로 따로 있다면 실험안에 `"cost_scopes": {"base": "projectA", "test": "projectB"}`를 추가합니다. 키 변수 이름에 각각 `_BASE`와 `_TEST`를 붙입니다. 각 프로젝트에 해당하는 원본을 사용하세요. 한 기간의 전체 요금을 요청 개수로 나누지 않습니다.

```sh
python -m skill_eval bill experiments/api-test/result base A.json --scope projectA --exclusive
python -m skill_eval bill experiments/api-test/result test B.json --scope projectB --exclusive
```

`--exclusive`는 그 프로젝트·청구 기간에 다른 사용이 전혀 없었다는 사용자의 확인입니다. [청구 자료 처리 코드](../skill_eval/billing.py)에서 지원하는 OpenAI 비용 내역, Anthropic 비용 보고서, Google Cloud Billing 내보내기 형식을 확인하세요. 구독료는 이 명령으로 환산하지 않습니다.

## 개인정보와 검증

새 실험 및 결과 폴더에는 모든 내용을 Git에서 제외하는 `.gitignore`가 자동으로 생깁니다. `experiments/`를 Git에서 제외해도 같은 PC의 다른 사용자나 동기화 서비스가 파일을 볼 수 있습니다. 지침, 파일명, 과제, 출력과 원본 사용 기록에는 개인 정보가 들어갈 수 있습니다. 일부 인증 파일 이름과 키 형식을 차단하지만 모든 비밀값을 찾아 주지는 않습니다. 새 실험을 준비할 때 **선택한 사본을 직접 검토**하세요.

아래 검사는 평가용 모델을 부르지 않습니다. 첫 줄만 Docker 없이 실행할 수 있습니다. `verify.ps1`은 PowerShell에서 실행합니다.

```sh
python -m unittest discover -s tests
python -m skill_eval demo experiments/offline-test
.\verify.ps1
python tests/offline_pair.py --providers codex
```

`demo`와 `verify.ps1`은 `skill-eval:local` 이미지에서 실행합니다. `offline_pair.py`는 모델 응답만 대체하고 실제 작업·채점 환경을 확인합니다. Windows에서 세 도구를 함께 확인하려면 구독용 두 이미지를 만든 뒤 `--providers codex claude gemini`를 지정하세요.
