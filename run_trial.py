#!/usr/bin/env python3
"""Run one skill-distill trial: student = hermes one-shot with the skill loaded.

Works for ANY run: the reference workspace to copy is declared in
run.json as "workspace_source" (a directory copied into the trial) or null.
The prompt is the reference's original task verbatim, plus one line telling
the student where its workspace copy is (if any) and that the skill is loaded.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

RUN = Path(sys.argv[1])
MODEL = os.environ.get('STUDENT_MODEL', 'GLM-5.3-Flash-EXL3')
PROVIDER = os.environ.get('STUDENT_PROVIDER', 'custom:spark-tensorfold')
SKILL = RUN.name

cfg = json.loads((RUN / 'run.json').read_text())
prompt = (RUN / 'prompt.md').read_text().rstrip()

n = 1
while (RUN / f'iters/01/t{n}').exists():
    n += 1
TRIAL = RUN / f'iters/01/t{n}'
TRIAL.mkdir(parents=True)
(TRIAL / 'workspace').mkdir()

# Fresh copy of the reference workspace, if this task operates on one.
ws_rel = None
src_ws = cfg.get('workspace_source')
if src_ws and Path(src_ws).exists():
    ws_rel = 'workspace/task-inputs'
    shutil.copytree(src_ws, TRIAL / ws_rel, dirs_exist_ok=True)

student_prompt = prompt + (
    f"\n\nA skill for this task is loaded in this session (skill name: {SKILL}). "
    "Follow it exactly.")
if ws_rel:
    student_prompt += (f" A read-only copy of the inputs it references is at "
                       f"{TRIAL.resolve() / ws_rel}; write any outputs it specifies "
                       f"under {TRIAL.resolve() / 'workspace'} — never modify the "
                       f"original paths.")
(TRIAL / 'prompt.md').write_text(student_prompt)

cmd = ['hermes', 'chat', '--oneshot', '-q', student_prompt,
       '--provider', PROVIDER, '--model', MODEL, '--reasoning', 'minimal',
       '--max-turns', '40', '--toolsets', 'file,terminal,code_execution,skills',
       '--skills', SKILL, '-Q',
       '--in', str((TRIAL / 'workspace').resolve())]
started = time.time()
r = subprocess.run(cmd, capture_output=True, text=True, timeout=5400,
                   cwd=TRIAL / 'workspace')
elapsed = time.time() - started
(TRIAL / 'stdout.log').write_text(
    r.stdout[-30000:] + '\n--- stderr ---\n' + r.stderr[-5000:])
(TRIAL / 'exit_code').write_text(str(r.returncode))
m = re.search(r'session_id: (\S+)', r.stdout)
if m:
    (TRIAL / 'session_id').write_text(m.group(1))
(TRIAL / 'meta.json').write_text(json.dumps(
    {'model': MODEL, 'elapsed_s': elapsed, 'exit': r.returncode}, indent=2))
print(f"trial done: {TRIAL} exit={r.returncode} elapsed={elapsed:.0f}s "
      f"session={m.group(1) if m else '?'}")
