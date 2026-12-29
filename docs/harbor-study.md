# 이전 실험과 같은 Terminal-Bench 세 문제 직접 지정하기

두 문제집 전체에서 평가할 문제를 자동으로 고르려면 [자동 평가 안내](automatic.md)를 사용하세요. 아래 방법은 과거의 세 과제를 재현할 때만 필요합니다.

[일반 사용법](usage.md) · [첫 화면](../README.md)

코딩 스킬을 적용했을 때 어려운 버그를 더 잘 고치는지 비교합니다. [Terminal-Bench 4.1](https://github.com/harbor-framework/terminal-bench/tree/4070d6cef56a7d20cb5dc98d5e10ada88a6b9440/tasks)이 제공하는 문제별 채점기를 [Harbor](https://github.com/harbor-framework/harbor)로 실행합니다. 보고서에서는 같은 모델·문제·회차의 두 결과를 나란히 볼 수 있습니다.

## 어떤 문제를 풀까?

| 선택값 | 맡길 일 | 통과하려면 |
|---|---|---|
| `session` | 실시간 세션 집계 | 한 사용자의 늦은 접속 기록이 두 방문을 연결해도 합계가 맞고, 필요한 기록이 일찍 삭제되지 않아야 합니다. |
| `wal` | 데이터베이스 장애 복구 | 서버가 중간에 멈춰도 저장이 확정된 기록만 순서대로 복구해야 합니다. 코드 구조와 성능 검사도 있습니다. |
| `stream` | AI 응답 스트리밍 | 답변이 여러 조각으로 와도 본문과 제어 표시를 분리하고, 도구에 보낼 데이터를 손상하지 않아야 합니다. |

문제가 요구하는 모든 검사를 통과하면 1점입니다. 수정 범위와 예외 처리 등 코드 품질의 근거는 별도 화면에서 봅니다. 일부 문제만 선택하고 시간과 사용 가능한 도구를 바꾸므로 공식 순위표와 비교하지 마세요.

## 1. 처음 한 번 준비하기

Git, Python **3.13**, Linux 컨테이너용 Docker, [선택한 도구의 구독 로그인](usage.md)이 필요합니다. 여기서는 Windows PowerShell과 Codex를 사용합니다. 긴 경로 오류를 피하려면 경로가 짧은 폴더에 저장소를 두세요.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install "harbor==0.31.0"
docker build --target cli -t skill-eval:codex-0180 .
```

아래부터 `python`은 방금 만든 가상 환경의 Python입니다. PowerShell에서 `.\.venv\Scripts\Activate.ps1`을 실행하거나 명령마다 `python`을 `.\.venv\Scripts\python.exe`로 바꿔 쓰세요. Linux에서는 `python3.13 -m venv .venv`와 `.venv/bin/python`을 씁니다. Claude와 Gemini의 구독 실행은 Windows에서 지원합니다.

## 2. 문제 하나로 준비와 채점 확인하기

```sh
python -m skill_eval.study_setup experiments/hard --skill examples/edge-cases/SKILL.md --providers codex --tasks session --timeout 3600
python -m skill_eval.study experiments/hard plan
```

**여기까지 평가 모델에 보내는 문제는 0개입니다.** 공개 문제와 Docker 이미지를 인터넷에서 받습니다. 특히 `stream` 이미지는 크므로 디스크 여유와 다운로드 시간을 확인하세요. 준비 과정에서 수정 전 코드는 0점, 출제 측 수정본은 1점인지 확인합니다. 이 검사는 채점기가 두 기준을 구분한다는 뜻입니다. 모든 오류를 잡는다는 보장은 없습니다.

- `--skill` 뒤에 **직접 선택한 독립형 SKILL.md**를 넣습니다. 설치된 개인 스킬이나 지침을 자동으로 가져오지 않습니다.
- 별도로 검토한 지침을 두 조건에 같이 넣을 때만 `--guide 경로`를 추가합니다. 지침에 평가할 스킬 호출이 남아 있지 않아야 합니다.
- 이미지가 이미 있고 출처를 확인했다면 새 계획을 준비할 때 `--reuse-images`를 붙일 수 있습니다. 이 경우에도 원본과 수정본 채점을 다시 합니다. 이전 실험이 쓰는 이미지를 바꾸지 않습니다.
- 기본값은 문제마다 스킬 없이 3회, 스킬을 적용해 3회입니다. 위 예제는 총 6회입니다. 횟수를 바꿀 때는 `--repeat`에 조건별 반복 수를 지정합니다.
- `--tasks session wal stream --providers codex claude gemini`를 선택하면 **3문제 × 3도구 × 2조건 × 3회 = 54회**입니다. 실행당 3,600초 제한으로 모두 순차 진행하면 모델 작업에만 최대 54시간이 걸립니다. 준비와 채점 시간은 별도입니다.

## 3. 승인 후 첫 회차를 확인하고 나머지 실행하기

`inputs/`의 사본과 `plan.json`을 확인하세요. 아래의 `승인값`을 계획에 표시된 값으로 바꿉니다. **이 단계부터 구독 사용량이 차감됩니다.**

```sh
python -m skill_eval.study experiments/hard pilot --provider codex --approve 승인값
```

`pilot`은 첫 문제를 두 조건에서 한 번씩 실행합니다. 이 결과는 전체 평가에 포함됩니다. `experiments/hard/index.html`을 열어 두 조건의 파일, 추론 설정과 처음 사용한 도구가 맞는지 확인하세요. 한쪽의 기록만 남았다면 통과율을 비교할 수 없습니다.

첫 회차에 문제가 없고 전체 계획을 승인했다면 `rest`로 남은 회차를 진행하세요. 위 예제에서는 첫 회차를 제외한 4회를 실행합니다. 여러 도구를 선택했다면 각각 `--provider`를 바꿔 첫 회차부터 확인합니다.

```sh
python -m skill_eval.study experiments/hard rest --provider codex --approve 승인값
```

## 4. 결과 확인과 중단 처리

- `index.html`에는 문제별 점수, 실패한 항목, 비교에서 빠진 회차와 계획이 있습니다. `report.html`은 완성된 쌍이 생기면 만들어집니다. `quality.html`과 `blind.html`에서 변경한 코드와 실제 차이도 비교하세요.
- 수치만 다시 보려면 `python -m skill_eval.study_report experiments/hard`, 코드 분석만 다시 만들려면 `python -m skill_eval quality experiments/hard`입니다. 두 명령 모두 모델을 호출하지 않습니다.
- 한도나 도구 오류로 멈추면 먼저 `results/실행번호/trial.json`에서 이미 전송했는지 확인하세요. 기록을 삭제하고 새로 실행하면 같은 요청을 중복해서 보낼 수 있습니다.
- 제출물 저장 후 채점만 중단됐고 상태가 `grading`이면 `python -m skill_eval.study experiments/hard finish-grade --trial 실행번호 --approve 승인값`으로 채점만 다시 시작합니다. 이어서 보고서를 다시 만드세요.
- 코드, 입력, 문제나 이미지가 바뀌면 예전 승인은 사용할 수 없습니다. 기존 폴더를 보존하고 새로운 계획을 준비하세요. 중단된 평가의 재전송은 별도로 판단하세요.
- 모델을 쓰지 않고 실제 채점기와 보고서 생성을 확인하려면 위에서 `session`을 준비한 뒤 `python tests/offline_harbor.py experiments/hard`를 실행하세요. 출제 측 문제 파일과 이미지로 임시 환경을 만들고 모의 답안으로 첫 회차와 나머지 회차를 검증합니다.

원본 문제와 채점 파일은 실행하는 PC에서 내려받습니다. `experiments/`에는 지침, 스킬과 답안, 시험 환경 파일이 남습니다. 결과를 공유하려면 필요한 통계만 따로 정리하세요.
