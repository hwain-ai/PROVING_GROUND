"""Subscription worker invariants. The optional Docker check has no network or login."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from skill_eval.subscription import codex, codex_worker as worker


class CodexSubscriptionTests(unittest.TestCase):
    def test_only_supported_personal_plans_with_headroom(self):
        window = {"usedPercent": 3, "windowDurationMins": 10080}

        def example(plan="prolite", **changes):
            limits = dict(planType=plan, primary=window, **changes)
            return {"rateLimits": limits, "rateLimitsByLimitId": {"codex": limits}}

        self.assertEqual(worker._quota(example())["used_percent"], [3])
        for sample in [
            example("unknown"),
            example("free"),
            example(spendControlReached=True),
            example(rateLimitReachedType="rate_limit_reached"),
        ]:
            with self.assertRaises(worker.QuotaError):
                worker._quota(sample)
        window["usedPercent"] = 99
        with self.assertRaises(worker.QuotaError):
            worker._quota(example())

    def test_watchdog_stops_at_quota_or_credit_change_and_does_not_publish_balance(
        self,
    ):
        evidence = {}
        before = {"balance": "237.50"}
        worker._check_event(
            {"primary": {"used_percent": 9}, "credits": before}, before, evidence
        )
        self.assertEqual(evidence, {"quota_events": 1, "peak_percent": 9})
        for event in (
            {"primary": {"used_percent": 90}},
            {"secondary": {"used_percent": 96}},
            {"credits": {"balance": "237.49"}},
            {"spend_control_reached": True},
            {"rate_limit_reached_type": "rate_limit_reached"},
            {"plan_type": "free"},
        ):
            with self.assertRaises(worker.QuotaError):
                worker._check_event(event, before, evidence)
        self.assertNotIn("237", json.dumps(evidence))

    def test_exactly_one_instruction_and_no_personal_skills(self):
        def scan(*texts):
            items = [dict(role="user", content=[{"text": t}]) for t in texts]
            return worker._valid(worker._visible(items, "query", "my instructions"))

        self.assertTrue(scan("query", "my instructions"))
        self.assertFalse(scan("query"))
        self.assertFalse(scan("query", "my instructions", "my instructions"))
        self.assertFalse(scan("query", "my instructions", "(file: r0/abc/SKILL.md)"))

    def test_probe_has_no_login_network_or_host_socket(self):
        args = codex._command("pg-cli-test", Path(__file__).resolve(), offline=True)
        self.assertEqual(args[args.index("--network") + 1], "none")
        self.assertNotIn("docker.sock", " ".join(args))
        self.assertNotIn("auth.json", " ".join(args))
        self.assertNotIn("--privileged", args)
        self.assertTrue(
            all(
                arg.endswith(",readonly")
                for arg in args
                if arg.startswith("type=bind,")
            )
        )

    @unittest.skipUnless(
        os.environ.get("PG_OFFLINE_CODEX") == "1", "Opt-in Docker CLI fixture"
    )
    def test_offline_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            guide = base / "AGENTS.md"
            guide.write_text("Isolated fixture guidance.", encoding="utf8")
            mcp = Path(__file__).resolve().parents[1] / "skill_eval" / "pg_server.py"
            info = codex.probe(
                prompt="metadata only",
                instruction=guide,
                mcp=[
                    sys.executable,
                    str(mcp),
                    "--container",
                    "pg-test",
                    "--log",
                    str(base / "pg.log"),
                    "--skill",
                    str(guide),
                ],
            )
            print(json.dumps(info, ensure_ascii=False), flush=True)
            self.assertEqual(info["status"], "ok", info)
            self.assertFalse(info["submitted"])
            self.assertEqual(info["isolation"]["mcp_tools"], ["exec", "read_skill"])
            self.assertIn("max", info["evidence"]["levels"])

    def test_child_effort_must_also_match(self):
        def agent(key, parent, effort):
            return dict(
                id=key,
                parent=parent,
                effort=effort,
                model=worker.MODEL,
                usage={"input": 10, "cached": 4, "output": 8, "reasoning": 2},
                request_count=1,
            )

        state = worker.initial()
        raw = {
            "agents": [agent("parent", None, "max"), agent("sub", "parent", "xhigh")],
            "usage_complete": True,
            "tree_complete": True,
            "warnings": [],
        }
        worker._summarize(raw, state)
        self.assertFalse(state["evidence"]["requested_effort_match"])
        self.assertEqual(state["agents"][1]["effort"], "xhigh")
        self.assertEqual(
            state["usage"], dict(input=20, cached=8, output=16, reasoning=4)
        )
        self.assertEqual(state["agents"][1]["parent"], "agent-1")
        self.assertEqual(state["agents"][0]["id"], "agent-1")
        state = worker.initial()
        raw["agents"][1]["effort"] = "max"
        worker._summarize(raw, state)
        self.assertTrue(state["evidence"]["requested_effort_match"])
        state = worker.initial()
        raw["tree_complete"] = False
        worker._summarize(raw, state)
        self.assertFalse(state["usage_complete"])
        self.assertIsNone(state["usage"]["input"])

    def test_reconcile_only_when_an_identified_event_matches(self):
        notice = {
            "type": "item.completed",
            "item": {"type": "sub_agent_activity", "kind": "completed"},
        }
        record = {"kind": "completed", "agent_thread_id": "child"}
        diagnostics = {}
        worker._reconcile([notice], [], diagnostics)
        worker._reconcile([notice], [record, record], diagnostics)
        self.assertNotIn("agent_thread_id", notice["item"])
        worker._reconcile([notice], [record], diagnostics)
        self.assertEqual(notice["item"]["agent_thread_id"], "child")
        self.assertEqual(diagnostics["identified_notices"], 1)
        self.assertEqual(diagnostics["anonymous_notices"], 1)

    @unittest.skipUnless(
        os.environ.get("PG_OFFLINE_CODEX") == "1",
        "Opt-in fake events on Docker loopback only",
    )
    def test_offline_execution_and_fork(self):
        import subprocess
        import uuid

        with tempfile.TemporaryDirectory() as tmp:
            guide = Path(tmp) / "AGENTS.md"
            guide.write_text("Synthetic instructions.", encoding="utf8")
            args = codex._command("pg-fixture-" + uuid.uuid4().hex, guide, offline=True)
            args[-1] = "-"
            result = subprocess.run(
                args,
                input=LOOPBACK_FIXTURE.encode("utf8"),
                capture_output=True,
                timeout=100,
            )
            self.assertEqual(result.returncode, 0, (result.stdout, result.stderr))


# Never use a real key, account, or network. Only the CLI and its built-in approval checks are real.
LOOPBACK_FIXTURE = r'''
import os,json,sys,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
sys.path.insert(0,"/opt/pg")
import worker
# The public subscription preset has a single worker. This fixture also
# exercises accounting of a forced fork, without a real login or network.
assert worker.AGENT_FLAG=="--no-subagents"
assert worker.EFFORT=="max"
worker.AGENT_FLAG="--subagents"
assert {p.name for p in Path('/sys/class/net').iterdir()}=={"lo"} and not (worker.HOME/'auth.json').exists()
mcp=Path('/tmp/mock.py')
mcp.write_text("""
import json,sys
for line in sys.stdin:
    rpc=json.loads(line)
    if "id" not in rpc:
        continue
    if rpc["method"]=="initialize":
        result={"protocolVersion":rpc["params"]["protocolVersion"],"capabilities":{"tools":{}},
                  "serverInfo":{"name":"pg","version":"0.0.1"}}
    elif rpc["method"]=="tools/list":
        result={"tools":[{"name":name,"description":"Fixture","inputSchema":{"type":"object","properties":{}}}
                         for name in ["exec","read_skill","forbidden"]]}
    elif rpc["method"]=="tools/call":
        name=rpc["params"]["name"]
        with open("/tmp/calls","a") as out:
            out.write(name+"\\n")
        result={"content":[{"type":"text","text":"fixture-"+name}]}
    else:
        result={}
    print(json.dumps({"jsonrpc":"2.0","id":rpc["id"],"result":result}),flush=True)
