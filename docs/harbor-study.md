# 코드 설계 스킬 한 개를 구독 안에서 비교하기

같은 모델이 같은 버그를 고칠 때 `code-design-principles`를 먼저 읽게 하면 정답이 늘고 기다리는 시간이 줄어드는지 확인합니다. 개인 지침은 모델마다 고정합니다. **세 문제 × 세 모델 × 두 조건 × 두 번 = 36회**입니다. 같은 문제를 두 번째로 풀 때는 순서를 뒤집습니다.

## 무엇을 검사하나요?

| 문제 | 실수 예시 | 공식 통과 조건 |
|---|---|---|
| [데이터베이스 장애 복구](https://github.com/harbor-framework/terminal-bench/tree/v4.1.0/tasks/wal-recovery-ordering) | 2번 저장이 끝나기 전에 3번을 사용자에게 보여 줌 | 구조, 독립 복구, 성능을 확인하고 97개 검사를 10번 모두 통과 |
| [실시간 세션 집계](https://github.com/harbor-framework/terminal-bench/tree/v4.1.0/tasks/session-window-debug) | 늦게 도착한 방문 기록이 사라지거나 두 번 집계됨 | 늦은 기록 처리, 이전 결과 취소, 느린 출처 등 9개 검사 통과 |
| [AI 응답 스트리밍](https://github.com/harbor-framework/terminal-bench/tree/v4.1.0/tasks/vllm-deepseek-streaming) | 응답을 여러 조각으로 받으면 도구 호출 형식이 깨짐 | 추론 종료 표시와 본문 분리, 타 모델의 특수 문자 등 7개 검사 통과 |

세 문제의 출처는 모두 Terminal-Bench 4.1입니다. SWE-Bench Pro V2 HARD에서 참고한 부분은 제출물만 새 환경으로 옮겨 검사하는 방식입니다. SWE 문제나 그 점수는 포함되지 않습니다. 공식 제한 8시간을 사용자 요청에 맞춰 1시간으로 줄이고 개인 지침과 전용 실행 도구를 사용하므로 공식 순위와 직접 비교할 수 없습니다.

## 실험 조건

- **기본**은 개인 지침에서 스킬 호출 문구만 분리한 사본입니다. 쉬운 설명 등 일반 규칙은 유지합니다.
- **적용**은 동일한 지침에 첫 도구로 `read_skill`을 사용하라는 문장과 해당 도구만 추가합니다. 한 가지 스킬의 동일한 원문을 반환합니다. 첫 호출과 파일 지문을 검사합니다. 자동 선택률이나 각 조항의 개별 효과까지 측정할 수는 없습니다.
- **실행 도구**는 Docker의 시험 컨테이너(서로 분리된 작업 공간)에서만 명령을 실행합니다. 모델에는 채점기·정답·이전 시도·호스트 파일을 제공하지 않습니다. 풀이 환경은 외부망을 끄고 CPU 2개와 메모리 4GB를 할당합니다. 구독용 프로그램만 로그인에 필요한 네트워크를 사용합니다.
- **채점**은 [Harbor](https://github.com/harbor-framework/harbor)의 Task와 Verifier를 사용합니다. 별도로 빌드한 공식 tests 이미지에서 원래 test.sh를 실행합니다. 각 문제의 task.toml이 지정한 파일만 전달합니다. 원본이 0점, 공식 수정본이 1점이 되어야 실제 실행이 열립니다. 스트리밍 공식 해답을 적용할 때만 별도 이미지에 GNU patch를 넣습니다.
- **시간**은 컨테이너를 준비한 뒤 실행기를 부르는 시점부터 반환까지 잽니다. 로그인 점검과 내부 테스트는 포함하고 외부 채점은 제외합니다. 모델 작업은 최대 3,600초입니다. 실행기 시작·정리로 총 대기 시간은 이를 넘을 수 있습니다. 보조 작업의 경과 시간을 다시 더하지 않습니다.
- **합산**은 도구에 기록된 모델과 추론을 검사하고 각 작업자의 사용량을 한 번씩 더합니다. 토큰은 글을 세는 단위로 회사마다 기준이 다릅니다. 서로 다른 회사의 토큰 수를 가격으로 해석하면 안 됩니다. 구독의 건별 청구 내역은 미확인으로 둡니다. Claude가 제공하는 추정 가격은 실제 납부액과 따로 표시합니다.

## 설치와 무과금 준비

Windows PowerShell 7, Git, uv, Python 3.13, Linux 컨테이너용 Docker Desktop을 사용합니다. 저장소 최상위에서 실행합니다. 설치에는 인터넷과 이미지 저장 공간이 필요합니다. 기존 지침과 스킬은 로그인한 사용자의 홈 폴더에서 읽습니다. Codex와 Claude의 대상 스킬이 바이트 단위로 같아야 합니다. 개인 정보가 들어 있는 파일을 평가에 사용하기 전에 내용을 확인하세요.

```powershell
uv venv --python 3.13 .venv
uv pip install --python .venv\Scripts\python.exe "harbor==0.31.0"
$py = ".\.venv\Scripts\python.exe"
$env:PYTHONUTF8 = "1"
$env:LITELLM_LOCAL_MODEL_COST_MAP = "True"
docker build --target cli --build-arg CODEX_VERSION=0.180.0 -t skill-eval:codex-0180 .
$env:PG_CODEX_IMAGE = docker image inspect --format "{{.Id}}" skill-eval:codex-0180
$root = "experiments\tb41-new"
& $py -m skill_eval.study_setup $root
& $py -m skill_eval.study $root plan
```

준비 명령은 모델에 질문을 보내지 않습니다. 새 폴더를 선택하세요. 준비 과정에서 Terminal-Bench v4.1.0의 커밋 `4070d6cef56a7d20cb5dc98d5e10ada88a6b9440`을 대조한 후 세 문제만 꺼냅니다. 기존 시험에 사용한 Docker 태그가 다른 이미지를 가리키면 중단합니다. 같은 PowerShell 창을 유지하거나 다음 실행 전에 동일한 환경 변수를 다시 지정하세요.

## 구독과 승인

| 도구 | 고정한 실행 모드 | 확인 범위 |
|---|---|---|
| Codex 0.180.0 | gpt-6.3-astra · ultra | ChatGPT 구독의 prolite 식별값, 잔여 한도, 크레딧 변화, 주·보조 작업별 실행 기록 |
| Claude Code 2.1.358 | claude-opus-5-6 · max | Claude Pro 로그인, 개인 지침 파일 하나, 요청별 Max 기록, 추가 사용 거절 상태 |
| Antigravity CLI 1.6.4 | gemini-4-neon-xhigh | Windows 로그인, 추가 크레딧 사용 끔, 실행 단계의 모델과 지침 읽기 기록 |

이 표는 지정한 실행 모드 기준입니다. 서버 내부에서 실제로 사용한 계산량까지 확인할 수는 없습니다. Codex는 보조 작업을 허용하고 Claude와 Gemini는 주 작업에만 시험 도구를 허용합니다. 절대 순위보다 같은 모델의 두 조건을 비교하세요.

실행기는 API 키를 전달하거나 추가 사용료를 켜지 않습니다. 사용량 이벤트의 관찰 시점에는 지연이 있을 수 있고 Claude의 추가 사용 상태는 최초 전송 후에 확인됩니다. 서버에서 과금 상한을 설정하는 기능은 없습니다. 구독에만 한정할 때는 해당 계정의 자동 충전과 초과 사용이 꺼져 있어야 합니다. 한도나 크레딧 상태가 바뀌면 중단합니다.

`inputs/changes.diff`에서 지침 차이, `inputs/SKILL.md`에서 원문, `plan.json`에서 문제·제한·모델·순서를 확인하세요. 승인이 끝난 계획의 SHA-256(내용이 같아야 일치하는 파일 지문)만 사용합니다. 아래는 한 공급자 예시입니다. 승인한 다른 공급자는 같은 계획으로 `claude`, `gemini`를 각각 지정합니다.

```powershell
$hash = (Get-FileHash -Algorithm SHA256 "$root\plan.json").Hash.ToLowerInvariant()
& $py -m skill_eval.study $root pilot --provider codex --approve $hash
& $py -m skill_eval.study_report $root
# 첫 두 기록에서 지정 모드, 도구 격리와 채점 성공을 확인한 뒤 실행
& $py -m skill_eval.study $root rest --provider codex --approve $hash
& $py -m skill_eval.study_report $root
```

공급자마다 동시에 한 문제만 실행합니다. 서로 다른 공급자는 동시에 실행할 수 있습니다. 동일한 시험 폴더를 덮어쓰거나 모델 오류를 자동 재전송하지 않습니다.

## 중단 후 이어가기

- `trial.json`과 `agent.json`에 모두 제출 전으로 기록된 초기화 실패만 `archive-startup --trial 실행번호`로 보관합니다. Windows 연결 초기화 오류는 입력 전송 전에만 제한적으로 다시 연결합니다.
- 제출 후 환경 오류는 횟수에 포함합니다. 원인을 확인한 회차를 그대로 남기고 넘어가려면 `resume` 또는 `rest`에 `--acknowledge 실행번호`를 붙입니다. 공식 0점은 정상 결과로 기록합니다.
- **추가 전송을 별도로 승인받은 경우에만** 실행 명령이 한 번도 없던 환경 오류를 `replace-blocked --trial 실행번호`로 보관할 수 있습니다. 기존 기록은 `archive/submitted`에 남습니다. 이 명령 자체는 모델을 실행하지 않습니다.
- 채점 중 멈췄으면 기존 프로세스가 끝났는지 확인한 뒤 `finish-grade --trial 실행번호`로 저장된 제출물만 채점합니다. 새 모델 호출은 없습니다. 위 관리 명령에도 같은 루트와 `--approve $hash`를 사용합니다.
- 데이터베이스 문제에서 새 테스트 파일이 허용 모듈 검사에 걸리면 `diagnose-wal --trial 실행번호`로 해당 파일만 제외한 사본을 별도 채점할 수 있습니다. 공식 원본과 점수는 유지합니다.
- Claude에서 추가 사용이 거절된 상태의 구독 잔량 경고는 진행 중인 작업만 마치고 다음 전송을 보류합니다. 이전에 중단된 구독 한도 회차는 갱신 시각이 지난 뒤에만 `--acknowledge`로 건너뛸 수 있습니다.
- `study_report`는 모델이나 Docker 호출 없이 보고서를 다시 만들 수 있습니다. `index.html`이 첫 화면이며 `report.html`은 유효한 쌍이 생기면 점 그래프와 과거 기록을 보여 줍니다. `blind.html`에서는 이름을 가린 코드 변경을 나란히 읽고 취향을 기록합니다. `evidence.html`은 보조 작업과 사용량을 담습니다.

개인 지침, 구독 기록, 결과물과 정답은 `experiments/` 아래에만 보관합니다. 공개 저장소에는 실행기와 검사 코드만 올립니다.
