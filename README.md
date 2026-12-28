# Proving Ground

모델을 바꾼 뒤에도 내 지침과 스킬이 도움이 되는지 비교하는 개인용 실험 도구입니다. 같은 과제의 두 결과를 선으로 잇고, 정확성·시간·사용량·실청구액을 수치로 함께 표시합니다.

**[기존 구독으로 실제 버그 3개 비교하기](docs/harbor-study.md)** · Terminal-Bench 4.1 문제를 새 Docker 환경에서 풀고 Harbor로 공식 채점기를 실행합니다. 문제마다 두 조건을 각각 두 번 시험합니다. 아래의 기본 API 실행기와는 별도로 동작합니다.

**[예시 보고서 다운로드](https://raw.githubusercontent.com/hwain-ai/PROVING_GROUND/main/docs/preview.html)** · [검증 범위](docs/audit.md) · [실험 설계용 스킬](skills/skill-eval/SKILL.md)

![Proving Ground 모의 데이터 화면](docs/preview.png)

예시의 숫자와 날짜는 사용법을 보여 주기 위해 만든 값입니다. 브라우저에서 docs/preview.html을 열면 모델, 측정일, 지표를 선택하고 표를 CSV 파일로 저장할 수 있습니다. 로컬 HTML만으로 열리며 외부에 측정 기록을 전송하지 않습니다. 화면 구성은 [Meta Astryx](https://github.com/meta/astryx)와 [prompt-kit](https://github.com/ibelick/prompt-kit)을 참고했습니다.

## 먼저 체험하기

Python 3.11 이상과 Linux 컨테이너를 실행할 Docker가 필요합니다. 처음에는 저장소 루트에서 `docker build -t skill-eval:local .`로 이미지를 빌드하세요. 아래 예시는 PowerShell용입니다. 다른 셸에서는 `.\eval.ps1` 대신 `python3 -m skill_eval`로 시작하세요.

```powershell
.\eval.ps1 doctor
.\eval.ps1 demo experiments\my-demo
.\eval.ps1 plan examples\instructions.json
```

세 명령은 유료 모델을 부르지 않는다. demo는 두 작업을 순서대로 또는 동시에 실행하는 모의 프로그램을 사용한다. 스킬의 우열을 나타내는 수치가 아니다. 별도 출력 폴더에 results.json과 report.html, blind.html이 생긴다. 기존 결과를 덮어쓰지 않는다.

이미지를 빌드할 때 공개 배포처에 접속한다. Google 설치기는 빌드 날짜에 따라 다른 버전을 받을 수 있다. 실제 실행은 승인한 이미지의 고정 ID로 진행한다.

```powershell
.\verify.ps1
```

verify는 네트워크를 끄고 단위 검사와 실제 CLI(터미널 명령 프로그램) 검사를 실행한다. 모델 응답은 시험용으로 만든 데이터다.


## 이전 기록을 비교하는 방법

- **모델 비교**에서 회색 점은 기본값, 파란 점은 지침이나 스킬을 적용한 값입니다. 오른쪽의 숫자는 두 조건의 원래 값과 변화량입니다. 두 점이 겹치면 점수가 같습니다.
- **실험 기록**에서 날짜별 기록을 다시 여세요. 같은 과제, 검사, 지침, 스킬, 반복 횟수, 제한 시간인 경우만 한 차트에 모읍니다. 모델·도구 버전을 표시하고 모의 자료는 분리합니다. 오래된 기록에 과제 식별값이 없으면 섞지 않습니다.
- 지표의 소요 시간은 시간 초과를 포함한 실제 대기시간의 평균입니다. 실패가 있으면 양쪽 모두 성공한 쌍의 수치도 따로 표시합니다. 가격을 모르면 미확인으로 남깁니다.
- 새 보고서는 experiments 안의 과거 results.json에서 표시용 지표를 함께 읽습니다. 이전에 만들어 둔 HTML은 생성 당시의 사본입니다. 아래 명령으로 새로 만들 수 있습니다. 실측 HTML에는 과제명과 수치가 포함되므로 공개 전 확인하세요.

```powershell
.\eval.ps1 history experiments experiments\history.html
.\eval.ps1 report experiments\my-demo
```

report.html은 점 그래프, blind.html은 이름을 가린 결과물, evidence.html은 개별 실행과 보조 작업의 상세 기록입니다. 실험마다 새 폴더를 씁니다. 예시 보고서만 다시 생성하려면 저장소 루트에서 `python -m examples.preview`를 실행하세요.

실제 모델을 부르는 기본 실행기는 전용 API 키를 사용합니다. 월 구독 계정을 자동으로 가져오지 않습니다. 구독만 사용할 때는 API 실행을 시작하지 마세요. [예제 과제](examples/benchmark/prompt.txt)와 [추가 지침](examples/benchmark/instruction.txt)을 이용해 직접 받은 답안은 `python examples/benchmark/grade.py A.py B.py`로 격리 채점할 수 있습니다. 20개 검사를 모두 통과해도 다른 종류의 과제까지 잘한다는 뜻은 아닙니다.

## 보고서 첫 화면에 실험 내용을 남기는 법

보고서는 기본 조건과 적용 조건을 나란히 보여 줍니다. 예제를 만들 때는 아래처럼 쉬운 문장으로 설명하세요. 빠른이해 원칙은 보고서를 읽는 사람을 위한 것입니다. 이 설명은 시험을 치르는 모델에게 전달하지 않습니다.

```json
{
  "report_context": {
    "task": "할인액이 주문 금액보다 클 때 결제액이 마이너스가 되는 오류를 고칩니다.",
    "source": "실험을 위해 만든 예시 지침입니다. 개인 지침 파일은 평가하지 않습니다.",
    "meaning": "수정 전과 후에 같은 입력으로 결과를 다시 확인하라는 뜻입니다.",
    "example": "3만 원짜리 주문에 4만 원을 할인하면 결제액은 0원이어야 합니다.",
    "grading": "하나의 주문 계산 함수에 네 가지 입력을 넣어 전부 맞으면 통과합니다.",
    "limit": "이 점수로는 수정 전에 오류를 직접 확인했는지 판단할 수 없습니다."
  },
  "show_instruction": true
}
```

위 항목은 실험안의 최상위에 추가합니다. `show_instruction` 기본값은 `false`입니다. 켜면 원문이 결과 파일과 기록을 합친 HTML에 포함됩니다. 개인 정보가 담긴 지침은 공개 가능한 요약만 사용하세요. [예약 계산 예제](examples/benchmark/description.py)에는 20개 검사의 설명과 입력, 기대 결과를 넣었습니다. 보고서에서 **검사 20개 보기**를 누르면 현재 선택한 모델들의 결과를, 그래프 옆의 점수를 누르면 해당 모델의 결과를 볼 수 있습니다.

## 실험안을 만드는 법

1. 지침이 필요하면 [지침 예시](examples/instructions.json)를 복사한다. A에는 지침이 없고 B에는 instruction 파일만 있다. 특정 문장만 빼려면 base_instruction에 그 문장을 뺀 사본을 넣는다. 스킬을 의무적으로 부르는 문장은 일반 지침에서 분리한다.
2. 사용자가 지침을 유지하기로 했을 때만 다음 스킬 실험의 instruction에 같은 파일을 넣고 approved_instruction에 이전 results.json의 instruction_digest를 복사한다. 이 값은 파일 일치 확인용이며 지침이 효과적임을 자동 판정하지 않는다. 유지할 지침이 없으면 두 항목을 모두 뺀다.
3. [스킬 예시](examples/skill.json)는 동봉한 explain-clearly 스킬을 사용한다. 다른 위치에서는 skill_dir을 SKILL.md 한 개가 있는 폴더로 바꾼다. 자동 선택은 automatic, 직접 불러야 하는 스킬은 explicit을 쓴다. 후자는 사용 증거를 못 찾으면 평가를 중단한다. 다른 스킬을 요구하는 묶음은 독립 실행 가능한 사본이 필요하다.
4. 각 과제에 영어 식별자 name, 사용자 요청 prompt, 시작 폴더 workspace를 넣는다. 경로는 실험안 파일이 있는 폴더 기준이다. 숨은 Python 검사 파일 check는 시작 폴더 밖에 둔다. 종료 코드 0은 통과, 1은 실패, 그 외는 검사 오류다. 검사는 매번 별도의 네트워크 차단 컨테이너에서 실행한다. 의도한 실패와 모범 답안으로 미리 검증한다. 작업에 필요한 추가 프로그램은 Dockerfile에 넣고 다시 빌드한다.
5. artifacts는 제출 파일의 상대 경로 목록이다. 생략하면 마지막 답변 __answer.txt를 쓴다. 시각적 결과는 직접 생성한 PNG·JPG·WebP·MP4·WebM 또는 문서 MD·TXT를 지정한다. HTML은 임의 코드 실행을 막기 위해 텍스트로 보여 준다. 두 조건에서 같은 화면과 조작 순서를 기록한다. 결과 파일 자체에 모델명과 가격을 쓰지 않는다.
6. repeat는 문제당 반복 횟수다. max_runs는 전체 시작 횟수, timeout은 각 AI 작업의 초 단위 상한이다. budget_note는 예상액 메모다. 금액을 자동으로 제한하지 않으므로 실제 상한이 필요하면 공급자가 강제할 수 있는 전용 계정 한도를 준비한다.

## 지원 모델과 승인

평가용 API 키는 셸의 환경 변수로만 제공한다. 문서와 채팅, 실험안에 키를 쓰지 않는다. 구독 로그인과 로컬 개인 설정은 가져오지 않는다.

| 실행기 | provider | 전용 키 | 모델 조회 예시 |
|---|---|---|---|
| Codex | codex | OPENAI_API_KEY | `.\eval.ps1 probe codex gpt-6-astra` |
| Claude Code | claude | ANTHROPIC_API_KEY | `.\eval.ps1 probe claude claude-opus-4-8` |
| Gemini · Antigravity CLI | gemini | GEMINI_API_KEY | `.\eval.ps1 probe gemini gemini-4-neon` |

probe는 모델 목록과 설정만 조회한다. 실행 시 다시 확인하며 model과 effort에 조회한 전체 이름과 최고 단계를 넣는다. 실행기·계정마다 결과가 다를 수 있다. Gemini는 xhigh 등의 접미사가 붙은 전체 ID를 쓴다. 사용자와 과제, 모델, 자료 전송 범위, 비용 상한과 횟수를 검토하고 승인한 경우에만 실행한다.

```powershell
.\eval.ps1 plan examples\skill.json
# 사용자가 위 계획을 승인했을 때만 실행
.\eval.ps1 run examples\skill.json experiments\trial01 --approve <계획식별값>
```

승인값은 변경 탐지용이다. 실험안이나 과제, 이미지, 실행 코드가 바뀌면 다시 승인받는다. A와 B를 동시에 실행하지 않는다. 순서를 회차별로 바꾼다. 모델·최고 단계·보조 작업을 확인하지 못하거나 검사 환경에 문제가 생기면 다음 작업을 중단한다. 이미 실행한 결과와 실패 사유는 남긴다. 조건 간 캐시(서버가 재사용한 이전 계산)는 강제로 제거할 수 없다.

## 실제 비용을 대조하는 법

기본값은 미확인이다. 청구 자료가 없으면 구독료, 토큰 환산 가격, Claude 자체 추정치만으로 청구액을 채우지 않는다.

**권장**　실험에만 쓰는 과금 프로젝트를 A와 B에 하나씩 준비하고 한 계정의 동일한 서비스 등급과 한도를 사용한다. 실험안에 `"cost_scopes":{"base":"projectA","test":"projectB"}`를 추가한다. 이때 키 이름은 위 변수 뒤에 각각 _BASE와 _TEST를 붙인다. 두 키가 실제 해당 프로젝트에 속하는지 사용자가 확인해야 한다. 해당 구간에 다른 요청이 전혀 없을 때만 --exclusive를 지정한다. 실행기 자체가 키의 소속이나 다른 결제를 증명할 수는 없다.

```powershell
.\eval.ps1 bill experiments\trial01 base .\A.json --scope projectA --exclusive
.\eval.ps1 bill experiments\trial01 test .\B.json --scope projectB --exclusive
```

- OpenAI는 [Costs](https://developers.openai.com/api/reference/resources/admin/subresources/organization/subresources/usage/methods/costs)의 project_id로 묶은 전체 단일 페이지를 사용한다. 금액은 amount.value 기준이다.
- Anthropic은 [Analytics Cost](https://platform.claude.com/docs/en/manage-claude/usage-cost-analytics-api)의 workspace_id로 묶은 전체 단일 페이지를 쓴다. cost.amount는 미국 센트 단위이며 갱신이 끝난 구간만 받는다.
- Google은 [Cloud Billing BigQuery](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables/detailed-usage)의 해당 프로젝트 행을 JSON 배열로 내보낸다. project.id, usage_start_time, usage_end_time, currency, cost와 credits 배열을 포함한다. 할인은 부호가 있는 원래 값을 더한다.

한 번의 실행만 포함하는 전용 구간이면 base 또는 test 대신 실행 번호를 넣는다. 여러 실행을 포함한 자료는 조건 전체 금액으로만 표시한다. 통화 혼합, 중복, 빈 자료, 범위 불일치, 공유 구간을 한 실행으로 나누는 요청은 거부한다. 이 금액은 해당 자료가 집계한 사용료다. 구독 정액, 세금, 사후 조정과 카드 결제액까지 확인한 값은 아니다.

## 저장된 기록 재검사

```powershell
.\eval.ps1 audit codex gpt-6-astra catalog.json isolated-home\.codex events.jsonl
.\eval.ps1 report experiments\trial01
```

audit는 실행 당시의 모델 목록과 독립 실행 한 건의 도구 홈, 표준 출력 JSONL(한 줄에 이벤트 하나)을 함께 읽는다. Claude는 해당 모델의 GET /v1/models 응답과 .claude, Gemini는 agy models의 텍스트 출력과 .gemini가 필요하다. audit는 과거 로그 수준의 증거만 확인한다. 여러 세션이 섞인 내 개인 홈을 지정하지 않는다. 실제 실행기는 개인정보 보호를 위해 원본 대화와 키 대신 익명 집계와 지정된 결과물만 남긴다.

실제 유료 실행 중에는 제공자 접속을 위해 컨테이너의 네트워크가 켜진다. 신뢰할 수 있는 작업과 스킬만 사용하고 소스가 외부 모델 서비스로 전달될 수 있음을 검토한다. 과제는 64MiB, 1만 파일 이하로 준비한다. 다른 설정 파일이나 링크가 섞이면 거부한다. 전체 저장소 이력과 node_modules 등은 복사하지 않는다. Linux 환경에서 Windows 전용 도구·GPU 실측은 지원하지 않는다.
