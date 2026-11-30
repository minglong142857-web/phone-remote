#!/usr/bin/env python3
"""手机遥控台：通过 Tailscale 在手机上查看并继续 Devin / Codex / dsh 会话，或直接跑终端命令。"""
import glob, hashlib, hmac, ipaddress, json, os, re, secrets, shutil, signal, sqlite3, subprocess, threading, time, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import urlparse, parse_qs
try:
    from compression import zstd  # Python 3.14+ 自带，用来读 dsh 会话
except ImportError:
    zstd = None

H = Path.home()
APP = Path(__file__).resolve().parent
DATA = APP / 'data'
SHELL_DIR = DATA / 'shell'
TMP = DATA / 'tmp'
for d in (SHELL_DIR, TMP):
    d.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get('PORT', 8765))

def load_cfg():
    p = DATA / 'config.json'
    c = {}
    if p.exists():
        try:
            c = json.loads(p.read_text())
        except Exception:
            pass
    if not c.get('key'):
        c['key'] = secrets.token_urlsafe(16)
        p.write_text(json.dumps(c, ensure_ascii=False, indent=1))
    return c

CFG = load_cfg()
KEY = CFG['key']
RL = open(DATA / 'requests.log', 'a', buffering=1)

def log_req(ip, line):
    try:
        if RL.tell() > 2_000_000:
            RL.close()
            os.replace(DATA / 'requests.log', DATA / 'requests.log.1')
            globals()['RL'] = open(DATA / 'requests.log', 'a', buffering=1)
        RL.write(f'{time.strftime("%H:%M:%S")} {ip} {line}\n')
    except Exception:
        pass

def first_exec(*cands):
    for c in cands:
        p = c if os.path.isabs(c) else shutil.which(c)
        if p and os.access(p, os.X_OK):
            return p

DEVIN = first_exec('/Applications/Devin.app/Contents/Resources/app/extensions/windsurf/devin/bin/devin', 'devin')
CODEX = first_exec('/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex', 'codex')
DSH = first_exec('/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh', 'dsh')
DEVIN_DB = H / '.local/share/devin/cli/sessions.db'
CODEX_DIR = H / '.codex/sessions'
DSH_DIR = H / '.dsh/sessions'
ENV = dict(os.environ)
ENV['PATH'] = os.pathsep.join(['/opt/homebrew/bin', '/usr/local/bin', str(H / '.local/bin'), ENV.get('PATH', '/usr/bin:/bin:/usr/sbin:/sbin')])
ENV.pop('DSH_SESSION_ID', None)

BASE_NETS = ('127.0.0.0/8', '::1/128', '100.64.0.0/10', 'fd7a:115c:a1e0::/48')
LAN_NETS = ('192.168.0.0/16', '10.0.0.0/8', '172.16.0.0/12', 'fe80::/10')
def allowed_nets():
    nets = list(BASE_NETS)
    if CFG.get('allow_lan', True):
        nets += LAN_NETS
    return [ipaddress.ip_network(n) for n in nets]
LEADING_TAGS = re.compile(r'^\s*(?:<([A-Za-z_][\w\-]*)\b[^>]*>.*?</\1>\s*)+', re.S)

def clip(s, n):
    s = '' if s is None else str(s)
    return s if len(s) <= n else s[:n] + f'\n…（省略 {len(s) - n} 字）'

