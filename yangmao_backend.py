#!/usr/bin/env python3
"""Yangmao Deals backend: multi-source freebie/deal aggregation with value scoring."""
import json, os, re, time, threading, subprocess, html
import urllib.request
from calendar import timegm
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BLOCK = ["游戏","免费领取","epic","steam","抽奖","生成视频","视频额度","小模型","试用装","优惠券5元"]
BOOST = ["免费","额度","API","Claude","GPT","Gemini","VPS","服务器","会员","订阅","白嫖","签到","美元","$"]
# Virtual credits from relay / "公益站" sites look large on paper but are not
# spendable official credit, so they must never reach the high-value band.
VIRTUAL_CREDIT = ["公益站", "中转站", "API中转"]
DATA = Path(os.environ.get("YANGMAO_DATA", "./data.json"))
PORT = int(os.environ.get("YANGMAO_PORT", "18790"))
REFRESH_SECONDS = int(os.environ.get("YANGMAO_REFRESH", "600"))
if REFRESH_SECONDS <= 0:
    raise ValueError("YANGMAO_REFRESH must be positive")
DISPLAY_ZONE = timezone(timedelta(hours=8))
# Optional model analysis (any OpenAI-compatible chat-completions endpoint).
# Unset by default: the aggregator itself needs no key and spends nothing.
LLM_API_KEY = os.environ.get("YANGMAO_LLM_API_KEY", "")
LLM_BASE_URL = os.environ.get("YANGMAO_LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
LLM_MODEL = os.environ.get("YANGMAO_LLM_MODEL", "")
state = {"updated": 0, "items": [], "sources": {}}

def published_at(timestamp):
    return format_datetime(datetime.fromtimestamp(timestamp, DISPLAY_ZONE))

def score(title):
    t = title.lower()
    if any(b.lower() in t for b in BLOCK): return -1
    s = sum(10 for b in BOOST if b.lower() in t)
    m = re.search(r"\$(\d+)", title)
    if m: s += min(int(m.group(1)), 100)
    if any(v in title for v in VIRTUAL_CREDIT):
        s = min(s, 20)
    return s

def mk(title, url, source, published, sc=None):
    title = html.unescape(re.sub(r"\s+", " ", title or "")).strip()
    if not title or not url: return None
    if sc is None: sc = score(title)
    if sc < 0: return None
    return {"title": title[:200], "url": url, "source": source, "published": published,
            "score": sc, "grade": "必薅" if sc >= 60 else "值得" if sc >= 30 else "可看"}

def curl(url, timeout=25):
    return subprocess.check_output(["curl", "-fsL", "--max-time", str(timeout),
                                    "-A", "Mozilla/5.0", url])

def fetch_rss(url, source, min_score=0, cap=20):
    items = []
    root = ET.fromstring(curl(url))
    for it in root.iter("item"):
        m = mk(it.findtext("title"), it.findtext("link"), source, it.findtext("pubDate"))
        if m and m["score"] >= min_score:
            items.append(m)
            if len(items) == cap:
                break
    return items[:cap]

def fetch_ping4u():
    h = curl("https://ping4u.cc/deals").decode("utf-8", "ignore")
    seen, items = set(), []
    for url, title in re.findall(r'<a href="(/deals/[^"]+)">([^<]{6,120})', h):
        if url in seen: continue
        seen.add(url)
        pub = None
        mm = re.search(r"x-(\d{10,})", url)
        if mm:
            ts = ((int(mm.group(1)) >> 22) + 1288834974657) / 1000
            pub = published_at(ts)
        m = mk(title, "https://ping4u.cc" + url, "Ping4U", pub)
        if m: items.append(m)
    return items[:15]

def fetch_x():
    # X 原帖经 Ping4U 日报聚合 (每条对应一个 X 帖子, url 含 x-<snowflake>)
    h = curl("https://ping4u.cc/deals/daily", 40).decode("utf-8", "ignore")
    seen, items = set(), []
    for url, raw in re.findall(r'<a href="(/deals/x-[^"]+)"[^>]*>(.*?)</a>', h, re.S):
        title = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        title = re.sub(r"\s+", " ", title).strip()
        if url in seen or len(title) < 8 or title == "阅读正文": continue
        seen.add(url)
        mm = re.search(r"x-(\d{10,})", url)
        pub = None
        if mm:
            ts = ((int(mm.group(1)) >> 22) + 1288834974657) / 1000
            if ts < time.time() - 3 * 86400: continue
            pub = published_at(ts)
        m = mk(title[:120], "https://ping4u.cc" + url, "X", pub)
        if m and m["score"] >= 20: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:15]

