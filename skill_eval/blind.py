"""A local reviewer view. Keep media next to the page and never execute trial HTML."""

import json
import secrets
from pathlib import Path
from urllib.parse import quote


def _file(root: Path, name: str) -> dict | None:
    rel = Path(name.replace("\\", "/"))
    if rel.is_absolute() or ":" in name or ".." in rel.parts or "\0" in name:
        raise ValueError("결과물은 보고서 폴더 안의 상대 경로여야 합니다.")
    # RISK(security): trial output can contain links to files outside the run.
    path = (root / rel).resolve()
    if not path.is_relative_to(root):
        raise ValueError("보고서 밖으로 연결된 파일은 열 수 없습니다.")
    if not path.is_file():
        return None
    suffix = rel.suffix.lower()
    from .quality import CODE

    if suffix in {".txt", ".md", ".html", ".htm", ".diff"} | CODE:
        return {
            "kind": "text",
            "text": path.read_text(encoding="utf-8-sig", errors="replace"),
        }
    if suffix in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".webm"}:
        kind = "video" if suffix in {".mp4", ".webm"} else "img"
        return {"kind": kind, "url": "./" + quote(rel.as_posix())}
    return None


def render(rows: list[dict], root: Path, labels=None) -> str:
    labels = labels or ["기본 조건", "평가 조건"]
    root = root.resolve()
    groups, ids = {}, set()
    if len({bool(row.get("demo")) for row in rows}) > 1:
        raise ValueError("예시와 실제 결과를 섞지 마세요.")
    for row in rows:
        key = tuple(
            row.get(k)
            for k in ("provider", "version", "expected_model", "expected_effort")
        )
        key = (key, row["task"], row["repeat"])
        group = groups.setdefault(key, {})
        arm = row["arm"]
        if arm not in {"base", "test"} or arm in group or row["id"] in ids:
            raise ValueError("실험 조건 또는 실행 번호가 중복되거나 잘못됐습니다.")
        ids.add(row["id"])
        files = [_file(root, name) for name in row["artifacts"]]
        group[arm] = dict(
            id=row["id"],
            arm=arm,
            condition=labels[0 if arm == "base" else 1],
            model=row.get("expected_model"),
            outcome=row["outcome"],
            files=[f for f in files if f is not None],
        )
    pairs = []
    for (_, task, repeat), group in groups.items():
        if len(group) != 2 or any(not item["files"] for item in group.values()):
            continue
        a, b = group["base"], group["test"]
        if secrets.randbelow(2):
            a, b = b, a
        pairs.append({"task": task, "repeat": repeat, "A": a, "B": b})
    data = json.dumps(pairs, ensure_ascii=False, separators=(",", ":"))
    # RISK(security): a literal closing script tag would escape the JSON element.
    data = data.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    badge = "예시 자료" if rows and rows[0].get("demo") else "실험 결과물"
    skipped = len(groups) - len(pairs)
    note = (
        f"한쪽이라도 열 수 있는 자료가 없는 {skipped}쌍은 제외했습니다."
        if skipped
        else ""
    )
    return (
        _PAGE.replace("@badge@", badge).replace("@note@", note).replace("@pairs@", data)
    )


_PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src 'self' file:; media-src 'self' file:; base-uri 'none'; form-action 'none'">
<title>결과물 가림 비교</title>
<style>
*{box-sizing:border-box}body{background:#f5f7f5;color:#16313c;font:16px/1.65 'Malgun Gothic',sans-serif;
word-break:keep-all;overflow-wrap:anywhere;margin:0}main{width:min(1320px,94%);margin:30px auto}
h1{font-size:clamp(24px,3vw,36px);margin:10px 0}h2{margin:0 0 10px;font-size:20px}
header,.buttons{display:flex;align-items:center;gap:9px;flex-wrap:wrap}header{justify-content:space-between;
font-weight:700;color:#06655b}progress{accent-color:#006b60;width:min(100%,240px)}
#pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:14px}
article,.panel{background:white;border:1px solid #cedcdb;border-radius:14px;padding:18px;margin:14px 0}
article{margin:0}section p{white-space:pre-wrap;margin:8px 0}pre{white-space:pre-wrap;font:inherit;
max-height:65vh;overflow:auto;margin:0}figure{margin:12px 0}figure+figure{border-top:1px solid #cedcdb;padding-top:14px}
img,video{width:100%;max-height:72vh;object-fit:contain;display:block}small{color:#435c69}
button,textarea{font:inherit;color:inherit;border:1px solid #adbfbe;border-radius:8px;padding:9px 15px;
background:white}button{cursor:pointer;font-weight:700}button:disabled{opacity:.5;cursor:default}
button[aria-pressed=true],.primary{color:white;background:#006b60;border-color:#006b60}
label{display:block;margin:15px 0}textarea{display:block;width:100%;resize:vertical;margin-top:4px}
@media(max-width:700px){#pair{grid-template-columns:1fr}main{margin-top:14px}article,.panel{padding:13px}}
</style></head>
<body><main><header><span id="badge">@badge@ · 가림 비교</span><progress id="progress" value="0"></progress></header>
<h1>실제로 쓰고 싶은 결과물을 고르세요.</h1>
<p>양쪽의 순서를 문제마다 섞었습니다. 모두 선택한 뒤 조건과 실행 번호를 볼 수 있습니다.
기능 검사 결과는 별도로 판단합니다.</p><small>@note@ 새로고침하면 저장하지 않은 선택이 사라집니다.</small>
<h2 id="task" aria-live="polite"></h2><div id="pair"></div>
<section id="review" class="panel" hidden>
<div id="choices" class="buttons"><button data-choice="A">A 선택</button><button data-choice="B">B 선택</button>
<button data-choice="tie">동률</button><button data-choice="reject">둘 다 탈락</button>
<button data-choice="skip">판단 보류</button></div>
<label>이유 (선택)<textarea id="why" rows="2" maxlength="4000"></textarea></label>
<button id="confirm" class="primary" disabled>선택 확정</button></section>
<button id="reveal" class="primary" hidden>조건과 이름 공개</button>
<section id="results" hidden><h2>선택 기록</h2><button id="export" class="primary">기록 저장 (.json)</button></section>
<noscript>비교 화면을 사용하려면 브라우저에서 자바스크립트를 켜 주세요.</noscript>
</main><script id="data" type="application/json">@pairs@</script>
<script>
'use strict';
const el = id => document.getElementById(id);
const pairs = JSON.parse(el('data').textContent), votes = [];
const buttons = [...el('choices').querySelectorAll('button')];
const node = (tag,text) => {const n=document.createElement(tag);n.textContent=text;return n};
let choice = null;
function show(){
  el('progress').max=pairs.length||1;
  el('progress').value=votes.length;
  const row = pairs[votes.length];
  el('pair').replaceChildren();
  el('review').hidden=!row;
  if(!row){
    el('task').textContent=votes.length?'모든 선택을 마쳤습니다.':'함께 비교할 수 있는 결과물이 없습니다.';
    el('reveal').hidden=!votes.length;return;
  }
  el('task').textContent=(votes.length+1)+' / '+pairs.length+'　'+row.task+' · '+row.repeat+'회차';
  for(const side of ['A','B']){
    const card=document.createElement('article');
    card.append(node('h2',side+'안'));
    for(const file of row[side].files){
      const figure=document.createElement('figure');
      if(file.kind==='text')figure.append(node('pre',file.text));
      else{
        const media=document.createElement(file.kind);
        if(file.kind==='video'){media.controls=true;media.playsInline=true;media.preload='metadata'}
        else media.alt=side+'안 이미지';
        media.onerror=()=>figure.replaceChildren(node('p','결과물을 재생하거나 열 수 없습니다. 판단 보류를 권합니다.'));
        media.src=file.url;figure.append(media);
      }
      card.append(figure);
    }
    el('pair').append(card);
  }
  el('why').value='';choice=null;el('confirm').disabled=true;
  for(const b of buttons)b.setAttribute('aria-pressed','false');
}
for(const b of buttons)b.onclick=()=>{
  choice=b.dataset.choice;el('confirm').disabled=false;
  for(const x of buttons)x.setAttribute('aria-pressed',String(x===b));
};
el('confirm').onclick=()=>{
  const row=pairs[votes.length];
  if(!row||!choice)return;
  const {task,repeat}=row;
  const info=({id,arm,outcome,condition,model})=>({id,arm,outcome,condition,model});
  votes.push({task,repeat,choice,reason:el('why').value,A:info(row.A),B:info(row.B),
    chosen_arm:row[choice]?.arm??null,at:new Date().toISOString()});
  show();window.scrollTo(0,0);
};
el('reveal').onclick=()=>{
  if(votes.length!==pairs.length)return;
  el('reveal').hidden=true;el('results').hidden=false;
  for(const vote of votes){
    const article=document.createElement('article');
    article.append(node('h2',vote.task+' · '+vote.repeat+'회차'),
      node('p','선택　'+buttons.find(b=>b.dataset.choice===vote.choice).textContent));
    for(const side of ['A','B']){
      const x=vote[side];
      article.append(node('p',side+'안 · '+x.condition+(x.model?' · '+x.model:'')+' · '+x.id));
    }
    if(vote.reason)article.append(node('p','이유　'+vote.reason));
    el('results').append(article);
  }
};
el('export').onclick=()=>{
  const data={demo:el('badge').textContent.startsWith('예시'),votes};
  const url=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  const link=document.createElement('a');link.href=url;link.download='votes-'+Date.now()+'.json';
  document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),2000);
};
show();
</script></body></html>"""
