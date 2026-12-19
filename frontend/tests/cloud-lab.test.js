// The cloud edition runs python/filling in Pyodide. It must reproduce the frozen study's results.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readdirSync, readFileSync} from 'node:fs';
import {loadPyodide} from 'pyodide';

const root = new URL('../../', import.meta.url).pathname;

test('Pyodide reproduces recorded study outcomes and serves the API', {timeout: 120000}, async () => {
  const py = await loadPyodide();
  const copy = (folder, keep) => {
    py.FS.mkdirTree('/lab/' + folder);
    for (const name of readdirSync(root + folder)) {
      if (keep(name)) py.FS.writeFile(`/lab/${folder}/${name}`, readFileSync(`${root}${folder}/${name}`));
    }
  };
  copy('python/filling', (n) => n.endsWith('.py'));
  copy('config', (n) => n.endsWith('.json'));
  copy('artifacts/evaluation', () => true);
  for (const folder of readdirSync(root + 'artifacts/models').filter((n) => n.startsWith('ml-'))) {
    copy('artifacts/models/' + folder, () => true);
  }
  const result = JSON.parse(py.runPython(`
import json, sys
sys.path.insert(0, '/lab/python')
from filling.browser import Lab
from filling.config import scenario_config
from filling.controllers import controller_for
from filling.simulation import run_fill
from filling.ml import load_model
lab = Lab()
plan = next(iter(lab.experiments.values()))["manifest"]
from filling.experiments import verified_run
from pathlib import Path
_, rows = verified_run(Path('/lab/artifacts/evaluation'))
predictor, _ = load_model('/lab/artifacts/models/' + plan['model_id'])
matched = 0
for row in rows:
    if row['ordinal'] == '1':
        control = controller_for(row['mode'], 80, plan['timer_calibration']['coefficient_g_s'], predictor,
                                 plan['adaptive_alpha'])
    fill = run_fill(scenario_config(row['scenario'], int(row['ordinal'])), int(row['seed']), 80, 1, control)
    matched += fill.result['reference_net_g'] == float(row['reference_net_g'])
status, experiments = lab.request('GET', '/api/experiments')
json.dumps({'matched': matched, 'rows': len(rows), 'status': status, 'experiments': len(experiments)})
`));
  assert.equal(result.rows, 240);
  assert.equal(result.matched, 240);
  assert.equal(result.status, 200);
  assert.equal(result.experiments, 1);
});
