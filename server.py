#!/usr/bin/env python3
"""Claude Token Usage Dashboard — python3 server.py → http://localhost:8765"""

import json, os, glob
from http.server import HTTPServer, BaseHTTPRequestHandler
from datetime import datetime
import webbrowser, threading

CLAUDE_DIR = os.path.expanduser("~/.claude/projects")
PORT = 8765

# Per-1M token pricing (USD) — anthropic.com/pricing
PRICING_TABLE = [
    ("claude-opus-4",     dict(inp=15.00, out=75.00, cw=18.75, cr=1.50)),
    ("claude-sonnet-4",   dict(inp=3.00,  out=15.00, cw=3.75,  cr=0.30)),
    ("claude-haiku-4",    dict(inp=0.80,  out=4.00,  cw=1.00,  cr=0.08)),
    ("claude-3-5-sonnet", dict(inp=3.00,  out=15.00, cw=3.75,  cr=0.30)),
    ("claude-3-5-haiku",  dict(inp=0.80,  out=4.00,  cw=1.00,  cr=0.08)),
    ("claude-3-opus",     dict(inp=15.00, out=75.00, cw=18.75, cr=1.50)),
    ("claude-3-haiku",    dict(inp=0.25,  out=1.25,  cw=0.30,  cr=0.03)),
    ("claude-3-sonnet",   dict(inp=3.00,  out=15.00, cw=3.75,  cr=0.30)),
]
_DP = dict(inp=3.00, out=15.00, cw=3.75, cr=0.30)  # default fallback = sonnet rates


def _pricing(model):
    m = (model or "").lower()
    for pat, p in PRICING_TABLE:
        if pat in m:
            return p, True
    return _DP, False


def _cost(inp, out, cc, cr, model):
    p, exact = _pricing(model)
    return (inp * p["inp"] + out * p["out"] + cc * p["cw"] + cr * p["cr"]) / 1_000_000, exact


def _display(cwd):
    if not cwd:
        return "unknown"
    parts = [x for x in cwd.strip("/").split("/") if x]
    return "/".join(parts[-3:]) if len(parts) >= 3 else cwd


def _text(msg):
    c = msg.get("content", "")
    if isinstance(c, str):
        return c.strip() or None
    if isinstance(c, list):
        for b in c:
            if isinstance(b, dict) and b.get("type") == "text":
                t = b.get("text", "").strip()
                if t:
                    return t
    return None


