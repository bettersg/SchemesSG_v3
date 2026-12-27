const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { PassThrough, Readable } = require('node:stream');
const test = require('node:test');
const { exportStructure } = require('./export-firestore-structure-FROM-PROD');
const { CURRENT_EXPORT, MANIFEST_NAME, readPublishedExport } = require('./export-snapshot-store');
const { importAllCollections } = require('./import-firestore-structure');

async function exportRoot(t) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'firestore-export-test-'));
  t.after(() => fs.rm(directory, { recursive: true, force: true }));
  return path.join(directory, 'exports');
}

function collection(id, values, fail = false) {
  const documents = values.map(([id, data]) => ({
    id,
    data: () => data,
    ref: { listCollections: async () => [] },
  }));
  return {
    id,
    limit: () => ({
      get: async () => ({ empty: documents.length === 0, docs: documents.slice(0, 1) }),
    }),
    stream() {
      if (fail) {
        return Readable.from((async function* () {
          yield* documents;
          throw new Error('fixture read interrupted');
        })());
      }
      const input = new PassThrough({ objectMode: true });
      for (const document of documents) input.write(document);
      input.end();
      return input;
    },
  };
}

function database(...collections) {
  return { listCollections: async () => collections };
}

function restoreTarget(existing = {}) {
  const writes = [];
  const db = {
    collection(name) {
      return {
        count: () => ({ get: async () => ({ data: () => ({ count: existing[name] ?? 0 }) }) }),
        doc: id => ({ name, id }),
      };
    },
    batch() {
      const pending = [];
      return {
        set(ref, data) { pending.push({ ref, data }); },
        async commit() { writes.push(...pending); },
      };
    },
  };
  return { db, writes };
}

test('a buffered final row is counted and export files are private', async t => {
  const root = await exportRoot(t);
  const large = 'x'.repeat(128 * 1024);
  const schemes = collection('schemes', [
    ['first', { description: large }],
    ['last', { description: large }],
  ]);
  const priorUmask = process.umask(0o022);
  let directory;
  try {
    directory = await exportStructure(database(schemes), root);
  } finally {
    process.umask(priorUmask);
  }

  const active = await readPublishedExport(root);
  assert.equal(active.directory, directory);
  assert.equal(active.manifest.schemes.documentCount, 2);
  assert.equal((await fs.stat(directory)).mode & 0o777, 0o700);
  for (const filename of [
    'firestore-schemes-prod-structure.json',
    'firestore-schemes-prod.ndjson',
    'firestore-schemes-prod.csv',
    MANIFEST_NAME,
  ]) {
    assert.equal((await fs.stat(path.join(directory, filename))).mode & 0o777, 0o600);
  }
  assert.equal((await fs.stat(path.join(root, CURRENT_EXPORT))).mode & 0o777, 0o600);
  for (const extension of ['ndjson', 'csv']) {
    const contents = await fs.readFile(path.join(directory, `firestore-schemes-prod.${extension}`), 'utf8');
    assert.match(contents, /first/);
    assert.match(contents, /last/);
    assert.equal(contents.trimEnd().split('\n').length, extension === 'csv' ? 3 : 2);
  }
});

test('an interrupted export leaves the prior complete snapshot available', async t => {
  const root = await exportRoot(t);
  const previous = await exportStructure(database(
    collection('schemes', [['old', { label: 'previous' }]]),
    collection('schemeEntries', [['previous-entry', {}]]),
  ), root);

  await assert.rejects(exportStructure(database(
    collection('schemes', [['new', { label: 'current' }]]),
    collection('schemeEntries', [['partial', {}]], true),
  ), root), /fixture read interrupted/);

  const active = await readPublishedExport(root);
  assert.equal(active.directory, previous);
  assert.deepEqual((await fs.readdir(root)).sort(), [CURRENT_EXPORT, path.basename(previous)]);
  const target = restoreTarget();
  await importAllCollections(target.db, active);
  assert.deepEqual(target.writes.map(({ ref }) => ref.id), ['old', 'previous-entry']);
});

test('a restore keeps using the snapshot it opened before a new export', async t => {
  const root = await exportRoot(t);
  await exportStructure(database(collection('schemes', [['old', {}]])), root);
  const opened = await readPublishedExport(root);
  await exportStructure(database(collection('schemes', [['new', {}]])), root);
  assert.notEqual((await readPublishedExport(root)).directory, opened.directory);

  const target = restoreTarget();
  await importAllCollections(target.db, opened);
  assert.deepEqual(target.writes.map(({ ref }) => ref.id), ['old']);
});

test('a missing CSV stops restore before the first batch write', async t => {
  const root = await exportRoot(t);
  await exportStructure(database(
    collection('schemes', [['scheme', {}]]),
    collection('schemeEntries', [['entry', {}]]),
  ), root);
  const source = await readPublishedExport(root);
  await fs.unlink(path.join(source.directory, 'firestore-schemeEntries-prod.csv'));

  const target = restoreTarget();
  await assert.rejects(importAllCollections(target.db, source), { code: 'ENOENT' });
  assert.equal(target.writes.length, 0);
});

test('a truncated CSV fails its manifest count check before writing', async t => {
  const root = await exportRoot(t);
  await exportStructure(database(collection('schemes', [['scheme', {}]])), root);
  const source = await readPublishedExport(root);
  await fs.writeFile(path.join(source.directory, 'firestore-schemes-prod.csv'), 'id\n');

  const target = restoreTarget();
  await assert.rejects(importAllCollections(target.db, source), error =>
    error.cause?.message === 'firestore-schemes-prod.csv has 0 rows, expected 1.');
  assert.equal(target.writes.length, 0);
});

test('older CSVs can be restored from an explicitly selected directory', async t => {
  const directory = await exportRoot(t);
  await fs.mkdir(directory);
  await fs.writeFile(path.join(directory, 'firestore-schemes-prod.csv'), 'id,label\nlegacy,Original\n');
  const target = restoreTarget({
    chatHistory: 1,
    schemeEntries: 1,
    schemes_embeddings: 1,
    userFeedback: 1,
    userQuery: 1,
  });

  await importAllCollections(target.db, { directory });
  assert.deepEqual(target.writes, [
    { ref: { name: 'schemes', id: 'legacy' }, data: { label: 'Original' } },
  ]);
});