def as_text(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return '\n'.join(as_text(x) for x in c if not (isinstance(x, dict) and x.get('type') in ('reasoning', 'thinking', 'image')))
    if isinstance(c, dict):
        return c.get('text') or c.get('output') or c.get('content') and as_text(c['content']) or ''
    return ''

SYS_PREFIXES = ('# AGENTS.md', 'The following is the Codex', 'You are Codex', 'You are Devin', '<environment_context')
def clean_user(t):
    t = LEADING_TAGS.sub('', t or '').strip()
    if t.startswith('<') or any(t.startswith(x) for x in SYS_PREFIXES[1:]) or t.startswith('# AGENTS.md'):
        return ''
    return t

def brief_args(a):
    if isinstance(a, str):
        try:
            a = json.loads(a)
        except Exception:
            return clip(a, 800)
    if isinstance(a, dict):
        for k in ('command', 'cmd', 'file_path', 'path', 'query', 'url', 'pattern'):
            if k in a:
                return clip(a[k] if isinstance(a[k], str) else json.dumps(a[k], ensure_ascii=False), 800)
    return clip(json.dumps(a, ensure_ascii=False), 800)

class Msgs:
    def __init__(self):
        self.items, self.calls = [], {}
    def user(self, t, ts=None, imgs=0, mid=None):
        t = clean_user(t)
        if t or imgs:
            m = {'role': 'user', 'text': clip(t, 20000), 't': ts}
            if imgs:
                m['imgs'] = imgs
                m['mid'] = mid
            self.items.append(m)
    def bot(self, t, ts=None):
        t = (t or '').strip()
        if t:
            self.items.append({'role': 'assistant', 'text': clip(t, 30000), 't': ts})
    def call(self, cid, name, args, ts=None):
        m = {'role': 'tool', 'name': name or 'tool', 'args': brief_args(args), 'out': None, 't': ts}
        self.items.append(m)
        if cid:
            self.calls[cid] = m
    def result(self, cid, out):
        m = self.calls.get(cid)
        if m is not None:
            if m.get('role') == 'file' and m.get('optype') == 'read':
                m['content'] = clip(out, 8000)
            elif m.get('role') == 'note':
                pass
            else:
                m['out'] = clip(out, 6000)
        elif out:
            self.items.append({'role': 'tool', 'name': 'output', 'args': '', 'out': clip(out, 2500)})
    def cmd(self, cmd, output=None, exit_code=None, status=None, dur=None, cwd=None, ts=None, kind=None, path=None):
        self.items.append({'role': 'cmd', 'cmd': clip(cmd or '', 3000), 'out': clip(output, 6000) if output else None,
                           'exit': exit_code, 'status': status, 'dur': dur, 'cwd': cwd, 'kind': kind, 'path': path, 't': ts})
    def file(self, path, optype, content=None, ts=None, extra=None):
        self.items.append({'role': 'file', 'path': path, 'optype': optype, 'content': clip(content, 8000) if content else None, 'extra': extra, 't': ts})
    def mcp(self, server, tool, args=None, result=None, ts=None):
        self.items.append({'role': 'mcp', 'server': server, 'tool': tool, 'args': clip(json.dumps(args, ensure_ascii=False) if not isinstance(args, str) else args, 1500) if args else None,
                           'out': clip(result, 4000) if result else None, 't': ts})
    def think(self, ts=None):
        self.items.append({'role': 'think', 't': ts})
    def note(self, text, ts=None):
        self.items.append({'role': 'note', 'text': text, 't': ts})
    def done(self, limit=4000):
        return self.items[-limit:]

_cache = {}
def cached(key, stamp, fn):
    hit = _cache.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    val = fn()
    _cache[key] = (stamp, val)
    return val

# ---------- Devin ----------
def devin_con():
    return sqlite3.connect(f'file:{DEVIN_DB}?mode=ro', uri=True, timeout=5)

def devin_sessions():
    with devin_con() as con:
        rows = con.execute('select id,title,working_directory,last_activity_at,model from sessions where hidden=0 order by last_activity_at desc limit 80').fetchall()
    return [{'id': r[0], 'title': r[1] or r[0], 'cwd': r[2], 'updated': r[3], 'model': r[4]} for r in rows]

def devin_card(m, tc, ts):
    """把 devin 的工具调用映射成结构化卡片"""
    name = tc.get('name') or 'tool'
    args = tc.get('arguments') or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {'raw': args}
    cid = tc.get('id')
    if name in ('exec', 'shell'):
        item = {'role': 'cmd', 'cmd': clip(args.get('command') or '', 3000), 'out': None,
                'exit': None, 'status': None, 'dur': None, 'cwd': None, 'kind': None, 'path': None, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'get_output':
        # 后台输出轮询：结果合并进最近一张命令卡
        item = {'role': 'cmd', 'cmd': '', 'out': None, 'quiet': True, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'read':
        item = {'role': 'file', 'path': args.get('file_path'), 'optype': 'read', 'content': None, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'edit':
        item = {'role': 'file', 'path': args.get('file_path'), 'optype': 'edit',
                'content': None, 'extra': {'old': clip(args.get('old_string'), 3000), 'new': clip(args.get('new_string'), 3000)}, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'write':
        item = {'role': 'file', 'path': args.get('file_path'), 'optype': 'write', 'content': None, 't': ts,
                'extra': {'old': None, 'new': clip(args.get('content'), 3000)}}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'todo_write':
        todos = args.get('todos') or []
        done = sum(1 for x in todos if isinstance(x, dict) and x.get('status') == 'completed')
        cur = next((x.get('content') for x in todos if isinstance(x, dict) and x.get('status') == 'in_progress'), None)
        m.note(f'任务清单: {done}/{len(todos)} 完成' + (f'，正在做: {cur}' if cur else ''), ts)
        if cid:
            m.calls[cid] = m.items[-1] if m.items else None
    elif name in ('browser_tab', 'web_search', 'webfetch', 'code_search', 'mcp_call_tool'):
        srv = {'browser_tab': '浏览器', 'web_search': '网络搜索', 'webfetch': '网页', 'code_search': '代码搜索'}.get(name, 'mcp')
        item = {'role': 'mcp', 'server': srv, 'tool': name,
                'args': clip(json.dumps(args, ensure_ascii=False)[:800], 1500) if args else None, 'out': None, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name == 'run_subagent':
        task = args.get('task') or args.get('title') or ''
        item = {'role': 'mcp', 'server': '🤖 子代理', 'tool': clip(str(args.get('title') or ''), 60) or 'subagent',
                'args': clip(str(task), 1500), 'out': None, 't': ts}
        m.items.append(item)
        if cid:
            m.calls[cid] = item
    elif name in ('ask_user_question',):
        m.note('向你提问: ' + clip(str((args.get('questions') or [{}])[0].get('question') if isinstance(args.get('questions'), list) and args.get('questions') else args.get('question') or ''), 200), ts)
    else:
        m.call(cid, name, args, ts)

def devin_history(sid):
    with devin_con() as con:
        stamp = con.execute('select max(row_id), count(*) from message_nodes where session_id=?', (sid,)).fetchone()
        def build():
            rows = con.execute('select chat_message, created_at from message_nodes where session_id=? order by row_id desc limit 4000', (sid,)).fetchall()
            m, seen = Msgs(), set()
            for raw, ts in reversed(rows):
                try:
                    o = json.loads(raw)
                except Exception:
                    continue
                mid = o.get('message_id')
                if mid in seen:
                    continue
                seen.add(mid)
                role = o.get('role')
                if role == 'user':
                    m.user(as_text(o.get('content')), ts, len(o.get('images') or []), mid)
                elif role == 'assistant':
                    m.bot(as_text(o.get('content')), ts)
                    for tc in o.get('tool_calls') or []:
                        devin_card(m, tc, ts)
                elif role == 'tool':
                    m.result(o.get('tool_call_id'), as_text(o.get('content')))
            return m.done()
        return cached(('devin', sid), stamp, build)

def devin_meta(sid):
    with devin_con() as con:
        r = con.execute('select title, working_directory, last_activity_at, model from sessions where id=?', (sid,)).fetchone()
    return {'title': r[0] or sid, 'cwd': r[1], 'updated': r[2], 'model': r[3]} if r else None

# ---------- Codex ----------
def codex_files():
    fs = glob.glob(str(CODEX_DIR / '*/*/*/rollout-*.jsonl'))
    return sorted(fs, key=os.path.getmtime, reverse=True)

def codex_id(path):
    return Path(path).stem[-36:]

def codex_names():
    p = H / '.codex/session_index.jsonl'
    def build():
        out = {}
        for line in p.open(encoding='utf-8', errors='replace'):
            try:
                o = json.loads(line)
                out[o['id']] = o.get('thread_name')
            except Exception:
                pass
        return out
    return cached('codex_names', p.stat().st_mtime if p.exists() else 0, build) if p.exists() else {}

def codex_head(path):
    def build():
        cwd, title = '', ''
        with open(path, encoding='utf-8', errors='replace') as f:
            for i, line in enumerate(f):
                if i > 400:
                    break
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                p = o.get('payload') or {}
                if o.get('type') == 'session_meta':
                    cwd = p.get('cwd', '')
                elif o.get('type') == 'response_item' and p.get('type') == 'message' and p.get('role') == 'user':
                    title = clean_user(as_text(p.get('content')))
                    if title:
                        break
        return cwd, title
    return cached(('codex_head', path), os.path.getmtime(path) // 60, build)

def codex_sessions():
    names = codex_names()
    out = []
    for f in codex_files()[:80]:
        sid = codex_id(f)
        cwd, title = codex_head(f)
        out.append({'id': sid, 'title': clip(names.get(sid) or title or sid, 80), 'cwd': cwd, 'updated': os.path.getmtime(f)})
    return out

def codex_path(sid):
    hits = glob.glob(str(CODEX_DIR / f'*/*/*/rollout-*{sid}.jsonl'))
    return hits[0] if hits else None

def codex_history(sid):
    path = codex_path(sid)
    if not path:
        return []
    def build():
        m = Msgs()
        lines = open(path, encoding='utf-8', errors='replace').readlines()
        # 新版格式：event_msg 携带 item_completed（与原生界面渲染同源）
        has_new = any('"item_completed"' in l for l in lines[:2000])
        if has_new:
            for line in lines:
                if '"item_completed"' not in line:
                    continue
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                p = o.get('payload') or {}
                if o.get('type') != 'event_msg' or p.get('type') != 'item_completed':
                    continue
                it = p.get('item') or {}
                ts = (p.get('completed_at_ms') or 0) / 1000 or None
                t = it.get('type')
                if t == 'UserMessage':
                    txt = '\n'.join(c.get('text', '') for c in (it.get('content') or []) if isinstance(c, dict))
                    m.user(txt, ts)
                elif t == 'AgentMessage':
                    txt = '\n'.join(c.get('text', '') for c in (it.get('content') or []) if isinstance(c, dict))
                    phase = it.get('phase')
                    txt = (txt or '').strip()
                    if txt:
                        item = {'role': 'assistant', 'text': clip(txt, 30000), 't': ts}
                        if phase == 'final_answer':
                            item['final'] = True
                        m.items.append(item)
                elif t == 'CommandExecution':
                    cmdarr = it.get('command') or []
                    cmdstr = cmdarr[-1] if len(cmdarr) > 2 and cmdarr[1] in ('-lc', '-c') else ' '.join(str(x) for x in cmdarr)
                    pc = it.get('parsed_cmd') or []
                    kind = pc[0].get('type') if pc and isinstance(pc[0], dict) else None
                    pname = pc[0].get('name') if pc and isinstance(pc[0], dict) else None
                    dur = it.get('duration')
                    if isinstance(dur, dict):
                        dur = (dur.get('secs') or 0) + (dur.get('nanos') or 0) / 1e9
                    m.cmd(cmdstr, it.get('aggregated_output'), it.get('exit_code'), it.get('status'), dur, it.get('cwd'), ts, kind, pname)
                elif t == 'FileChange':
                    chs = it.get('changes') or {}
                    for fp, ch in list(chs.items())[:6]:
                        ctype = ch.get('type') if isinstance(ch, dict) else str(ch)
                        content = ch.get('content') if isinstance(ch, dict) else None
                        if content is None and isinstance(ch, dict):
                            content = ch.get('unified_diff') or ch.get('diff')
                        m.file(fp, ctype, content, ts)
                    if it.get('stderr'):
                        m.note('文件变更 stderr: ' + clip(str(it.get('stderr')), 300), ts)
                elif t == 'McpToolCall':
                    res = it.get('result') or {}
                    rtxt = ''
                    if isinstance(res, dict):
                        rtxt = '\n'.join(c.get('text', '') for c in (res.get('content') or []) if isinstance(c, dict))
                    m.mcp(it.get('server'), it.get('tool'), it.get('arguments'), rtxt or None, ts)
                elif t == 'Reasoning':
                    m.think(ts)
                elif t == 'ContextCompaction':
                    m.note('上下文已压缩整理', ts)
                elif t == 'Extension':
                    kind = it.get('kind', '')
                    if 'sleep' in str(kind):
                        m.note(f'等待 {(it.get("durationMs") or 0)//1000} 秒', ts)
                # FunctionCallOutput 等原始事件跳过（与上重复）
        else:
            # 旧版格式：response_item 流
            for line in lines:
                try:
                    o = json.loads(line)
                except Exception:
                    continue
                if o.get('type') != 'response_item':
                    continue
                p, ts = o.get('payload') or {}, o.get('timestamp')
                t = p.get('type')
                if t == 'message':
                    (m.user if p.get('role') == 'user' else m.bot if p.get('role') == 'assistant' else (lambda *a: None))(as_text(p.get('content')), ts)
                elif t in ('function_call', 'custom_tool_call', 'local_shell_call', 'web_search_call'):
                    m.call(p.get('call_id') or p.get('id'), p.get('name') or t, p.get('arguments') or p.get('input') or p.get('action'), ts)
                elif t.endswith('_output'):
                    out = p.get('output')
                    m.result(p.get('call_id'), out if isinstance(out, str) else as_text(out))
        return m.done()
    return cached(('codex', sid), os.path.getmtime(path), build)

# ---------- dsh ----------
def zread(path):
    if zstd is None:
        return ''
    b, out = Path(path).read_bytes(), []
    while b:
        d = zstd.ZstdDecompressor()
        try:
            out.append(d.decompress(b))
        except zstd.ZstdError:
            break
        if not d.eof:
            break
        b = d.unused_data
    return b''.join(out).decode('utf-8', errors='replace')

def dsh_files():
    return sorted(glob.glob(str(DSH_DIR / '*/*/session.v4.jsonl.zstd')), key=os.path.getmtime, reverse=True)

def dsh_events(path):
    def build():
        evs = []
        for line in zread(path).splitlines():
            try:
                evs.append(json.loads(line))
            except Exception:
                pass
        return evs
    return cached(('dsh_ev', path), os.path.getmtime(path), build)

def dsh_meta_of(path):
    def build():
        sid, cwd, title = Path(path).parent.name, '', ''
        for o in dsh_events(path):
            t = o.get('type')
            if t == 'session':
                sid, cwd = o.get('id', sid), o.get('cwd', '')
            elif t == 'session/title':
                title = (o.get('data') or {}).get('title') or title
            elif t == 'user/message' and not title and (o.get('data') or {}).get('source', {}).get('kind', 'user') == 'user':
                title = clean_user(as_text((o.get('data') or {}).get('content')))
        return {'id': sid, 'title': clip(title or sid, 80), 'cwd': cwd}
    return cached(('dsh_meta', path), os.path.getmtime(path), build)

def dsh_sessions():
    return [dict(dsh_meta_of(f), updated=os.path.getmtime(f)) for f in dsh_files()[:60]]

def dsh_path(sid):
    hits = glob.glob(str(DSH_DIR / f'*/{sid}/session.v4.jsonl.zstd'))
    return hits[0] if hits else None

def dsh_history(sid):
    path = dsh_path(sid)
    if not path:
        return []
    def build():
        m = Msgs()
        for o in dsh_events(path):
            t, d, ts = o.get('type'), o.get('data') or {}, o.get('time')
            if t == 'user/message' and (d.get('source') or {}).get('kind', 'user') == 'user':
                m.user(as_text(d.get('content')), ts)
            elif t == 'assistant/message':
                m.bot(as_text((d.get('message') or {}).get('content')), ts)
            elif t == 'tool/call':
                tc = {'id': d.get('callId'), 'name': d.get('name'), 'arguments': d.get('arguments')}
                nm = tc['name'] or ''
                if nm == 'compress':
                    m.note('上下文已压缩整理', ts)
                else:
                    # 映射到与 devin 一致的类型化卡片
                    alias = {'bash': 'exec', 'job_output': 'get_output'}.get(nm, nm)
                    tc['name'] = alias
                    devin_card(m, tc, ts)
            elif t == 'tool/result':
                msg = d.get('message') or {}
                m.result(msg.get('toolCallId'), as_text(msg.get('content')))
        return m.done()
    return cached(('dsh', sid), os.path.getmtime(path), build)

# ---------- 终端 ----------
SHELLS, SHELL_LOCK = {}, threading.Lock()

def shell_load(sid):
    with SHELL_LOCK:
        if sid not in SHELLS:
            p = SHELL_DIR / f'{sid}.json'
            if not p.exists():
                return None
            SHELLS[sid] = json.loads(p.read_text())
        return SHELLS[sid]

def shell_save(s):
    with SHELL_LOCK:
        (SHELL_DIR / f"{s['id']}.json").write_text(json.dumps(s, ensure_ascii=False))

def shell_sessions():
    out = []
    for p in sorted(SHELL_DIR.glob('*.json'), key=os.path.getmtime, reverse=True)[:60]:
        s = shell_load(p.stem)
        if s:
            out.append({'id': s['id'], 'title': s['title'], 'cwd': s['cwd'], 'updated': s.get('updated', p.stat().st_mtime)})
    return out

# ---------- 模型 ----------
MODEL_LINE = re.compile(r'^\s{2}(\S+)\s{2,}(.+?)(?:\s{2,}\[(.*)\])?\s*$')

def devin_models():
    def build():
        out = subprocess.run([DEVIN, 'models'], capture_output=True, text=True, env=ENV, timeout=60).stdout
        items, family = [], ''
        for line in out.splitlines():
            if line and not line.startswith(' '):
                family = line.split(' (')[0]
                continue
            m = MODEL_LINE.match(line)
            if m and not line.strip().startswith('aliases:'):
                items.append({'id': m[1], 'name': m[2].strip(), 'info': m[3] or '', 'group': family})
        return items
    return cached('devin_models', int(time.time() // 1800), build)

def codex_models():
    p = H / '.codex/models_cache.json'
    def build():
        d = json.loads(p.read_text())
        return [{'id': x.get('slug'), 'name': x.get('display_name') or x.get('slug'), 'info': clip(x.get('description') or '', 80), 'group': 'Codex'}
                for x in d.get('models', []) if x.get('visibility') == 'list']
    return cached('codex_models', p.stat().st_mtime, build) if p.exists() else []

MODELS = {'devin': devin_models, 'codex': codex_models}

def codex_model(path):
    def build():
        model = ''
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                if '"turn_context"' in line[:120]:
                    try:
                        model = json.loads(line)['payload'].get('model') or model
                    except Exception:
                        pass
        return model
    return cached(('codex_model', path), os.path.getmtime(path), build)

# ---------- 任务 ----------
JOBS, JOBS_LOCK = {}, threading.Lock()

class Job:
    def __init__(self, tool, sid, prompt, cmd, cwd, stdin=None, parse=None, cleanup=None, env=None):
        self.tool, self.sid, self.prompt, self.cwd = tool, sid, prompt, cwd
        self.lines, self.status, self.started, self.ended, self.code = [], 'running', time.time(), None, None
        self.parse, self.cleanup, self.sid_event = parse, cleanup, threading.Event()
        if sid:
            self.sid_event.set()
        self.proc = subprocess.Popen(cmd, cwd=cwd, env=env or ENV, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        if stdin is not None:
            self.proc.stdin.write(stdin.encode())
            self.proc.stdin.close()
        threading.Thread(target=self._pump, daemon=True).start()

    def add(self, line):
        self.lines.append(line)
        del self.lines[:-400]

    def _pump(self):
        for raw in self.proc.stdout:
            line = raw.decode('utf-8', errors='replace').rstrip('\n')
            try:
                out = self.parse(self, line) if self.parse else line
            except Exception:
                out = line
            if out:
                self.add(out)
        self.code = self.proc.wait()
        self.ended = time.time()
        if self.status == 'running':
            self.status = 'done' if self.code == 0 else 'error'
        self.sid_event.set()
        if self.cleanup:
            self.cleanup(self)

    def set_sid(self, sid):
        if sid and not self.sid:
            self.sid = sid
            with JOBS_LOCK:
                JOBS[(self.tool, sid)] = self
            self.sid_event.set()

    def view(self):
        return {'status': self.status, 'prompt': self.prompt, 'lines': self.lines[-60:], 'started': self.started, 'ended': self.ended, 'code': self.code}

def parse_codex(job, line):
    o = json.loads(line)
    t, it = o.get('type'), o.get('item') or {}
    if t == 'thread.started':
        job.set_sid(o.get('thread_id'))
        return '▶ 会话已开始'
    if t in ('item.started', 'item.completed'):
        k = it.get('type')
        if k == 'command_execution':
            return f"$ {it.get('command')}" if t == 'item.started' else f"  ↳ 退出码 {it.get('exit_code')}"
        if k == 'agent_message' and t == 'item.completed':
            return '💬 ' + clip(it.get('text'), 600)
        if k == 'error':
            return '⚠ ' + clip(it.get('message'), 300)
        if k == 'file_change' and t == 'item.completed':
            return '✎ ' + ', '.join(c.get('path', '') for c in it.get('changes') or [])
        if k in ('mcp_tool_call', 'web_search') and t == 'item.started':
            return f"⚙ {it.get('tool') or it.get('query') or k}"
        return None
    if t == 'turn.failed' or t == 'error':
        return '✖ ' + clip(json.dumps(o.get('error') or o.get('message'), ensure_ascii=False), 500)
    if t == 'turn.completed':
        return '✔ 本轮完成'
    return None

def parse_dsh(job, line):
    o = json.loads(line)
    t = o.get('type')
    if t == 'session':
        job.set_sid(o.get('sessionId'))
        return '▶ 会话已开始'
    if t == 'final':
        r = o.get('reason') or {}
        if r.get('kind') == 'error':
            return '✖ ' + clip((r.get('error') or {}).get('message'), 500)
        return '✔ 完成'
    if t == 'status':
        return None
    txt = o.get('text') or o.get('message')
    return clip(txt, 600) if txt else None

def parse_devin(job, line):
    if 'already open in another process' in line:
        job.locked = True
        return '✖ 这个会话正被 Devin Desktop 占用（锁定）。在 Desktop 里关掉它，或开启 daemon 模式后再从手机续聊。'
    return None if getattr(job, 'locked', False) else line

def watch_devin_new(job, cwd, since):
    for i in range(240):
        if job.sid or (job.status != 'running' and i > 6):
            break
        try:
            with devin_con() as con:
                r = con.execute('select id from sessions where working_directory=? and created_at>=? order by created_at desc limit 1', (cwd, int(since) - 1)).fetchone()
            if r:
                job.set_sid(r[0])
                return
        except Exception:
            pass
        time.sleep(0.5)
    job.sid_event.set()

def save_images(images):
    """base64 图片存到本地，返回路径列表"""
    if not images:
        return []
    up = DATA / 'uploads'
    up.mkdir(exist_ok=True)
    paths = []
    import base64
    for i, b64 in enumerate(images[:4]):
        try:
            if ',' in b64:
                b64 = b64.split(',', 1)[1]
            data = base64.b64decode(b64)
            fp = up / f'{uuid.uuid4().hex[:10]}-{i}.jpg'
            fp.write_bytes(data)
            paths.append(str(fp))
        except Exception:
            pass
    return paths

def start_job(tool, sid, cwd, text, model=None, images=None):
    if tool == 'devin':
        imgpaths = save_images(images)
        if imgpaths:
            text = text + '\n\n[附带的图片文件，请用 read 查看: ' + ', '.join(imgpaths) + ']'
        f = TMP / f'{uuid.uuid4().hex}.txt'
        f.write_text(text)
        cmd = [DEVIN, '-p', '--prompt-file', str(f), '--permission-mode', 'dangerous', '--respect-workspace-trust', 'false'] + (['-r', sid] if sid else []) + (['--model', model] if model else [])
        job = Job(tool, sid, text, cmd, cwd, parse=parse_devin, cleanup=lambda j: f.unlink(missing_ok=True))
        if not sid:
            threading.Thread(target=watch_devin_new, args=(job, cwd, job.started), daemon=True).start()
    elif tool == 'codex':
        imgpaths = save_images(images)
        base = [CODEX, 'exec'] + (['resume'] if sid else []) + ['--json', '--skip-git-repo-check', '--dangerously-bypass-approvals-and-sandbox'] + (['-m', model] if model else [])
        stdin_text = text
        if imgpaths:
            base += ['-i'] + imgpaths
        cmd = base + ([sid, '-'] if sid else ['-C', cwd, '-'])
        job = Job(tool, sid, text, cmd, cwd, stdin=stdin_text, parse=parse_codex)
    elif tool == 'dsh':
        cmd = [DSH, 'headless', '--json'] + (['--session-id', sid] if sid else []) + ['-']
        env = None
        if CFG.get('deepseek_api_key'):
            env = dict(ENV)
            env['DEEPSEEK_API_KEY'] = CFG['deepseek_api_key']
        job = Job(tool, sid, text, cmd, cwd, stdin=text, parse=parse_dsh, env=env)
    elif tool == 'shell':
        s = shell_load(sid) if sid else None
        if not s:
            sid = uuid.uuid4().hex[:12]
            s = {'id': sid, 'title': clip(text, 40), 'cwd': cwd, 'messages': []}
            SHELLS[sid] = s
        entry = {'role': 'tool', 'name': 'zsh', 'args': text, 'out': '', 't': time.time()}
        s['messages'].append({'role': 'user', 'text': text, 't': time.time()})
        s['messages'].append(entry)
        del s['messages'][:-300]
        s['updated'] = time.time()
        shell_save(s)
        def live(j, line):
            entry['out'] = clip((entry['out'] + line + '\n')[-60000:], 60000)
            return line
        def fin(j):
            entry['out'] = (entry['out'] or '') + f'\n[退出码 {j.code}]'
            s['updated'] = time.time()
            shell_save(s)
        job = Job(tool, sid, text, ['/bin/zsh', '-lc', text], s['cwd'], parse=live, cleanup=fin)
    else:
        raise ValueError('未知工具')
    with JOBS_LOCK:
        if job.sid:
            JOBS[(tool, job.sid)] = job
    return job

def history(tool, sid):
    if tool == 'devin':
        return devin_meta(sid), devin_history(sid)
    if tool == 'codex':
        p = codex_path(sid)
        cwd, title = codex_head(p) if p else ('', '')
        return ({'title': codex_names().get(sid) or title or sid, 'cwd': cwd, 'updated': os.path.getmtime(p), 'model': codex_model(p)} if p else None), codex_history(sid)
    if tool == 'dsh':
        p = dsh_path(sid)
        return (dict(dsh_meta_of(p), updated=os.path.getmtime(p)) if p else None), dsh_history(sid)
    if tool == 'shell':
        s = shell_load(sid)
        return ({'title': s['title'], 'cwd': s['cwd'], 'updated': s.get('updated')} if s else None), (s['messages'] if s else [])
    raise ValueError('未知工具')

def ts_key(t):
    if isinstance(t, str):
        try:
            from datetime import datetime
            return datetime.fromisoformat(t.replace('Z', '+00:00')).timestamp()
        except Exception:
            return 0
    if t is None:
        return 0
    return t / 1000 if t > 1e12 else t

LISTERS = {'devin': devin_sessions, 'codex': codex_sessions, 'dsh': dsh_sessions, 'shell': shell_sessions}
TOOLS_OK = {'devin': bool(DEVIN), 'codex': bool(CODEX), 'dsh': bool(DSH and zstd), 'shell': True}

def running_job(tool, sid):
    j = JOBS.get((tool, sid))
    return j if j and j.status == 'running' else None

class Handler(BaseHTTPRequestHandler):
    server_version = 'PhoneRemote/1'

    def log_message(self, fmt, *args):
        pass

    def key_ok(self):
        q = parse_qs(urlparse(self.path).query)
        k = self.headers.get('X-Key') or (q.get('key') or [''])[0]
        return hmac.compare_digest(k, KEY)

    def allowed(self):
        ip = ipaddress.ip_address(self.client_address[0])
        if getattr(ip, 'ipv4_mapped', None):
            ip = ip.ipv4_mapped
        host = (self.headers.get('Host') or '').rsplit(':', 1)[0].strip('[]').lower()
        extra = CFG.get('extra_hosts') or []
        host_ok = (host in ('localhost',) or host.endswith('.ts.net') or host.endswith('.trycloudflare.com')
               or any(host.endswith(h) for h in extra)
               or re.fullmatch(r'[\d.]+|[0-9a-f:]+', host or 'x'))
        return any(ip in n for n in allowed_nets()) and host_ok

    def send_response(self, code, message=None):
        super().send_response(code, message)
        line = re.sub(r'key=[^&\s]+', 'key=…', urlparse(self.path).path + (('?' + urlparse(self.path).query) if urlparse(self.path).query else ''))
        ip = self.headers.get('CF-Connecting-IP') or self.client_address[0]
        log_req(ip, f'{self.command} {line} {code}')

    def send(self, code, body, ctype='application/json; charset=utf-8'):
        if not isinstance(body, (bytes, bytearray)):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        path = urlparse(self.path).path
        if not self.allowed() or (path not in ('/icon.svg', '/manifest.json') and not self.key_ok()):
            return self.send(403, {'error': 'forbidden'})
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path in ('/', '/index.html'):
                return self.send(200, (APP / 'index.html').read_bytes(), 'text/html; charset=utf-8')
            if u.path == '/manifest.json':
                return self.send(200, (APP / 'manifest.json').read_bytes(), 'application/manifest+json')
            if u.path == '/icon.svg':
                return self.send(200, (APP / 'icon.svg').read_bytes(), 'image/svg+xml')
            if u.path == '/api/img':
                sid = q.get('id', ''); mid = q.get('mid', '')
                idx = int(q.get('i', '0') or 0)
                with devin_con() as con:
                    rows = con.execute('select chat_message from message_nodes where session_id=? order by row_id desc limit 2000', (sid,)).fetchall()
                data = None
                for raw, in rows:
                    try:
                        o = json.loads(raw)
                    except Exception:
                        continue
                    if o.get('message_id') == mid and o.get('images') and idx < len(o['images']):
                        import base64
                        data = base64.b64decode(o['images'][idx].get('base64_data') or '')
                        break
                if data:
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/png')
                    self.send_header('Cache-Control', 'max-age=3600')
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                else:
                    self.send_error(404)
                return
            if u.path == '/api/tools':
                t = dict(TOOLS_OK)
                t['dsh_key_set'] = bool(CFG.get('deepseek_api_key'))
                return self.send(200, t)
            if u.path == '/api/models':
                fn = MODELS.get(q.get('tool'))
                return self.send(200, {'items': fn() if fn else []})
            if u.path == '/api/sessions':
                tool = q.get('tool', 'devin')
                items = LISTERS[tool]()
                now = time.time()
                for it in items:
                    it['running'] = bool(running_job(tool, it['id']))
                    it['active'] = it['running'] or now - (it.get('updated') or 0) < 45
                    # 活跃会话附带最近动作摘要（列表页直接监控）
                    if tool != 'shell' and now - (it.get('updated') or 0) < 600:
                        try:
                            _, msgs = history(tool, it['id'])
                            for x in reversed(msgs[-30:]):
                                if x['role'] == 'cmd' and x.get('cmd'):
                                    it['lastact'] = '› ' + (x['cmd'].split('\n')[0])[:90]
                                    break
                                if x['role'] == 'assistant' and x.get('text'):
                                    it['lastact'] = '💬 ' + x['text'].split('\n')[0][:90]
                                    break
                                if x['role'] == 'file' and x.get('path'):
                                    it['lastact'] = '📄 ' + (x.get('path') or '').split('/')[-1]
                                    break
                        except Exception:
                            pass
                return self.send(200, {'items': items})
            if u.path == '/api/history':
                tool, sid = q['tool'], q['id']
                meta, msgs = history(tool, sid)
                if meta is None:
                    return self.send(404, {'error': '找不到会话'})
                j = JOBS.get((tool, sid))
                sig = hashlib.md5(json.dumps(msgs, ensure_ascii=False).encode()).hexdigest()[:16] if msgs else 'empty'
                body = {'meta': meta, 'sig': sig, 'job': j.view() if j else None, 'total': len(msgs),
                        'active': bool(running_job(tool, sid)) or time.time() - (meta.get('updated') or 0) < 45}
                if q.get('sig') != sig or 'before' in q:
                    PAGE = 120
                    before = q.get('before')
                    if before and before.startswith('i'):
                        # 索引分页（稳定，不受同时间戳影响）
                        idx = int(before[1:])
                        start = max(0, idx - PAGE)
                        page = msgs[start:idx]
                        has_more = start > 0
                    else:
                        page = msgs[-PAGE:]
                        has_more = len(msgs) > len(page)
                    body['messages'] = page
                    body['has_more'] = has_more
                    if page:
                        base = len(msgs) - len(page) if not (before and before.startswith('i')) else start
                        body['first_t'] = 'i' + str(base)
                return self.send(200, body)
            if u.path == '/api/findjob':
                tool, prompt = q.get('tool', ''), q.get('prompt', '')
                for (jt, jsid), j in JOBS.items():
                    if jt == tool and j.sid and j.prompt == prompt:
                        return self.send(200, {'id': jsid})
                for (jt, jsid), j in JOBS.items():
                    if jt == tool and not j.sid and j.prompt == prompt and j.status == 'running':
                        return self.send(200, {'id': None})
                return self.send(404, {'error': 'not found'})
            if u.path == '/api/cwds':
                seen = []
                for tool in ('devin', 'codex', 'dsh', 'shell'):
                    try:
                        for it in LISTERS[tool]()[:30]:
                            if it.get('cwd') and it['cwd'] not in seen:
                                seen.append(it['cwd'])
                    except Exception:
                        pass
                return self.send(200, {'items': seen[:40], 'home': str(H)})
            return self.send(404, {'error': 'not found'})
        except Exception as e:
            return self.send(500, {'error': f'{type(e).__name__}: {e}'})

    def do_POST(self):
        if not self.allowed() or not self.key_ok() or self.headers.get('X-Remote') != '1':
            return self.send(403, {'error': 'forbidden'})
        try:
            data = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')
            u = urlparse(self.path).path
            tool, sid = data.get('tool'), data.get('id') or None
            if u == '/api/dshkey':
                k = (data.get('key') or '').strip()
                if not k:
                    return self.send(400, {'error': 'key 为空'})
                if not k.startswith('sk-'):
                    return self.send(400, {'error': '格式不对，DeepSeek key 以 sk- 开头'})
                CFG['deepseek_api_key'] = k
                cfgp = DATA / 'config.json'
                disk = {}
                if cfgp.exists():
                    try: disk = json.loads(cfgp.read_text())
                    except Exception: pass
                disk['deepseek_api_key'] = k
                cfgp.write_text(json.dumps(disk, ensure_ascii=False, indent=1))
                return self.send(200, {'ok': True})
            if not TOOLS_OK.get(tool):
                return self.send(400, {'error': f'{tool} 不可用'})
            if u == '/api/send':
                text = (data.get('text') or '').strip()
                imgs = data.get('images') or []
                if not text and not imgs:
                    return self.send(400, {'error': '内容为空'})
                if not text:
                    text = '请看这张图片'
                if sid and tool != 'shell' and running_job(tool, sid):
                    return self.send(409, {'error': '这个会话还在运行，等它结束或先停止'})
                if sid:
                    meta, _ = history(tool, sid)
                    if meta is None:
                        return self.send(404, {'error': '找不到会话'})
                    cwd = meta.get('cwd') or str(H)
                else:
                    cwd = os.path.expanduser(data.get('cwd') or str(H))
                cwd = os.path.realpath(cwd)
                if not os.path.isdir(cwd):
                    return self.send(400, {'error': f'目录不存在：{cwd}'})
                model = (data.get('model') or '').strip() or None
                if model and not re.fullmatch(r'[\w.\-:/]+', model):
                    return self.send(400, {'error': '模型名不合法'})
                job = start_job(tool, sid, cwd, text, model if tool in MODELS else None, images=imgs)
                if job.sid:
                    return self.send(200, {'id': job.sid, 'pending': False})
                return self.send(200, {'id': None, 'pending': True})
            if u == '/api/stop':
                j = running_job(tool, sid)
                if not j:
                    return self.send(200, {'ok': True, 'note': '没有由手机启动的运行任务'})
                j.status = 'stopped'
                try:
                    os.killpg(j.proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                return self.send(200, {'ok': True})
            return self.send(404, {'error': 'not found'})
        except Exception as e:
            return self.send(500, {'error': f'{type(e).__name__}: {e}'})

def lan_ip():
    import socket, subprocess
    # macOS 直接问接口（VPN/Clash 会污染默认路由，socket 法不可靠）
    for iface in ('en0', 'en1'):
        try:
            r = subprocess.run(['ipconfig', 'getifaddr', iface], capture_output=True, text=True, timeout=3)
            ip = r.stdout.strip()
            if ip.startswith(('192.168.', '10.', '172.')):
                return ip
        except Exception:
            pass
    try:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.connect(('192.0.2.1', 80))
        ip = sk.getsockname()[0]
        sk.close()
        return ip if ip.startswith(('192.168.', '10.', '172.')) else None
    except Exception:
        return None

def watch_tunnel_link():
    logs = [H / 'Library/Logs/phoneremote-tunnel-err.log', H / 'Library/Logs/phoneremote-tunnel.log', DATA / 'cf.log']
    pat = re.compile(r'https://[a-z0-9-]+\.trycloudflare\.com')
    cur = ['']
    def scan():
        # 每个日志文件只取各自最新 URL，按文件修改时间选最新的一份，避免历史日志互相覆盖
        cands = []
        for lf in logs:
            try:
                urls = pat.findall(lf.read_text(errors='replace'))
                if urls:
                    cands.append((lf.stat().st_mtime, urls[-1]))
            except Exception:
                pass
        if not cands:
            return
        newest = max(cands)[1]
        if newest == cur[0]:
            return
        cur[0] = newest
        fixed = CFG.get('fixed_url', '')
        lines = []
        if fixed:
            lines.append(f'固定地址（推荐收藏这个）: {fixed}/?key={KEY}')
        lan = lan_ip()
        if lan:
            lines.append(f'同一Wi-Fi直连: http://{lan}:{PORT}/?key={KEY}')
        lines.append(f'备用地址（Cloudflare，每次重启会变）: {newest}/?key={KEY}')
        try:
            (DATA / '手机链接.txt').write_text('\n'.join(lines) + '\n')
        except Exception:
            pass
    while True:
        scan()
        time.sleep(20)

if __name__ == '__main__':
    threading.Thread(target=watch_tunnel_link, daemon=True).start()
    srv = ThreadingHTTPServer(('0.0.0.0', PORT), Handler)
    srv.daemon_threads = True
    print(f'手机遥控台已启动：http://127.0.0.1:{PORT}', flush=True)
    try:
        lan = lan_ip()
        if lan:
            print(f'同一Wi-Fi直连: http://{lan}:{PORT}/?key={KEY}', flush=True)
    except Exception:
        pass
    print(f'devin={DEVIN}\ncodex={CODEX}\ndsh={DSH}', flush=True)
    srv.serve_forever()
