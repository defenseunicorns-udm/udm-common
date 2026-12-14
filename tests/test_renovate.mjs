#!/usr/bin/env node
// Run with the same Renovate installation used to validate the configuration.
import assert from 'node:assert/strict';
import { readFileSync, realpathSync, existsSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const read = (file) => readFileSync(join(root, file), 'utf8');
const config = JSON.parse(read('renovate.json'));
assert(process.argv[2], 'Pass the Renovate installation directory or executable');
let installation = realpathSync(process.argv[2]);
if (!statSync(installation).isDirectory()) installation = dirname(installation);
while (!existsSync(join(installation, 'package.json')) ||
       JSON.parse(readFileSync(join(installation, 'package.json'))).name !== 'renovate') {
  const parent = dirname(installation);
  assert.notEqual(parent, installation, 'Could not locate the Renovate installation');
  installation = parent;
}
const load = (file) => import(pathToFileURL(join(installation, 'dist', file)).href);
const { init: initializeLogger } = await load('logger/index.js');
await initializeLogger();
const { GlobalConfig } = await load('config/global.js');
GlobalConfig.set({ localDir: root });
const regex = await load('modules/manager/custom/regex/index.js');
const helm = await load('modules/manager/helm-values/index.js');
const actions = await load('modules/manager/github-actions/index.js');
const { applyPackageRules } = await load('util/package-rules/index.js');
const { matchRegexOrGlob } = await load('util/string-match.js');
const dependencies = [];
// Renovate fills packageName from depName between extraction and rule matching.
const group = (dependency) => applyPackageRules({
  packageName: dependency.depName, ...dependency, packageRules: config.packageRules,
});

for (const file of ['tasks/scan.yaml', 'zarf.yaml', 'examples/tasks.yaml']) {
  for (const manager of config.customManagers) {
    if (manager.customType !== 'regex' ||
        !manager.managerFilePatterns.some((pattern) => matchRegexOrGlob(file, pattern))) continue;
    const result = await regex.extractPackageFile(read(file), file, manager);
    for (const dependency of result?.deps ?? []) {
      dependencies.push({ ...dependency, packageFile: file, manager: 'custom.regex' });
    }
  }
}
const valuesFile = 'src/pipeline-test/values.yaml';
assert(helm.defaultConfig.managerFilePatterns.some((pattern) => matchRegexOrGlob(valuesFile, pattern)));
assert(!(config.ignorePaths ?? []).some((pattern) => matchRegexOrGlob(valuesFile, pattern)));
const values = await helm.extractPackageFile(read(valuesFile), valuesFile, helm.defaultConfig);
for (const dependency of values?.deps ?? []) {
  dependencies.push({ ...dependency, packageFile: valuesFile, manager: 'helm-values' });
}

const python = dependencies.filter((dependency) => dependency.depName === 'python');
assert.equal(python.length, 2, 'Renovate must discover both the Zarf and Helm Python pins');
const [, expectedTag, expectedDigest] = read('zarf.yaml').match(/python:([^@\s]+)@(sha256:[a-f0-9]{64})/);
for (const dependency of python) {
  assert.equal(dependency.currentValue, expectedTag, dependency.packageFile);
  assert.equal(dependency.currentDigest, expectedDigest, `${dependency.packageFile}: digest is not tracked`);
  assert(!dependency.skipReason, dependency.skipReason);
  const rule = await group(dependency);
  assert.equal(rule.groupName, 'pipeline test Python image');
  assert.equal(rule.pinDigests, true);
  assert.notEqual(rule.enabled, false);
  assert.equal(rule.automerge, false);
}

const opengrep = dependencies.filter((dependency) => dependency.depName === 'opengrep/opengrep');
assert.equal(opengrep.length, 3, 'Renovate must discover all three OpenGrep defaults');
assert.equal(new Set(opengrep.map((dependency) => dependency.currentValue)).size, 1,
             'OpenGrep defaults have drifted');
for (const dependency of opengrep) {
  assert.equal(dependency.datasource, 'github-releases');
  assert(!dependency.skipReason, dependency.skipReason);
  const rule = await group(dependency);
  assert.equal(rule.groupName, 'OpenGrep');
  assert.notEqual(rule.enabled, false);
  assert.equal(rule.automerge, false);
}
assert(dependencies.some((dependency) => dependency.depName === 'defenseunicorns-udm/udm-common'),
       'Consumer task include pins are no longer discovered');

const workflowFile = '.github/workflows/ci.yaml';
const workflow = await actions.extractPackageFile(read(workflowFile), workflowFile, actions.defaultConfig);
const tool = workflow?.deps.find((dependency) => dependency.depName === 'ghcr.io/renovatebot/renovate');
assert(tool, 'The Renovate test image must itself be discoverable by Renovate');
assert(tool.currentDigest, 'The Renovate test image must be digest-pinned');
assert(!tool.skipReason, tool.skipReason);
console.log('PASS: real Renovate extractors discover both Python tag/digest pins, all three');
console.log('      OpenGrep defaults, consumer task includes, and the Renovate test image');
console.log('PASS: Python and OpenGrep updates are grouped and require review');