def fetch_v2ex():
    data = json.loads(curl("https://www.v2ex.com/api/topics/hot.json"))
    items = []
    for t in data:
        title = t.get("title", "")
        pub = published_at(t["created"]) if t.get("created") else None
        m = mk(title, t.get("url"), "V2EX", pub)
        if m and m["score"] > 0: items.append(m)
    return items[:15]

def fetch_github_tokens():
    data = json.loads(curl("https://raw.githubusercontent.com/KJAI123/free-ai-tokens/main/deals.json", 40))
    cutoff = time.time() - 7 * 86400
    items = []
    for d in data:
        if d.get("verify_status") != "verified" or not d.get("published"): continue
        va = d.get("verified_at") or ""
        try:
            ts = timegm(time.strptime(va, "%Y-%m-%dT%H:%M:%SZ"))
        except Exception:
            continue
        if ts < cutoff: continue
        title = d.get("value") or d.get("provider") or ""
        m = mk(title, d.get("url"), "GitHub开源", va)
        if m: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:15]

def fetch_welfare():
    h = curl("https://wynx1123.github.io/ai-welfare-hub/").decode("utf-8", "ignore")
    gen = re.search(r'"generatedAt":"([^"]+)"', h)
    published = gen.group(1) if gen else None
    items = []
    for chunk in h.split('{"id":"')[1:]:
        name = re.search(r'"name":"([^"]+)"', chunk)
        signup = re.search(r'"signupUrl":"([^"]+)"', chunk)
        hl = re.search(r'"highlights":\["([^"]+)"', chunk)
        if not (name and signup and hl): continue
        title = f"{name.group(1)} 公益站：{hl.group(1)}"
        if "$" not in title: continue
        m = mk(title, signup.group(1), "AI公益站导航", published)
        if m: items.append(m)
    items.sort(key=lambda x: -x["score"])
    return items[:10]

def fetch_vpslu():
    return fetch_rss("https://vpslu.com/feed.xml", "VPS录", 0, 15)

def fetch_openrouter():
    data = json.loads(curl("https://openrouter.ai/api/v1/models", 40)).get("data", [])
    cutoff = time.time() - 14 * 86400
    items = []
    for m in data:
        pr = m.get("pricing") or {}
        try:
            if float(pr.get("prompt", 1)) != 0 or float(pr.get("completion", 1)) != 0: continue
        except Exception:
            continue
        created = m.get("created") or 0
        if created < cutoff: continue
        pub = published_at(created)
        title = f"OpenRouter 免费模型：{m.get('name') or m.get('id')}（{m.get('id')}）免费 API 调用"
        it = mk(title, "https://openrouter.ai/" + (m.get("id") or ""), "OpenRouter", pub, 40)
        if it: items.append((created, it))
    items.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in items[:10]]

def fetch_github_atom(repo, source):
    root = ET.fromstring(curl(f"https://github.com/{repo}/commits.atom", 30))
    ns = {"a": "http://www.w3.org/2005/Atom"}
    cutoff = time.time() - 7 * 86400
    items = []
    for e in root.findall("a:entry", ns):
        title = (e.findtext("a:title", "", ns) or "").strip()
        upd = e.findtext("a:updated", "", ns) or ""
        link = e.find("a:link", ns)
        url = link.get("href") if link is not None else f"https://github.com/{repo}"
        try:
            ts = timegm(time.strptime(upd, "%Y-%m-%dT%H:%M:%SZ"))
        except Exception:
            continue
        if ts < cutoff: continue
        pub = published_at(ts)
        it = mk(f"{source}更新：{title}", url, source, pub, 25)
        if it: items.append(it)
        if len(items) >= 3: break
    return items


