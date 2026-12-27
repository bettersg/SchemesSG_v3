const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const readline = require('node:readline');
const { pipeline } = require('node:stream/promises');
const { CURRENT_EXPORT, EXPORT_ROOT, MANIFEST_NAME } = require('./export-snapshot-store');

const PRIVATE_STREAM = { encoding: 'utf8', flags: 'wx', mode: 0o600 };
const PRIVATE_FILE = { flag: 'wx', mode: 0o600 };

// CSV-escape a single field value.
function csvEscape(value) {
  if (value === null || value === undefined) return '';
  let s = value;
  if (typeof s === 'object') {
    try { s = JSON.stringify(s); } catch (e) { s = '[Object]'; }
  } else {
    s = String(s);
  }
  if (/[",\n\r]/.test(s)) {
    return '"' + s.replace(/"/g, '""') + '"';
  }
  return s;
}

// Sample the first doc for field types + list subcollections (no bulk data).
async function getCollectionStructure(collection) {
  const structure = { fields: {}, collections: {} };
  const snapshot = await collection.limit(1).get();
  if (!snapshot.empty) {
    const sampleDoc = snapshot.docs[0].data();
    for (const [key, value] of Object.entries(sampleDoc)) {
      structure.fields[key] = typeof value;
    }
    const subcollections = await snapshot.docs[0].ref.listCollections();
    for (const sub of subcollections) {
      structure.collections[sub.id] = await getCollectionStructure(sub);
    }
  }
  return structure;
}

// Stream every doc in a collection to an NDJSON file. Returns { count, headers }.
// NDJSON (one JSON object per line) avoids both the V8 max-string-length limit
// and unbounded heap growth that a single JSON.stringify of the whole
// collection would hit.
async function streamCollectionToNdjson(collection, ndjsonPath) {
  const headers = new Set(['id']);
  let count = 0;

  await pipeline(
    collection.stream(),
    async function* (documents) {
      for await (const doc of documents) {
        const data = doc.data();
        Object.keys(data).forEach(k => headers.add(k));
        yield JSON.stringify({ id: doc.id, data }) + '\n';
        count++;
        if (count % 5000 === 0) console.log(`    ...${count} docs`);
      }
    },
    fs.createWriteStream(ndjsonPath, PRIVATE_STREAM),
  );
  return { count, headers };
}

// Build a CSV from the local NDJSON file (no re-query, bounded memory).
async function ndjsonToCsv(ndjsonPath, csvPath, headersSet) {
  const headers = Array.from(headersSet).sort((a, b) => {
    if (a === 'id') return -1;
    if (b === 'id') return 1;
    return a.localeCompare(b);
  });

  await pipeline(
    fs.createReadStream(ndjsonPath, { encoding: 'utf8' }),
    async function* (input) {
      yield headers.map(csvEscape).join(',') + '\n';
      const lines = readline.createInterface({ input, crlfDelay: Infinity });
      try {
        for await (const line of lines) {
          if (!line) continue;
          const { id, data } = JSON.parse(line);
          const row = { id, ...data };
          yield headers.map(h => Object.hasOwn(row, h) ? csvEscape(row[h]) : '').join(',') + '\n';
        }
      } finally {
        lines.close();
      }
    },
    fs.createWriteStream(csvPath, PRIVATE_STREAM),
  );
  return headers.length;
}

async function exportStructure(db, root = EXPORT_ROOT) {
  await fsp.mkdir(root, { recursive: true, mode: 0o700 });
  const directory = await fsp.mkdtemp(path.join(root, 'snapshot-'));
  try {
    const collections = await db.listCollections();
    const manifest = Object.create(null);

    for (const collection of collections) {
      const id = collection.id;
      console.log(`\nExporting collection '${id}'...`);

      // Sample-based structure (small).
      const structure = await getCollectionStructure(collection);
      const structurePath = path.join(directory, `firestore-${id}-prod-structure.json`);
      await fsp.writeFile(structurePath, JSON.stringify(structure, null, 2), PRIVATE_FILE);

      // Full data → NDJSON (memory-safe, no string-length cap).
      const ndjsonPath = path.join(directory, `firestore-${id}-prod.ndjson`);
      const { count, headers } = await streamCollectionToNdjson(collection, ndjsonPath);
      console.log(`  ${count} docs -> ${ndjsonPath}`);

      // CSV derived from the NDJSON.
      const csvPath = path.join(directory, `firestore-${id}-prod.csv`);
      const csvCols = await ndjsonToCsv(ndjsonPath, csvPath, headers);
      console.log(`  ${count} rows -> ${csvPath}`);

      manifest[id] = { documentCount: count, columns: csvCols };
    }

    await fsp.writeFile(path.join(directory, MANIFEST_NAME), JSON.stringify(manifest, null, 2), PRIVATE_FILE);

    // Switch readers to the new snapshot only after every file is closed.
    const pointer = path.join(directory, CURRENT_EXPORT);
    await fsp.writeFile(pointer, path.basename(directory) + '\n', PRIVATE_FILE);
    await fsp.rename(pointer, path.join(root, CURRENT_EXPORT));
  } catch (error) {
    await fsp.rm(directory, { recursive: true, force: true }).catch(cleanup => {
      console.error('Could not remove the incomplete export:', cleanup.message);
    });
    throw error;
  }
  return directory;
}

async function main() {
  const admin = require('firebase-admin');
  const serviceAccount = require('../prod-creds.json');
  const app = admin.initializeApp({ credential: admin.credential.cert(serviceAccount) });
  try {
    const directory = await exportStructure(admin.firestore(app));
    console.log(`\nPublished Firestore export at ${directory}`);
  } finally {
    await app.delete();
  }
}

if (require.main === module) {
  main().catch(error => {
    console.error('Export failed:', error);
    process.exitCode = 1;
  });
}

module.exports = { exportStructure };