def collect_usage():
    projects = {}

    for pdir in sorted(glob.glob(os.path.join(CLAUDE_DIR, "*"))):
        if not os.path.isdir(pdir):
            continue
        key = os.path.basename(pdir)
        sfiles = [f for f in glob.glob(os.path.join(pdir, "*.jsonl")) if os.path.isfile(f)]
        if not sfiles:
            continue

        sessions = {}

        for sf in sorted(sfiles):
            sid = os.path.basename(sf).replace(".jsonl", "")
            s = dict(
                session_id=sid,
                input_tokens=0, output_tokens=0,
                cache_creation_tokens=0, cache_read_tokens=0,
                cost=0.0, cost_exact=True, turns=0,
                models=set(), cwd=None,
                first_ts=None, last_ts=None, first_message=None,
            )
            user_msgs = {}   # uuid -> {text, ts}
            asst_by_p = {}   # parentUuid -> [turn_dict]

            try:
                with open(sf, encoding="utf-8") as f:
                    for raw in f:
                        raw = raw.strip()
                        if not raw:
                            continue
                        try:
                            e = json.loads(raw)
                        except Exception:
                            continue

                        if e.get("cwd") and not s["cwd"]:
                            s["cwd"] = e["cwd"]

                        ts_raw = e.get("timestamp")
                        ts = None
                        if ts_raw:
                            try:
                                ts = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                                if not s["first_ts"] or ts < s["first_ts"]:
                                    s["first_ts"] = ts
                                if not s["last_ts"] or ts > s["last_ts"]:
                                    s["last_ts"] = ts
                            except Exception:
                                pass

                        etype = e.get("type")

                        if etype == "user":
                            msg = e.get("message", {})
                            if msg.get("role") == "user":
                                uuid = e.get("uuid")
                                text = _text(msg)
                                if text and uuid:
                                    user_msgs[uuid] = {"text": text[:120], "ts": ts_raw}
                                    if not s["first_message"]:
                                        s["first_message"] = text[:80]

                        elif etype == "assistant":
                            msg   = e.get("message", {})
                            usage = msg.get("usage") or {}
                            if not usage:
                                continue
                            model  = msg.get("model", "")
                            parent = e.get("parentUuid")
                            inp = usage.get("input_tokens", 0)
                            out = usage.get("output_tokens", 0)
                            cc  = usage.get("cache_creation_input_tokens", 0)
                            cr  = usage.get("cache_read_input_tokens", 0)
                            s["input_tokens"]          += inp
                            s["output_tokens"]         += out
                            s["cache_creation_tokens"] += cc
                            s["cache_read_tokens"]     += cr
                            s["turns"]                 += 1
                            if model:
                                s["models"].add(model)
                            tc, exact = _cost(inp, out, cc, cr, model)
                            s["cost"] += tc
                            if not exact:
                                s["cost_exact"] = False
                            if parent:
                                asst_by_p.setdefault(parent, []).append(
                                    dict(inp=inp, out=out, cc=cc, cr=cr,
                                         cost=tc, exact=exact, model=model, ts=ts_raw)
                                )
            except Exception:
                continue

            total = (s["input_tokens"] + s["output_tokens"]
                     + s["cache_creation_tokens"] + s["cache_read_tokens"])
            if total == 0:
                continue

            # Build last-5 prompts (most recent first)
            prompts = []
            for uuid, um in user_msgs.items():
                if uuid not in asst_by_p:
                    continue
                turns = asst_by_p[uuid]
                prompts.append(dict(
                    text=um["text"],
                    ts=um["ts"],
                    input_tokens=          sum(t["inp"]  for t in turns),
                    output_tokens=         sum(t["out"]  for t in turns),
                    cache_creation_tokens= sum(t["cc"]   for t in turns),
                    cache_read_tokens=     sum(t["cr"]   for t in turns),
                    total_tokens=          sum(t["inp"] + t["out"] + t["cc"] + t["cr"] for t in turns),
                    cost=                  sum(t["cost"] for t in turns),
                    cost_exact=            all(t["exact"] for t in turns),
                    models=                list({t["model"] for t in turns if t["model"]}),
                ))
            prompts.sort(key=lambda x: x["ts"] or "", reverse=True)

            s["models"]       = list(s["models"])
            s["total_tokens"] = total
            s["first_ts"]     = s["first_ts"].isoformat() if s["first_ts"] else None
            s["last_ts"]      = s["last_ts"].isoformat()  if s["last_ts"]  else None
            s["last_prompts"] = prompts[:5]
            sessions[sid] = s

        if not sessions:
            continue

        cwd = next((s["cwd"] for s in sessions.values() if s["cwd"]), None)
        projects[key] = dict(
            display_name=          _display(cwd),
            cwd=                   cwd or "",
            input_tokens=          sum(s["input_tokens"]          for s in sessions.values()),
            output_tokens=         sum(s["output_tokens"]         for s in sessions.values()),
            cache_creation_tokens= sum(s["cache_creation_tokens"] for s in sessions.values()),
            cache_read_tokens=     sum(s["cache_read_tokens"]     for s in sessions.values()),
            total_tokens=          sum(s["total_tokens"]          for s in sessions.values()),
            cost=                  sum(s["cost"]                  for s in sessions.values()),
            cost_exact=            all(s["cost_exact"]            for s in sessions.values()),
            turns=                 sum(s["turns"]                 for s in sessions.values()),
            session_count=         len(sessions),
            sessions=sessions,
        )

    projects = dict(sorted(projects.items(), key=lambda x: x[1]["total_tokens"], reverse=True))
    return dict(projects=projects, generated_at=datetime.now().isoformat())


# ─────────────────────────────────────────────────────────────────────────────
HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Claude Token Dashboard</title>
<style>
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #0d1117; color: #e6edf3; min-height: 100vh; font-size: 14px; }