""")
class Endpoint(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.1"
    def log_message(self,*args): pass
    def do_GET(self): self.send_error(426)
    def do_POST(self):
        req=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        assert req["reasoning"]["effort"]=="max"
        self.server.num+=1
        n=self.server.num
        assert n<=10
        i=req["input"]
        if n==1:
            item=dict(type='custom_tool_call',name='exec',namespace='functions',input="for (const name of ['exec','read_skill','forbidden']) { let key='mcp__pg__'+name; text([key,typeof tools[key]]); if(typeof tools[key]==='function') text(await tools[key]({})); }",call_id='call_1',id='ctc_1')
        elif n==2:
            assert "mcp__pg__forbidden" in str(i) and "undefined" in str(i)
            item=dict(type='function_call',name='spawn_agent',namespace='collaboration',arguments=json.dumps(dict(task_name='check',message='child fixture',fork_turns="all")),call_id="call_2",id='fc_2')
        elif any("/root/check" in str(e.get("output","")) for e in i) and not any(s.get("name")=="wait_agent" for s in i):
            item=dict(type='function_call',name='wait_agent',namespace='collaboration',arguments=json.dumps(dict(timeout_ms=20000)),call_id="call_"+str(n),id='fc_'+str(n))
        else:
            item=dict(type='message',role='assistant',content=[dict(type='output_text',text='fixture ok',annotations=[])],id='msg_'+str(n))
        res=dict(id='resp_'+str(n),model=worker.MODEL,object='response')
        start={**item,**({'content':[]} if item['type']=='message' else {'arguments':''} if item['type']=='function_call' else {'input':''})}
        events=[dict(type='response.created',response={**res,'status':'in_progress'}),dict(type='response.output_item.added',output_index=0,item=start),dict(type='response.output_item.done',output_index=0,item=item),
           dict(type='response.completed',response={**res,'status':'completed','output':[item],'usage':dict(input_tokens=40,input_tokens_details={'cached_tokens':20},output_tokens=10,output_tokens_details={'reasoning_tokens':3},total_tokens=50)})]
        data="".join(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n" for ev in events).encode()
        self.send_response(200);self.send_header("Content-Type","text/event-stream");self.send_header("Content-Length",str(len(data)));self.end_headers();self.wfile.write(data)
with ThreadingHTTPServer(("127.0.0.1",0),Endpoint) as server:
    server.num=0
    threading.Thread(target=server.serve_forever,daemon=True).start()
    worker._cli("debug","prompt-input",*[v for d in worker.DISABLED for v in ("--disable",d)])
    builtins=sorted((worker.HOME/"skills").rglob("SKILL.md"))
    cfg="skills.config=["+",".join('{path="'+str(p)+'",enabled=false}' for p in builtins)+"]"
    os.environ["OPENAI_API_KEY"]="sk-local-fixture-never-valid"
    options=worker._options()+["-c",'forced_login_method="api"',"-c",'mcp_servers.pg.args=["-u","/tmp/mock.py"]','-c',f'openai_base_url="http://127.0.0.1:{server.server_port}/v1"']
    options.extend(["-c",cfg])
    state=worker.initial()
    worker._measure({"prompt":"offline fixture","timeout":40},state,options,"Synthetic instructions.",{})
    print(json.dumps(state))
    assert state["status"]=="ok"
    assert state["usage_complete"] and state["tree_complete"]
    assert state["usage"]==dict(input=200,cached=100,output=50,reasoning=15)
    assert state["evidence"]["identified_notices"]==1
    assert Path("/tmp/calls").read_text().splitlines()==["exec","read_skill"]
    server.shutdown()
'''
