#!/usr/bin/env python3
"""skill-distill ported to Hermes: turn a recent, good Hermes session into a
skill a local model (via hermes chat --oneshot) can follow to reproduce it.

Frontier teacher chats (Astra, Claude, GPT, ...) live in the same state.db as
local-GLM chats; `list` shows every model and `--model`/`--title` select one.
Sessions still in progress (ended_at IS NULL) are visible with --status active
and can be extracted with --include-active.

Layout (mirrors upstream runs/):
  runs/<task>/run.json         settings
  runs/<task>/prompt.md        the original task prompt, verbatim
  runs/<task>/reference/reference.md + .json   compact readable reference
  runs/<task>/skill/SKILL.md   the student skill being edited
  runs/<task>/iters/NN/tK/     trial workspaces + traces
  runs/<task>/ledger.jsonl     verdicts
"""
import argparse
import datetime as dt
import json
import os
import re
import sqlite3
from pathlib import Path

DB = os.environ.get('HERMES_STATE_DB') or str(Path.home() / '.hermes' / 'state.db')
RUNS = Path(os.environ.get('HERMES_DISTILL_RUNS') or Path(__file__).resolve().parent / 'runs')


def now():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def _connect(db):
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    c.row_factory = sqlite3.Row
    return c


def pick_session(db=DB, title_like=None, model_like=None, status='any', limit=12):
    """status: any | ended | active. Newest activity first."""
    c = _connect(db)
    where, params = [], []
    if status == 'ended':
        where.append('ended_at IS NOT NULL')
    elif status == 'active':
        where.append('ended_at IS NULL')
    if title_like:
        where.append('title LIKE ?')
        params.append('%' + title_like + '%')
    if model_like:
        where.append("(lower(coalesce(model,'')) LIKE ? OR "
                     "lower(coalesce(billing_provider,'') || '/' || coalesce(model,'')) LIKE ?)")
        m = '%' + model_like.lower() + '%'
        params += [m, m]
    sql = ("SELECT id, title, model, billing_provider, started_at, ended_at, message_count, "
           "last_activity_at FROM sessions")
    if where:
        sql += ' WHERE ' + ' AND '.join(where)
    sql += ' ORDER BY coalesce(last_activity_at, started_at) DESC LIMIT ?'
    params.append(limit)
    return [dict(r) for r in c.execute(sql, params).fetchall()]


def session_row(db, sid):
    c = _connect(db)
    return c.execute("SELECT id, title, model, billing_provider, started_at, ended_at "
                     "FROM sessions WHERE id=?", (sid,)).fetchone()


def resolve_session(db, sid):
    """Full id or unique prefix -> id."""
    c = _connect(db)
    row = c.execute("SELECT id, title, model, billing_provider, started_at, ended_at "
                    "FROM sessions WHERE id=?", (sid,)).fetchone()
    if row is not None:
        return sid, row
    hits = c.execute("SELECT id, title, model, billing_provider, started_at, ended_at "
                     "FROM sessions WHERE id LIKE ?", (sid + '%',)).fetchall()
    if len(hits) == 1:
        return hits[0]['id'], hits[0]
    raise SystemExit(f'session {sid!r}: {len(hits)} matches; pass the full id')


def session_events(db, session_id):
    """Yield (kind, payload) events in time order, Hermes-schema aware."""
    c = _connect(db)
    rows = c.execute('SELECT id, role, content, tool_calls, tool_name, tool_call_id, '
                     'finish_reason FROM messages WHERE session_id=? AND active=1 '
                     'ORDER BY id', (session_id,)).fetchall()
    pending = {}
    for r in rows:
        role = r['role']
        if role == 'user':
            text = (r['content'] or '').strip()
            if text.startswith('[INTERNAL NOTIFICATION') or text.startswith('[Your active task list') \
                    or text.startswith('[Triggering message id'):
                continue
            if text:
                yield ('user', {'text': text})
        elif role == 'assistant':
            calls = json.loads(r['tool_calls']) if r['tool_calls'] else []
            if isinstance(calls, dict):
                calls = calls.get('calls', [])
            for call in calls:
                fn = call.get('function') or {}
                cid = call.get('id') or call.get('call_id') or f"{r['id']}-{len(pending)}"
                pending[cid] = {'name': call.get('name') or fn.get('name'),
                                'args': call.get('arguments') or fn.get('arguments'),
                                'output': None}
            text = (r['content'] or '').strip()
            if text:
                yield ('assistant', {'text': text})
        elif role == 'tool':
            cid = r['tool_call_id']
            out = (r['content'] or '')[:1500]
            if cid in pending:
                item = pending.pop(cid)
                item['output'] = out
                yield ('tool', item)          # emit with its result, in time order
            else:
                yield ('result', {'name': r['tool_name'], 'output': out})
    for item in pending.values():
        yield ('tool', item)