/* ── Header ── */
header { background: #161b22; border-bottom: 1px solid #30363d; padding: 14px 24px; display: flex; align-items: center; justify-content: space-between; position: sticky; top: 0; z-index: 100; }
.hdr-left h1 { font-size: 17px; font-weight: 600; display: flex; align-items: center; gap: 8px; }
.hdr-left h1 .logo { color: #f78166; }
.hdr-meta { font-size: 11px; color: #8b949e; margin-top: 3px; }
.refresh-btn { background: #238636; color: #fff; border: none; padding: 8px 18px; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 500; display: flex; align-items: center; gap: 6px; transition: background .15s; }
.refresh-btn:hover  { background: #2ea043; }
.refresh-btn:disabled { background: #444; cursor: not-allowed; opacity: .7; }
.auto-refresh { display: flex; align-items: center; gap: 8px; }
.auto-refresh label { font-size: 12px; color: #8b949e; white-space: nowrap; }
.auto-refresh select { background: #21262d; color: #e6edf3; border: 1px solid #30363d; border-radius: 6px; padding: 7px 10px; font-size: 12px; cursor: pointer; }
.auto-refresh select:focus { outline: none; border-color: #58a6ff; }
.countdown { font-size: 11px; color: #8b949e; min-width: 52px; text-align: right; }
.hdr-right { display: flex; align-items: center; gap: 12px; }

/* ── Layout ── */
main { padding: 24px; max-width: 1500px; margin: 0 auto; }

/* ── Cards ── */
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: 12px; margin-bottom: 8px; }
.card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 14px 16px; }
.card-label { font-size: 10px; color: #8b949e; text-transform: uppercase; letter-spacing: .6px; margin-bottom: 6px; }
.card-value { font-size: 24px; font-weight: 700; line-height: 1; }
.card-sub   { font-size: 11px; color: #8b949e; margin-top: 5px; }
.card-delta { display: inline-flex; align-items: center; gap: 3px; background: rgba(63,185,80,.1); border: 1px solid rgba(63,185,80,.25); color: #3fb950; padding: 2px 8px; border-radius: 20px; font-size: 10px; margin-top: 5px; }
.card-delta.neg { background: rgba(247,129,102,.1); border-color: rgba(247,129,102,.25); color: #f78166; }

/* ── Colors ── */
.c-gold   { color: #e3b341; }
.c-blue   { color: #58a6ff; }
.c-green  { color: #3fb950; }
.c-orange { color: #d29922; }
.c-purple { color: #bc8cff; }
.c-teal   { color: #39d353; }
.c-red    { color: #f78166; }
.muted    { color: #8b949e; }

/* ── Pricing note ── */
.pricing-note { font-size: 11px; color: #6e7681; margin: 10px 0 22px; }

/* ── Section header ── */
.sec-hdr { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.sec-hdr h2 { font-size: 15px; font-weight: 600; }
.badge { background: #21262d; border: 1px solid #30363d; border-radius: 20px; padding: 2px 9px; font-size: 11px; color: #8b949e; }
.sec-hint { font-size: 11px; color: #8b949e; }

/* ── Table ── */
.tbl-wrap { background: #161b22; border: 1px solid #30363d; border-radius: 8px; overflow: hidden; margin-bottom: 26px; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; white-space: nowrap; }
th { background: #21262d; padding: 10px 14px; text-align: left; font-size: 11px; font-weight: 500; color: #8b949e; text-transform: uppercase; letter-spacing: .5px; }
td { padding: 10px 14px; border-top: 1px solid #21262d; vertical-align: middle; }
tbody tr.proj-row { cursor: pointer; }
tbody tr.proj-row:hover td { background: #1c2128; }

/* ── Project name cell ── */
.proj-name { font-weight: 500; color: #58a6ff; display: flex; align-items: center; gap: 6px; }
.proj-path { font-size: 10px; color: #8b949e; margin-top: 2px; white-space: normal; max-width: 300px; }

/* ── Token mini-bars ── */
.bars { display: flex; flex-direction: column; gap: 3px; min-width: 90px; margin-top: 5px; }
.bar  { height: 5px; background: #21262d; border-radius: 3px; overflow: hidden; }
.bar-fill { height: 100%; border-radius: 3px; }
.bf-blue   { background: #58a6ff; }
.bf-green  { background: #3fb950; }
.bf-orange { background: #d29922; }
.bf-purple { background: #bc8cff; }

/* ── Chevron ── */
.chev { font-size: 10px; color: #8b949e; transition: transform .2s; display: inline-block; }
.chev.open { transform: rotate(90deg); }

/* ── Buttons ── */
.btn-arch, .btn-rest {
  border: 1px solid #30363d; background: transparent;
  padding: 3px 10px; border-radius: 4px; cursor: pointer;
  font-size: 11px; color: #8b949e; transition: all .15s; white-space: nowrap;
}
.btn-arch:hover { border-color: #d29922; color: #d29922; background: rgba(210,153,34,.08); }
.btn-rest:hover { border-color: #3fb950; color: #3fb950; background: rgba(63,185,80,.08); }

/* ── Expand panel (sessions) ── */
.exp-row td { padding: 0 !important; border-top: none !important; }
.exp-panel { display: none; background: #0d1117; border-top: 1px solid #30363d; }
.exp-panel.open { display: block; }
.exp-inner { padding: 14px 20px; }
.exp-label { font-size: 11px; color: #8b949e; margin-bottom: 10px; }

/* ── Session cards ── */
.sess-card { background: #161b22; border: 1px solid #30363d; border-radius: 6px; margin-bottom: 8px; overflow: hidden; }
.sess-hdr  { padding: 10px 14px; cursor: pointer; display: grid; grid-template-columns: 1fr auto; gap: 14px; align-items: start; }
.sess-hdr:hover { background: #1c2128; }
.sess-msg  { font-size: 13px; color: #e6edf3; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 520px; }
.sess-meta { font-size: 11px; color: #8b949e; margin-top: 3px; display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.sess-right  { text-align: right; white-space: nowrap; }
.sess-cost   { font-size: 15px; font-weight: 600; color: #e3b341; }
.sess-tokens { font-size: 11px; color: #8b949e; margin-top: 2px; }
.model-pill  { background: #1f2d3d; border: 1px solid #1f6feb; color: #58a6ff; padding: 1px 6px; border-radius: 20px; font-size: 10px; }

/* ── Prompts panel ── */
.prompts-panel { display: none; border-top: 1px solid #30363d; }
.prompts-panel.open { display: block; }
.prompts-lbl { font-size: 11px; color: #8b949e; padding: 7px 14px; background: #0a0e13; text-transform: uppercase; letter-spacing: .5px; }
.prompt-row  { padding: 8px 14px; border-top: 1px solid #21262d; display: grid; grid-template-columns: 1fr auto; gap: 14px; align-items: start; }
.prompt-row:hover { background: #1c2128; }
.prompt-text { font-size: 12px; color: #e6edf3; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 500px; }
.prompt-meta { font-size: 10px; color: #8b949e; margin-top: 2px; display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.prompt-right  { text-align: right; white-space: nowrap; }
.prompt-cost   { font-size: 13px; font-weight: 500; color: #e3b341; }
.prompt-tokens { font-size: 10px; color: #8b949e; margin-top: 1px; }

/* ── Archived drawer ── */
.arch-section { margin-bottom: 28px; }
.arch-hdr { display: flex; align-items: center; gap: 10px; padding: 11px 16px; background: #161b22; border: 1px solid #30363d; border-radius: 8px; cursor: pointer; transition: background .15s; user-select: none; }
.arch-hdr:hover  { background: #1c2128; }
.arch-hdr.open   { border-radius: 8px 8px 0 0; }
.arch-hdr h2     { font-size: 14px; font-weight: 600; color: #8b949e; }
.arch-excl       { font-size: 11px; color: #6e7681; margin-left: auto; }
.arch-body       { background: #161b22; border: 1px solid #30363d; border-top: none; border-radius: 0 0 8px 8px; overflow: hidden; }
.arch-body td    { color: #8b949e; }
.arch-body .proj-name { color: #6e7681; }
.arch-body .proj-path { color: #4d5563; }

/* ── Misc ── */
.empty { text-align: center; padding: 36px; color: #8b949e; font-size: 13px; }
.num   { font-variant-numeric: tabular-nums; }
.approx { color: #8b949e; }
.spinner { display: inline-block; width: 12px; height: 12px; border: 2px solid rgba(255,255,255,.2); border-top-color: #fff; border-radius: 50%; animation: spin .6s linear infinite; }
@keyframes spin { to { transform: rotate(360deg); } }
</style>
</head>
<body>

<header>
  <div class="hdr-left">
    <h1><span class="logo">◆</span> Claude Token Dashboard</h1>
    <div class="hdr-meta" id="hdr-meta">Loading…</div>
  </div>
  <div class="hdr-right">
    <div class="auto-refresh">
      <label for="auto-interval">Auto-refresh:</label>
      <select id="auto-interval" onchange="setAutoRefresh(this.value)">
        <option value="0">Off</option>
        <option value="30">30s</option>
        <option value="60" selected>1m</option>
        <option value="300">5m</option>
        <option value="600">10m</option>
      </select>
      <span class="countdown" id="countdown"></span>
    </div>
    <button class="refresh-btn" id="refresh-btn" onclick="loadData()">
      <span id="btn-icon">↻</span> Refresh
    </button>
  </div>
</header>

<main>

  <!-- Summary cards -->
  <div class="cards">
    <div class="card">
      <div class="card-label">Total Cost (active)</div>
      <div class="card-value c-gold" id="c-cost">—</div>
      <div id="c-cost-delta"></div>
      <div class="card-sub" id="c-cost-sub">—</div>
    </div>
    <div class="card">
      <div class="card-label">Total Tokens</div>
      <div class="card-value c-blue" id="c-tokens">—</div>
      <div id="c-tokens-delta"></div>
      <div class="card-sub" id="c-tokens-sub">—</div>
    </div>
    <div class="card">
      <div class="card-label">Input Tokens</div>
      <div class="card-value c-green" id="c-input">—</div>
      <div class="card-sub">direct input</div>
    </div>
    <div class="card">
      <div class="card-label">Output Tokens</div>
      <div class="card-value c-purple" id="c-output">—</div>
      <div class="card-sub">generated</div>
    </div>
    <div class="card">
      <div class="card-label">Cache Created</div>
      <div class="card-value c-orange" id="c-cwrite">—</div>
      <div class="card-sub">cache writes</div>
    </div>
    <div class="card">
      <div class="card-label">Cache Read</div>
      <div class="card-value c-teal" id="c-cread">—</div>
      <div class="card-sub">cache hits</div>
    </div>
    <div class="card">
      <div class="card-label">Projects / Sessions</div>
      <div class="card-value c-red" id="c-projs">—</div>
      <div class="card-sub" id="c-projs-sub">—</div>
    </div>
  </div>

  <p class="pricing-note">
    Costs use published Anthropic rates (cache write/read included).
    <span class="approx">~</span> = estimated cost (unrecognised model, using Sonnet rates).
    Archive a project to exclude it from totals.
  </p>

  <!-- Active projects -->
  <div class="sec-hdr">
    <h2>Active Projects</h2>
    <span class="badge" id="active-count">0</span>
    <span class="sec-hint">Click row to expand sessions &nbsp;·&nbsp; Click session for last 5 prompts</span>
  </div>
  <div class="tbl-wrap">
    <table>
      <thead>
        <tr>
          <th>Project</th>
          <th>Cost</th>
          <th>Total Tokens</th>
          <th>Input</th>
          <th>Output</th>
          <th>Cache↑</th>
          <th>Cache↓</th>
          <th>Sessions</th>
          <th></th>
        </tr>
      </thead>
      <tbody id="active-body">
        <tr><td colspan="9" class="empty">Loading…</td></tr>
      </tbody>
    </table>
  </div>

  <!-- Archived drawer -->
  <div class="arch-section" id="arch-section" style="display:none">
    <div class="arch-hdr" id="arch-hdr" onclick="toggleArchiveDrawer()">
      <span class="chev" id="arch-chev">▶</span>
      <h2>Archived Projects</h2>
      <span class="badge" id="arch-count">0</span>
      <span class="arch-excl">Excluded from totals above</span>
    </div>
    <div class="arch-body" id="arch-body" style="display:none">
      <table>
        <thead>
          <tr>
            <th>Project</th>
            <th>Cost</th>
            <th>Total Tokens</th>
            <th>Sessions</th>
            <th></th>
          </tr>
        </thead>
        <tbody id="arch-projects-body"></tbody>
      </table>
    </div>
  </div>

</main>

<script>
// ── State ───────────────────────────────────────────────────────────────────
let rawData      = null;
let archivedKeys = new Set(JSON.parse(localStorage.getItem('claude_archived') || '[]'));
let prevSnap     = JSON.parse(localStorage.getItem('claude_snapshot') || 'null');
let expandedProj = null;
let expandedSess = new Set();
let archDrawOpen = false;

// ── Utilities ───────────────────────────────────────────────────────────────
const $ = id => document.getElementById(id);
function setHtml(id, html) { const el = $(id); if (el) el.innerHTML = String(html); }

function fmtT(n) {
  if (n >= 1e9) return (n/1e9).toFixed(2) + 'B';
  if (n >= 1e6) return (n/1e6).toFixed(1) + 'M';
  if (n >= 1e3) return (n/1e3).toFixed(1) + 'K';
  return String(n);
}
function fmtFull(n) { return Number(n).toLocaleString(); }
function fmtCost(cost, exact) {
  const mark = exact ? '$' : '<span class="approx">~</span>$';
  if (cost >= 1000) return mark + cost.toLocaleString('en-US', {minimumFractionDigits:2,maximumFractionDigits:2});
  if (cost >= 1)    return mark + cost.toFixed(2);
  if (cost >= 0.01) return mark + cost.toFixed(4);
  if (cost > 0)     return mark + cost.toFixed(6);
  return mark + '0.00';
}
function fmtDate(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  return d.toLocaleDateString('en-GB',{day:'2-digit',month:'short',year:'2-digit'})
       + ' ' + d.toLocaleTimeString('en-GB',{hour:'2-digit',minute:'2-digit'});
}
function bar(val, max, cls) {
  const pct = max > 0 ? Math.min(100, val/max*100) : 0;
  return `<div class="bar"><div class="bar-fill ${cls}" style="width:${pct.toFixed(1)}%"></div></div>`;
}
function esc(s) {
  return String(s||'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function sumKey(arr, key) { return arr.reduce((a,v) => a + (v[key]||0), 0); }

// ── Stats ────────────────────────────────────────────────────────────────────
function computeStats() {
  const active = {}, archived = {};
  for (const [k,p] of Object.entries(rawData.projects))
    (archivedKeys.has(k) ? archived : active)[k] = p;

  const vals = Object.values(active);
  const overall = {
    input_tokens:          sumKey(vals,'input_tokens'),
    output_tokens:         sumKey(vals,'output_tokens'),
    cache_creation_tokens: sumKey(vals,'cache_creation_tokens'),
    cache_read_tokens:     sumKey(vals,'cache_read_tokens'),
    total_tokens:          sumKey(vals,'total_tokens'),
    cost:                  sumKey(vals,'cost'),
    cost_exact:            vals.length === 0 || vals.every(p => p.cost_exact),
    turns:                 sumKey(vals,'turns'),
    project_count:         vals.length,
    session_count:         sumKey(vals,'session_count'),
    archived_count:        Object.keys(archived).length,
  };
  return { active, archived, overall };
}

function computeDelta(overall) {
  if (!prevSnap) return null;
  const dt = overall.total_tokens - (prevSnap.total_tokens || 0);
  const dc = overall.cost         - (prevSnap.cost         || 0);
  return (dt === 0 && Math.abs(dc) < 0.000001) ? null : { tokens: dt, cost: dc };
}

function saveSnapshot(overall) {
  const snap = { total_tokens: overall.total_tokens, cost: overall.cost };
  localStorage.setItem('claude_snapshot', JSON.stringify(snap));
  prevSnap = snap;
}

function saveArchived() {
  localStorage.setItem('claude_archived', JSON.stringify([...archivedKeys]));
}

// ── Load ─────────────────────────────────────────────────────────────────────
async function loadData() {
  const btn = $('refresh-btn');
  $('btn-icon').innerHTML = '<span class="spinner"></span>';
  btn.disabled = true;
  try {
    const res = await fetch('/api/usage');
    if (!res.ok) throw new Error('HTTP ' + res.status);
    rawData = await res.json();
    renderAll();
    const { overall } = computeStats();
    saveSnapshot(overall);
  } catch(e) {
    setHtml('hdr-meta', 'Error: ' + esc(e.message));
  } finally {
    btn.disabled = false;
    $('btn-icon').textContent = '↻';
  }
}

// ── Render ────────────────────────────────────────────────────────────────────
function renderAll() {
  const { active, archived, overall } = computeStats();
  renderCards(overall, computeDelta(overall));
  renderActiveTable(active);
  renderArchiveSection(archived);
  setHtml('hdr-meta', 'Last updated: ' + fmtDate(rawData.generated_at));
}

// ── Cards ─────────────────────────────────────────────────────────────────────
function renderCards(o, delta) {
  setHtml('c-cost',     fmtCost(o.cost, o.cost_exact));
  setHtml('c-cost-sub', fmtFull(o.total_tokens) + ' total tokens');
  setHtml('c-tokens',     fmtT(o.total_tokens));
  setHtml('c-tokens-sub', fmtFull(o.total_tokens));
  setHtml('c-input',  fmtT(o.input_tokens));
  setHtml('c-output', fmtT(o.output_tokens));
  setHtml('c-cwrite', fmtT(o.cache_creation_tokens));
  setHtml('c-cread',  fmtT(o.cache_read_tokens));
  setHtml('c-projs',     o.project_count);
  setHtml('c-projs-sub', o.session_count + ' sessions · ' + o.archived_count + ' archived');
  setHtml('active-count', o.project_count);

  // Delta badges
  const deltaBadge = (val, fmtFn, exact) => {
    if (!delta || val === 0) return '';
    const sign = val > 0 ? '+' : '';
    const cls  = val < 0 ? 'card-delta neg' : 'card-delta';
    return `<div class="${cls}">${sign}${fmtFn(val, exact)} since last refresh</div>`;
  };
  setHtml('c-tokens-delta', deltaBadge(delta ? delta.tokens : 0, (v) => fmtT(Math.abs(v)) + (v<0?' less':' new'), true));
  setHtml('c-cost-delta',   deltaBadge(delta ? delta.cost   : 0, (v, ex) => fmtCost(Math.abs(v), ex),              o.cost_exact));

  if (delta) {
    if (delta.tokens !== 0) {
      const sign = delta.tokens > 0 ? '+' : '';
      setHtml('c-tokens-delta', `<div class="card-delta ${delta.tokens<0?'neg':''}">${sign}${fmtT(delta.tokens)} since last refresh</div>`);
    } else {
      setHtml('c-tokens-delta', '');
    }
    if (Math.abs(delta.cost) >= 0.000001) {
      const sign = delta.cost > 0 ? '+' : '';
      setHtml('c-cost-delta', `<div class="card-delta ${delta.cost<0?'neg':''}">${sign}${fmtCost(delta.cost, o.cost_exact)} since last refresh</div>`);
    } else {
      setHtml('c-cost-delta', '');
    }
  } else {
    setHtml('c-tokens-delta', '');
    setHtml('c-cost-delta', '');
  }
}

// ── Active table ──────────────────────────────────────────────────────────────
function renderActiveTable(active) {
  const tbody = $('active-body');
  const all   = Object.keys(rawData.projects).length;

  if (all === 0) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty">No usage data found in ~/.claude/projects</td></tr>';
    return;
  }
  if (Object.keys(active).length === 0) {
    tbody.innerHTML = '<tr><td colspan="9" class="empty">All projects archived — restore some below to see them here.</td></tr>';
    return;
  }

  const maxTok = Math.max(1, ...Object.values(active).map(p => p.total_tokens));
  let html = '';
  for (const [key, p] of Object.entries(active)) {
    const isOpen = expandedProj === key;
    html += activeRow(key, p, isOpen, maxTok);
  }
  tbody.innerHTML = html;
}

function activeRow(key, p, isOpen, maxTok) {
  const ek = esc(key);
  return `
    <tr class="proj-row" onclick="toggleProject('${ek}')">
      <td>
        <div class="proj-name">${esc(p.display_name)}&nbsp;<span class="chev ${isOpen?'open':''}" id="chev-${ek}">▶</span></div>
        <div class="proj-path">${esc(p.cwd)}</div>
      </td>
      <td class="num c-gold">${fmtCost(p.cost, p.cost_exact)}</td>
      <td>
        <div class="num">${fmtFull(p.total_tokens)}</div>
        <div class="bars">
          ${bar(p.input_tokens,          maxTok,'bf-blue')}
          ${bar(p.output_tokens,         maxTok,'bf-green')}
          ${bar(p.cache_creation_tokens, maxTok,'bf-orange')}
          ${bar(p.cache_read_tokens,     maxTok,'bf-purple')}
        </div>
      </td>
      <td class="num c-blue"  >${fmtT(p.input_tokens)}</td>
      <td class="num c-green" >${fmtT(p.output_tokens)}</td>
      <td class="num c-orange">${fmtT(p.cache_creation_tokens)}</td>
      <td class="num c-teal"  >${fmtT(p.cache_read_tokens)}</td>
      <td class="num muted">${p.session_count}</td>
      <td><button class="btn-arch" onclick="event.stopPropagation();archiveProject('${ek}')">📦 Archive</button></td>
    </tr>
    <tr class="exp-row">
      <td colspan="9">
        <div class="exp-panel ${isOpen?'open':''}" id="exp-${ek}">
          ${isOpen ? sessionsHtml(p) : ''}
        </div>
      </td>
    </tr>`;
}

// ── Sessions ──────────────────────────────────────────────────────────────────
function sessionsHtml(p) {
  const sorted = Object.values(p.sessions).sort((a,b) => {
    if (!a.last_ts) return 1; if (!b.last_ts) return -1;
    return new Date(b.last_ts) - new Date(a.last_ts);
  });
  let html = `<div class="exp-inner"><div class="exp-label">Sessions (${sorted.length}) — click to expand last 5 prompts</div>`;
  for (const s of sorted) {
    const sid    = esc(s.session_id);
    const isOpen = expandedSess.has(s.session_id);
    const models = (s.models||[]).map(m=>`<span class="model-pill">${esc(m)}</span>`).join(' ');
    const dates  = s.first_ts ? `${fmtDate(s.first_ts)} → ${fmtDate(s.last_ts)}` : '';
    html += `
      <div class="sess-card">
        <div class="sess-hdr" onclick="toggleSession('${sid}')">
          <div>
            <div class="sess-msg">${esc(s.first_message||'(no message)')}</div>
            <div class="sess-meta">
              ${models}
              <span>${dates}</span>
              <span>${s.turns} turns</span>
              <span class="chev ${isOpen?'open':''}">▶ prompts</span>
            </div>
          </div>
          <div class="sess-right">
            <div class="sess-cost">${fmtCost(s.cost, s.cost_exact)}</div>
            <div class="sess-tokens">${fmtT(s.total_tokens)} tokens</div>
          </div>
        </div>
        <div class="prompts-panel ${isOpen?'open':''}" id="pp-${sid}">
          ${isOpen ? promptsHtml(s) : ''}
        </div>
      </div>`;
  }
  return html + '</div>';
}

// ── Prompts ───────────────────────────────────────────────────────────────────
function promptsHtml(s) {
  const ps = s.last_prompts || [];
  if (ps.length === 0)
    return '<div style="padding:10px 14px;color:#8b949e;font-size:12px">No prompt data found for this session.</div>';

  let html = `<div class="prompts-lbl">Last ${ps.length} prompts &nbsp;·&nbsp; most recent first</div>`;
  for (const pr of ps) {
    const models = (pr.models||[]).map(m=>`<span class="model-pill">${esc(m)}</span>`).join(' ');
    html += `
      <div class="prompt-row">
        <div>
          <div class="prompt-text">${esc(pr.text)}</div>
          <div class="prompt-meta">
            ${models}
            <span>${fmtDate(pr.ts)}</span>
            <span>in:${fmtT(pr.input_tokens)} · out:${fmtT(pr.output_tokens)} · cache↑:${fmtT(pr.cache_creation_tokens)} · cache↓:${fmtT(pr.cache_read_tokens)}</span>
          </div>
        </div>
        <div class="prompt-right">
          <div class="prompt-cost">${fmtCost(pr.cost, pr.cost_exact)}</div>
          <div class="prompt-tokens">${fmtT(pr.total_tokens)} tokens</div>
        </div>
      </div>`;
  }
  return html;
}

// ── Archive drawer ─────────────────────────────────────────────────────────────
function renderArchiveSection(archived) {
  const section = $('arch-section');
  const count   = Object.keys(archived).length;
  setHtml('arch-count', count);

  if (count === 0) { section.style.display = 'none'; return; }
  section.style.display = 'block';

  const chev = $('arch-chev');
  const hdr  = $('arch-hdr');
  const body = $('arch-body');
  chev.className = 'chev' + (archDrawOpen ? ' open' : '');
  hdr.className  = 'arch-hdr' + (archDrawOpen ? ' open' : '');
  body.style.display = archDrawOpen ? 'block' : 'none';

  if (!archDrawOpen) return;

  const maxTok = Math.max(1, ...Object.values(archived).map(p => p.total_tokens));
  let html = '';
  for (const [key, p] of Object.entries(archived)) {
    const ek = esc(key);
    html += `
      <tr class="proj-row">
        <td>
          <div class="proj-name">${esc(p.display_name)}</div>
          <div class="proj-path">${esc(p.cwd)}</div>
        </td>
        <td class="num muted">${fmtCost(p.cost, p.cost_exact)}</td>
        <td class="num muted">${fmtFull(p.total_tokens)}</td>
        <td class="num muted">${p.session_count}</td>
        <td><button class="btn-rest" onclick="restoreProject('${ek}')">↩ Restore</button></td>
      </tr>`;
  }
  $('arch-projects-body').innerHTML = html;
}

function toggleArchiveDrawer() {
  archDrawOpen = !archDrawOpen;
  const { archived } = computeStats();
  renderArchiveSection(archived);
}

// ── Toggle project/session ────────────────────────────────────────────────────
function toggleProject(key) {
  expandedProj = (expandedProj === key) ? null : key;
  expandedSess.clear();
  renderActiveTable(computeStats().active);
  if (expandedProj) {
    setTimeout(() => {
      const el = $('exp-' + expandedProj);
      if (el) el.scrollIntoView({behavior:'smooth', block:'nearest'});
    }, 60);
  }
}

function toggleSession(sid) {
  if (expandedSess.has(sid)) expandedSess.delete(sid);
  else expandedSess.add(sid);

  if (!expandedProj) return;
  const proj = rawData.projects[expandedProj];
  if (!proj) return;
  const panel = $('exp-' + expandedProj);
  if (panel) panel.innerHTML = sessionsHtml(proj);
}

// ── Archive / Restore ─────────────────────────────────────────────────────────
function archiveProject(key) {
  if (expandedProj === key) expandedProj = null;
  expandedSess.clear();
  archivedKeys.add(key);
  saveArchived();
  renderAll();
}

function restoreProject(key) {
  archivedKeys.delete(key);
  saveArchived();
  renderAll();
}

// ── Auto-refresh ──────────────────────────────────────────────────────────────
let autoTimer    = null;
let countdownTimer = null;
let secondsLeft  = 0;

function setAutoRefresh(val) {
  clearInterval(autoTimer);
  clearInterval(countdownTimer);
  autoTimer = null;
  countdownTimer = null;
  const secs = parseInt(val, 10);
  setHtml('countdown', '');
  if (secs <= 0) return;

  function startCycle() {
    secondsLeft = secs;
    updateCountdown();
    countdownTimer = setInterval(() => {
      secondsLeft--;
      updateCountdown();
      if (secondsLeft <= 0) {
        clearInterval(countdownTimer);
      }
    }, 1000);
  }

  function updateCountdown() {
    const m = Math.floor(secondsLeft / 60);
    const s = secondsLeft % 60;
    const label = m > 0
      ? `${m}m ${String(s).padStart(2,'0')}s`
      : `${secondsLeft}s`;
    setHtml('countdown', label);
  }

  startCycle();
  autoTimer = setInterval(() => {
    loadData();
    startCycle();
  }, secs * 1000);
}

// ── Boot ──────────────────────────────────────────────────────────────────────
loadData();
setAutoRefresh(document.getElementById('auto-interval').value);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # silence access logs

    def do_GET(self):
        if self.path in ('/', '/index.html'):
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write(HTML.encode('utf-8'))

        elif self.path == '/api/usage':
            try:
                body = json.dumps(collect_usage()).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Cache-Control', 'no-cache')
                self.end_headers()
                self.wfile.write(body)
            except Exception as e:
                self.send_response(500)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'error': str(e)}).encode())

        else:
            self.send_response(404)
            self.end_headers()


def main():
    server = HTTPServer(('127.0.0.1', PORT), Handler)
    url = f'http://localhost:{PORT}'
    print(f'Claude Token Dashboard  →  {url}')
    print('Press Ctrl+C to stop.')
    threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nStopped.')


if __name__ == '__main__':
    main()