FETCHERS = [
    ("LINUX DO福利区", lambda: fetch_rss("https://linux.do/c/welfare/36.rss", "LINUX DO福利区", 0, 25)),
    ("Ping4U", fetch_ping4u),
    ("X", fetch_x),
    ("V2EX", fetch_v2ex),
    ("NodeSeek", lambda: fetch_rss("https://rss.nodeseek.com/", "NodeSeek", 10, 15)),
    ("GitHub开源", fetch_github_tokens),
    ("AI公益站导航", fetch_welfare),
    ("VPS录", fetch_vpslu),
    ("OpenRouter", fetch_openrouter),
    ("薅羊毛情报站", lambda: fetch_github_atom("jiuyuan233/wool-gathering", "薅羊毛情报站")),
    ("白嫖雷达", lambda: fetch_github_atom("ZiChuanLan/freebie-radar", "白嫖雷达")),
    ("AI免费额度数据集", lambda: fetch_github_atom("KJAI123/free-ai-tokens", "AI免费额度数据集")),
    ("免费API中转导航", lambda: fetch_github_atom("liumowan/Free-API", "免费API中转导航")),
    ("永久免费LLM API", lambda: fetch_github_atom("mnfst/awesome-free-llm-apis", "永久免费LLM API")),
    ("云服务免费层", lambda: fetch_github_atom("ripienaar/free-for-dev", "云服务免费层")),
]


def dedup_items(items, cap=80):
    """Highest score wins per canonical URL; result sorted by score."""
    seen, out = set(), []
    for it in sorted(items, key=lambda x: -x["score"]):
        if it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
    return out[:cap]

def load_state():
    """Serve the last persisted snapshot immediately on restart instead of
    an empty feed while the first refresh is still running."""
    try:
        saved = json.loads(DATA.read_text(encoding="utf-8"))
        sources = saved.get("sources", {})
        if isinstance(saved.get("items"), list) and isinstance(sources, dict):
            # Older snapshots may include raw exception messages.
            counts = {name: count if isinstance(count, int) else "err"
                      for name, count in sources.items()}
            state.update(updated=saved.get("updated", 0), items=saved["items"], sources=counts)
    except FileNotFoundError:
        pass
    except (OSError, ValueError, AttributeError) as exc:
        print("snapshot load failed", type(exc).__name__, flush=True)
    return state

def save_snapshot(snapshot):
    DATA.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA.parent, delete=False)
    tmp = Path(file.name)
    try:
        with file:
            json.dump(snapshot, file, ensure_ascii=False)
        tmp.replace(DATA)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

def refresh_once():
    global state
    items, sources = [], {}
    started = time.monotonic()
    succeeded = 0
    for name, fn in FETCHERS:
        try:
            got = fn()
            sources[name] = len(got)
            items.extend(got)
            succeeded += 1
        except Exception as exc:
            sources[name] = f"err: {type(exc).__name__}"
    if succeeded:
        snapshot = {"updated": int(time.time()), "items": dedup_items(items), "sources": sources}
        save_snapshot(snapshot)
        state = snapshot
    else:
        # Keep the last successful timestamp and durable snapshot during outages.
        state = dict(state, sources=sources)
    print("refreshed" if succeeded else "refresh failed", len(state["items"]),
          "seconds", round(time.monotonic() - started, 3), sources, flush=True)
    return state

def refresh():
    while True:
        try:
            refresh_once()
        except Exception as exc:
            print("refresh failed", type(exc).__name__, flush=True)
        time.sleep(REFRESH_SECONDS)

class ModelNotConfigured(RuntimeError):
    pass

def analyze_with_model(title, url=""):
    """Ask an OpenAI-compatible model whether a deal is actually usable.

    Returns the model's text. Raises RuntimeError when no model is
    configured, so callers can answer 503 instead of faking an analysis.
    The key only ever comes from the environment, never from code or git.
    """
    if not (LLM_API_KEY and LLM_MODEL):
        raise ModelNotConfigured("model analysis not configured")
    prompt = (
        "判断这条免费额度/优惠信息是否真正可用，只依据标题和链接，不要编造。"
        "依次回答：1) 是官方额度还是中转站虚额度；2) 领取门槛（地区/绑卡/"
        "学生/新用户/邀请码）；3) 值不值得领，一句话结论。\n"
        f"标题：{title}\n链接：{url}")
    body = json.dumps({
        "model": LLM_MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
    }).encode()
    req = urllib.request.Request(
        LLM_BASE_URL + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": f"Bearer {LLM_API_KEY}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read())
    return data["choices"][0]["message"]["content"].strip()