def _args_dict(args):
    if isinstance(args, dict):
        return args
    if isinstance(args, str):
        try:
            v = json.loads(args)
            return v if isinstance(v, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def summarize_session(db, session_id, teacher=None):
    events = list(session_events(db, session_id))
    task = next((e[1]['text'] for e in events if e[0] == 'user'), '')
    finals = [e[1]['text'] for e in events if e[0] == 'assistant']
    steps, files, n_tools, n_err = [], set(), 0, 0
    path_keys = ('path', 'file_path', 'filename')
    for kind, payload in events:
        if kind == 'user' and payload.get('text') != task:
            steps.append('**user:** ' + payload['text'][:800])
        elif kind == 'assistant':
            steps.append('**agent:** ' + payload['text'][:700])
        elif kind == 'tool':
            n_tools += 1
            name, args = payload.get('name'), payload.get('args')
            args_str = args if isinstance(args, str) else json.dumps(args) if args else ''
            d = _args_dict(args)
            if d and name and re.search(r'write|edit|patch', (name or ''), re.I):
                for k in path_keys:
                    if isinstance(d.get(k), str):
                        files.add(d[k])
            for m in re.finditer(r'\*\*\* (?:Add|Update) File: (\S+)', args_str):
                files.add(m.group(1))
            steps.append(f'`{name}` {args_str[:400]}')
            out = payload.get('output')
            if out is not None:
                is_err = bool(out) and ('Traceback' in out or '"status": "FAILED"' in out)
                if is_err:
                    n_err += 1
                steps.append('    → ' + ('ERROR ' if is_err else '') + out[:300])
        elif kind == 'result':
            out = payload.get('output') or ''
            if out:
                steps.append('    → ' + out[:300])
    return {'session_id': session_id, 'teacher': teacher, 'task': task,
            'final': finals[-1] if finals else '',
            'tool_calls': n_tools, 'tool_errors': n_err, 'files_written': sorted(files),
            'steps': steps}


def to_markdown(s):
    out = ['# Session reference (hermes)', '',
           f"tool calls: {s['tool_calls']} · tool errors: {s['tool_errors']}", '']
    if s.get('teacher'):
        out += [f"teacher: {s['teacher']}", '']
    out += ['## Task (first user message)', '', s['task'], '',
            '## Final answer', '', s['final'], '',
            '## Files written', ''] + [f'- {f}' for f in s['files_written']] + ['', '## Steps', '']
    out += [f'{i+1}. {st}' for i, st in enumerate(s['steps'])]
    return '\n'.join(out) + '\n'


def teacher_label(row):
    model = row['model'] or 'unknown'
    prov = row['billing_provider']
    return f'{prov}/{model}' if prov else model


def write_run(run, sid, row, s):
    (run / 'reference').mkdir(parents=True, exist_ok=True)
    (run / 'prompt.md').write_text(s['task'])
    (run / 'reference/reference.md').write_text(to_markdown(s))
    (run / 'reference/reference.json').write_text(json.dumps(s, indent=2, ensure_ascii=False))
    rj = run / 'run.json'
    meta = json.loads(rj.read_text()) if rj.exists() else {}
    meta.update({
        'created': meta.get('created', now()),
        'name': meta.get('name', run.name),
        'teacher': teacher_label(row),
        'teacher_model': row['model'],
        'teacher_provider': row['billing_provider'],
        'teacher_session_title': row['title'],
        'teacher_session_id': sid,
        'student': meta.get('student', 'hermes/one-shot local model'),
        'session_id': sid,
    })
    rj.write_text(json.dumps(meta, indent=2))
    skill = run / 'skill'
    skill.mkdir(exist_ok=True)
    if not (skill / 'SKILL.md').exists():
        (skill / 'SKILL.md').write_text(f"---\nname: {run.name}\ndescription: Reproduce the reference task for a local model.\n---\n\n(teacher edits this)\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('cmd', choices=['list', 'extract'])
    ap.add_argument('--db', default=DB)
    ap.add_argument('--session', help='session id (prefix ok if unique)')
    ap.add_argument('--title', help='pick a session whose title contains this')
    ap.add_argument('--model', help='pick a teacher model (substring, e.g. astra, gpt-6.3, claude-opus-5-5)')
    ap.add_argument('--status', choices=['any', 'ended', 'active'], default='any',
                    help='list: which sessions to show')
    ap.add_argument('--limit', type=int, default=20, help='list: max rows')
    ap.add_argument('--include-active', action='store_true',
                    help='extract: allow a session with ended_at IS NULL (in-progress / abandoned)')
    ap.add_argument('--run', help='run directory')
    a = ap.parse_args()

    if a.cmd == 'list':
        rows = pick_session(a.db, title_like=a.title, model_like=a.model, status=a.status,
                            limit=a.limit)
        if not rows:
            raise SystemExit('no sessions match')
        for r in rows:
            st = 'ended' if r['ended_at'] else 'active'
            print(f"{r['id']} | {r['title']} | {teacher_label(r)} | {st} | msgs={r['message_count']}")
        return

    if a.session:
        sid, row = resolve_session(a.db, a.session)
    elif a.title or a.model:
        status = 'ended'
        rows = pick_session(a.db, title_like=a.title, model_like=a.model,
                            status='any' if a.include_active else 'ended', limit=1)
        if not rows and a.include_active:
            raise SystemExit('no sessions match')
        if not rows:
            # fall back to an active match only if the caller opted in
            raise SystemExit('no ended sessions match (add --include-active for sessions still open)')
        row = session_row(a.db, rows[0]['id'])
        sid = row['id']
    else:
        raise SystemExit('give --session, --title or --model')
    if not row['ended_at'] and not a.include_active:
        raise SystemExit(f"session {sid} is still open (ended_at IS NULL); pass --include-active")

    s = summarize_session(a.db, sid, teacher=teacher_label(row))
    s['teacher_model'] = row['model']
    s['teacher_provider'] = row['billing_provider']
    s['teacher_session_title'] = row['title']
    run = Path(a.run) if a.run else RUNS / re.sub(r'[^a-z0-9]+', '-', (row['title'] or 'session').lower())[:40]
    write_run(run, sid, row, s)
    print(f'run ready: {run}\n  session: {sid} ({row["title"]})\n  teacher: {teacher_label(row)}'
          f'\n  task: {s["task"][:140]}\n  tool calls: {s["tool_calls"]}')


if __name__ == '__main__':
    main()
