"""Isolated local HTML / update / conflict replay; no live website check."""
import json,sys,tempfile,subprocess,urllib.parse
from pathlib import Path
root=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(root/'scripts'),str(root/'tests')]
from init_wiki import initialize_kb
from kb_fixture import page
from wiki_local_sources import source_uri,bind
from synthesis_wiki import build_plan
from wiki_config import load_schema
from wiki_metadata import split_frontmatter
cases=json.loads((root/'tests/fixtures/semantic-replay.json').read_text())['sources']
def cli(script,kb,*args):
 p=subprocess.run([sys.executable,str(root/'scripts'/script),str(kb),*args],text=True,capture_output=True)
 if p.returncode: raise RuntimeError(p.stdout+p.stderr)
 return p.stdout
with tempfile.TemporaryDirectory() as temp:
 kb=initialize_kb(Path(temp)/'kb')
 originals=[]
 for i,case in enumerate(cases):
  inputs=['--url','data:text/html;charset=utf-8,'+urllib.parse.quote(case['html'])] if 'html' in case else ['--text',case['text']]
  raw=Path(cli('ingest_raw.py',kb,*inputs,'--title',case['title'],'--source-id',case['id']).strip())
  text=raw.read_text()
  if i==0:
   assert '10' in text and '20' in text and 'https://example.org/sub/a' in text
   assert '不提供云端同步' in text
  if i==1: assert '12 元' in text and '未说明报价日期和条件' in text
  if i==2:
   assert '15' in text and all(path.read_bytes()==data for path,data in originals)
  originals.append((raw,raw.read_bytes()))
  rel=raw.relative_to(kb).as_posix();uri=source_uri(rel)
  summary=f'wiki/summaries/{case["id"]}.md'
  body=('## 摘要\n\nA 产品用于离线记录，不提供云端同步。\n\n## 关键要点\n\n目录中 A 产品售价 '+('15' if i==2 else '10')+' 元，B 产品售价 20 元。') if i!=1 else '## 摘要\n\n独立报价 A 产品售价 12 元。\n\n## 关键要点\n\n未说明报价日期和条件，不据此消解与目录的差异。'
  (kb/summary).write_text(page('source-summary',case['title'],body,sources=[{'resource':uri}]))
  bind(kb,summary,rel)
  plan=build_plan(kb,load_schema(),details=True)
  assert summary not in plan['untraced_summaries']
  # The source and summary above were actually checked before recording completion.
  _,metadata,body,_=split_frontmatter((kb/summary).read_text(),'0.3')
  metadata['synthesis']={'reviewed_sha256':plan['fingerprints'][summary],'reviewed_in':plan['review_id'],'deferred':[]}
  from kb_fixture import markdown
  (kb/summary).write_text(markdown(metadata,body))
  bind(kb,summary,rel,renew=True)
 # Preserve both conflicting prices and history with actual source identity.
 sources=[{'resource':source_uri(path.relative_to(kb).as_posix()),**({'historical':True} if j==0 else {})} for j,(path,_) in enumerate(originals)]
 entity='wiki/entities/product-a.md'
 (kb/entity).write_text(page('entity','A 产品','## 定义\n\nA 产品又称产品 A，用于离线记录，不提供云端同步。\n\n## 报价与缺口\n\n当前目录报价 15 元，历史目录报价 10 元；独立报价为 12 元，日期与条件未知，保留差异，不能判断哪份报价适用于同一交易条件。',aliases=['产品 A'],sources=sources))
 for path,_ in originals: bind(kb,entity,path.relative_to(kb).as_posix())
 index=kb/'wiki/index.md';index.write_text(index.read_text()+'\n- [A 产品](/entities/product-a.md)\n')
 assert 'product-a' in cli('search_wiki.py',kb,'产品 A')
 cli('lint_wiki.py',kb,'--fix')
 cli('lint_wiki.py',kb,'--lint-files',entity,'--fail-on','error')
 assert all(path.read_bytes()==data for path,data in originals)
 print(json.dumps({'result':'passed','source_versions':3,'raw_bytes_preserved':True,'alias_reused':True,'conflict':'15 / historical 10 / independent 12; date and conditions unknown','limitation':'local HTML data URI, no live website availability check'},ensure_ascii=False))
