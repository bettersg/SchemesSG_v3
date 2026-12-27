const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const { pipeline } = require('node:stream/promises');
const { parseArgs } = require('node:util');
const csv = require('csv-parser');
const { readPublishedExport } = require('./export-snapshot-store');

// Collections to import: name, CSV file, and fields that need JSON.parse()
const COLLECTIONS = [
  {
    collectionName: 'schemes',
    csvFile: 'firestore-schemes-prod.csv',
    jsonFields: [],
  },
  {
    collectionName: 'chatHistory',
    csvFile: 'firestore-chatHistory-prod.csv',
    jsonFields: ['messages', 'metadata', 'versions'],
  },
  {
    collectionName: 'schemeEntries',
    csvFile: 'firestore-schemeEntries-prod.csv',
    jsonFields: [],
  },
  {
    collectionName: 'schemes_embeddings',
    csvFile: 'firestore-schemes_embeddings-prod.csv',
    jsonFields: ['embedding'],
  },
  {
    collectionName: 'userFeedback',
    csvFile: 'firestore-userFeedback-prod.csv',
    jsonFields: [],
  },
  {
    collectionName: 'userQuery',
    csvFile: 'firestore-userQuery-prod.csv',
    jsonFields: ['schemes_response'],
  },
];

function parseField(value, isJson) {
  if (!isJson || !value) return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

async function readCsv(filePath) {
  const rows = [];
  await pipeline(fs.createReadStream(filePath), csv(), async parsed => {
    for await (const row of parsed) rows.push(row);
  });
  return rows;
}

async function importCollection(db, { collectionName, csvFile, jsonFields, filePath, documentCount }) {
  console.log(`\n--- Collection: ${collectionName} ---`);

  // Check again in case data was added after preflight.
  const countSnap = await db.collection(collectionName).count().get();
  const existingCount = countSnap.data().count;
  if (existingCount > 0) {
    console.log(`  ${existingCount} documents found, skipping import.`);
    return;
  }
  console.log(`  Collection empty, proceeding with import.`);

  const rows = await readCsv(filePath);
  if (documentCount !== undefined && rows.length !== documentCount) {
    throw new Error(`${csvFile} has ${rows.length} rows, expected ${documentCount}.`);
  }
  console.log(`  Read ${rows.length} rows from ${csvFile}`);

  const jsonFieldSet = new Set(jsonFields);
  let batch = db.batch();
  let batchCount = 0;
  let totalImported = 0;

  for (const row of rows) {
    const { id, ...fields } = row;
    if (!id) {
      console.warn(`  Skipping row with missing id: ${JSON.stringify(row).slice(0, 80)}`);
      continue;
    }

    const data = {};
    for (const [key, value] of Object.entries(fields)) {
      data[key] = parseField(value, jsonFieldSet.has(key));
    }

    const ref = db.collection(collectionName).doc(id);
    batch.set(ref, data);
    batchCount++;
    totalImported++;

    if (batchCount === 500) {
      await batch.commit();
      console.log(`  Committed batch of 500 (total so far: ${totalImported})`);
      batch = db.batch();
      batchCount = 0;
    }
  }

  if (batchCount > 0) {
    await batch.commit();
    console.log(`  Committed final batch of ${batchCount}`);
  }

  console.log(`  Done. Imported ${totalImported} documents into '${collectionName}'.`);
}

async function importAllCollections(db, { directory, manifest }) {
  console.log('Starting production Firestore import...');
  console.log('NOTE: Ensure the Firestore database has been re-enabled before running this script.\n');

  const pending = [];
  for (const config of COLLECTIONS) {
    const { collectionName, csvFile } = config;
    // A collection absent from the completed source snapshot has no rows to restore.
    if (manifest && !Object.hasOwn(manifest, collectionName)) continue;

    const count = await db.collection(collectionName).count().get();
    const existingCount = count.data().count;
    if (existingCount > 0) {
      console.log(`  ${existingCount} documents found in '${collectionName}', skipping import.`);
      continue;
    }

    const documentCount = manifest?.[collectionName]?.documentCount;
    if (manifest && (!Number.isSafeInteger(documentCount) || documentCount < 0)) {
      throw new Error(`The export manifest has an invalid count for '${collectionName}'.`);
    }
    const filePath = path.join(directory, csvFile);
    if (!(await fsp.stat(filePath)).isFile()) {
      throw new Error(`Expected a CSV file at ${filePath}.`);
    }
    await fsp.access(filePath, fs.constants.R_OK);
    pending.push({ ...config, filePath, documentCount });
  }

  for (const job of pending) {
    try {
      await importCollection(db, job);
    } catch (err) {
      throw new Error(`Could not import '${job.collectionName}'.`, { cause: err });
    }
  }

  console.log('\nAll collections imported successfully.');
}

async function main() {
  const { values } = parseArgs({ options: { 'export-dir': { type: 'string' } } });
  const source = values['export-dir'] === undefined
    ? await readPublishedExport()
    : { directory: path.resolve(values['export-dir']) };
  console.log(`Reading Firestore export from ${source.directory}`);

  const admin = require('firebase-admin');
  const serviceAccount = require('../prod-creds.json');
  const app = admin.initializeApp({ credential: admin.credential.cert(serviceAccount) });
  try {
    const db = admin.firestore(app);
    db.settings({ ignoreUndefinedProperties: true, timestampsInSnapshots: true });
    await importAllCollections(db, source);
  } finally {
    await app.delete();
  }
}

if (require.main === module) {
  main().catch(error => {
    console.error('Import failed:', error);
    process.exitCode = 1;
  });
}

module.exports = { importAllCollections };
