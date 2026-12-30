# PROVING_GROUND

[한국어](README.md) · **English**

**Find out whether a skill or instruction file still helps after a model upgrade.** PROVING_GROUND gives Codex, Claude Code, or Gemini the same tasks with and without one file. Compare pass rates, code quality, elapsed time, and estimated cost.

A code design skill might leave the pass rate unchanged. Did the agent finish sooner? Did it touch fewer files? You can inspect the changes side by side or hide the labels and choose the version you prefer. You can also use blind comparisons for designs, writing, and plans.

[![Sample report comparing results with and without a skill across models.](docs/preview.png)](docs/preview.png)

*The chart uses sample data. Download the [interactive example](docs/preview.html) and open it in a browser to compare models and dates. The command-line messages, generated reports, and detailed guides are currently in Korean.*

## Choose what to test

| File to evaluate | A · Without | B · With |
| --- | --- | --- |
| A single, self-contained `SKILL.md` | No personal skills | The agent reads and applies the selected skill first. |
| A copy of `AGENTS.md`, `CLAUDE.md`, or `GEMINI.md` | No personal instructions or skills | The agent receives your instructions without personal skills. |

Remove skill calls from instruction files before testing. When testing a skill, you can pass `--guide path/to/instructions.md` to keep the same instructions in both conditions. The order of A and B alternates across attempts.

The planner searches [66 Terminal-Bench 4.1 tasks](https://github.com/harbor-framework/terminal-bench/tree/4070d6cef56a7d20cb5dc98d5e10ada88a6b9440/tasks) and [51 SWE-bench Pro V2 HARD tasks](https://github.com/scaleapi/SWE-bench_Pro-os/tree/66f92766bba642462d4bbe5479e83f91f9211862/v2). It filters for difficulty and environment requirements, then matches the remaining tasks to your file. For example, a database recovery guide might prompt a test of whether a system restores committed writes after a crash.

## Ask your agent to set up the comparison

Open the repository in a new session and paste the request below. Replace the agent name and path with your own. The evaluation instructions are already in the repository.

> Read `skills/skill-eval/SKILL.md`. Evaluate my skill at "path/to/SKILL.md" with Codex. Choose relevant, challenging tasks from both benchmarks. Explain why you chose them, how they will be graded, and how many runs the plan requires. Show me the plan in English and wait for my approval. Use only my existing subscription.

## Run it yourself

### 1. Create a plan

Use a recent version of Git and Python 3.11 or later. Start with **Python 3.13** if you plan to run Terminal-Bench tasks. The first run downloads the public benchmark files. Planning does not call a model or start Docker.

```sh
git clone https://github.com/hwain-ai/PROVING_GROUND.git
cd PROVING_GROUND
python -m skill_eval design experiments/first --skill examples/edge-cases/SKILL.md --providers codex
```

Replace `examples/edge-cases/SKILL.md` with the path to your own skill. To test instructions, use the following command instead and replace `examples/instruction.md` with the path to your edited copy. Use a new folder for each plan.

```sh
python -m skill_eval design experiments/rules --instruction examples/instruction.md --providers codex
```

Open **`design.html`** in the folder you chose (`experiments/first` or `experiments/rules`). Review the selected tasks, original prompts, exclusions, model settings, and run order. The planner chooses up to three relevant tasks and stops if none match. To narrow the search, start a new plan in a different folder and add `--focus "database crash recovery"`.

Each agent attempts each task three times per condition, with a one-hour limit per attempt. With three tasks, that's 18 attempts for Codex alone or 54 for `--providers codex claude gemini`. Setup and grading take additional time.

**Just want to see a report?** Run `python -m skill_eval sample` from the repository root and open `experiments/sample-report/report.html`. To generate another sample, use a new folder such as `python -m skill_eval sample experiments/sample-2`.

### 2. Prepare the approved experiment

**Live evaluations require Docker running Linux containers.** Each attempt starts in a fresh workspace. A separate container grades the submission. Some tasks also require Docker Compose, and SWE-bench Pro uses Linux images for AMD64.

Sign in to the agent you selected. The [subscription runners](skill_eval/profiles.py) use pinned versions.

| `--providers` | Setup |
| --- | --- |
| `codex` | Sign in to the Codex CLI with your ChatGPT subscription. The runner reads `~/.codex/auth.json`. Build the Codex image below. |
| `claude` | Windows with Claude Code 2.1.358 and a Claude Pro or Max subscription. |
| `gemini` | Windows with Antigravity CLI (`agy`) 1.6.4 or 1.6.5. Sign in and check that `agy usage --json` shows your remaining quota. |

If your plan includes Terminal-Bench, **both the grader check and the live run require Python 3.13 and Harbor 0.31.0**. Harbor runs the grading program supplied by each task's authors. Set up a virtual environment in the repository root.

**Windows PowerShell**

```powershell
$env:PYTHONUTF8 = "1"
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install "harbor==0.31.0"
```

**Linux**

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install "harbor==0.31.0"
```

Keep that environment active for the next commands. If you selected Codex, build its image once.

```sh
docker build --target cli -t skill-eval:codex-0180 .
```

### 3. Check the graders and run

After reviewing the plan, replace `PLAN_ID` with the full identifier at the bottom of `design.html` or next to `계획 식별값` in the terminal. For the instructions example, use `experiments/rules` in place of `experiments/first` throughout. If the plan or inputs change, review a new plan before running it.

The optional check below prepares the task environments and tests the graders **without sending any tasks to an evaluation model**.

```sh
python -m skill_eval evaluate experiments/first --approve PLAN_ID --checks-only
```

**The next command uses your subscription.** One attempt can make multiple model requests. Check your remaining quota and disable paid overages and automatic top-ups if you need to stay within your plan. The runner cannot enforce an account spending limit.

```sh
python -m skill_eval evaluate experiments/first --approve PLAN_ID
```

Both conditions start from the same task and use the same official grader. Terminal-Bench uses each task's grading program. SWE-bench Pro runs Scale AI's required tests on a clean copy of the repository with the agent's changes applied. A pass requires full credit within the time limit. Reading a skill earns no points.

## Read your results

Open these files in the experiment folder, `experiments/first` in this example.

| File | What to look for |
| --- | --- |
| `report.html` | Compare pass rates, time, usage, and estimated cost for matched attempts. |
| `quality.html` | Inspect changed files and tests. Function complexity and exception handling analysis are available for Python only. |
| `blind.html` | Compare code, text, images, or videos before revealing which condition produced each result. |
| `evidence.html` | Check individual scores, excluded runs, reasoning settings, subagent activity, and usage records. |

The cost view estimates what the recorded usage would cost at published API rates. Actual charges remain unknown without billing records for the task.

**Keep your data private.** The `experiments/` folder contains copies of your inputs, answers, and code. Git ignores it by default. During a live evaluation, your provider may receive those inputs and tool output. Remove secrets and personal information from the copies you use, and review individual files before sharing them.

## Further reading in Korean

- [Agent setup, custom tasks, and grading scripts](docs/usage.md)
- [Task selection, approval, grading, and resuming an experiment](docs/automatic.md)
- [Reproduce the original three Terminal-Bench tasks](docs/harbor-study.md)
- [What the measurements can and cannot verify](docs/audit.md)
- [Instructions for a new agent session](skills/skill-eval/SKILL.md)