INDEX_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>羊毛空间 · Yangmao Deals</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;background:#faf7f2;color:#222}
header{padding:20px;max-width:880px;margin:auto}
h1{margin:0 0 4px;font-size:26px} .sub{color:#777;font-size:14px}
input{width:100%;box-sizing:border-box;padding:10px 12px;margin:14px 0;
border:1px solid #ddd;border-radius:10px;font-size:15px}
main{max-width:880px;margin:auto;padding:0 20px 32px}
.card{background:#fff;border:1px solid #eee;border-radius:12px;
padding:12px 14px;margin:10px 0}
.card a{color:#b33;text-decoration:none;font-weight:600}
.meta{color:#888;font-size:13px;margin-top:4px}
.score{float:right;font-weight:700;color:#c60}
</style></head><body>
<header><h1>🦙 羊毛空间</h1>
<div class="sub" id="sub">加载中…</div>
<input id="q" placeholder="搜索标题 / 来源（例如 VPS、额度、Claude）">
</header><main id="list"></main>
<script>
let items=[];
function render(){
  const q=document.getElementById('q').value.trim().toLowerCase();
  const list=document.getElementById('list'); list.textContent='';
  for(const it of items){
    if(q && !(it.title+' '+it.source).toLowerCase().includes(q)) continue;
    const card=document.createElement('div'); card.className='card';
    const sc=document.createElement('span'); sc.className='score';
    sc.textContent=it.score+' · '+it.grade; card.appendChild(sc);
    const a=document.createElement('a'); a.href=it.url; a.target='_blank';
    a.rel='noopener'; a.textContent=it.title; card.appendChild(a);
    const meta=document.createElement('div'); meta.className='meta';
    meta.textContent=it.source+(it.published?' · '+it.published:' · 时间未知');
    card.appendChild(meta); list.appendChild(card);
  }
  if(!list.children.length) list.textContent='没有符合的条目。';
}
fetch('/api/deals').then(r=>r.json()).then(d=>{
  items=d.items||[];
  document.getElementById('sub').textContent=
    items.length+' 条 · 更新于 '+new Date(d.updated*1000).toLocaleString();
  render();
}).catch(()=>{document.getElementById('sub').textContent='数据加载失败';});
document.getElementById('q').addEventListener('input',render);
</script></body></html>"""

class H(BaseHTTPRequestHandler):
    timeout = 30

    def _send(self, code, body, ctype):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self._send(200, INDEX_HTML.encode(), "text/html; charset=utf-8")
        elif path == "/api/deals":
            self._json(200, state)
        elif path == "/health":
            snapshot = state
            self._json(200, {"ok": True, "updated": snapshot["updated"],
                             "items": len(snapshot["items"]),
                             "model_analysis": bool(LLM_API_KEY and LLM_MODEL)})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path.split("?")[0] != "/api/analyze":
            self._json(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                raise ValueError
            if length > 8192:
                self._json(413, {"error": "request too large"})
                return
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError
        except TimeoutError:
            self._json(408, {"error": "request timeout"})
            return
        except (ValueError, RecursionError):
            self._json(400, {"error": "invalid request"})
            return
        title = payload.get("title")
        url = payload.get("url", "")
        if not isinstance(title, str) or not title.strip():
            self._json(400, {"error": "title required"})
            return
        if not isinstance(url, str):
            self._json(400, {"error": "invalid url"})
            return
        try:
            analysis = analyze_with_model(title.strip(), url)
        except ModelNotConfigured:
            self._json(503, {"error": "model analysis not configured"})
        except Exception as exc:
            print("model call failed", type(exc).__name__, flush=True)
            self._json(502, {"error": "model call failed"})
        else:
            self._json(200, {"analysis": analysis})

    def log_message(self, *a): pass

if __name__ == "__main__":
    load_state()
    threading.Thread(target=refresh, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
