const admin = require('firebase-admin');
const fs = require('fs');
const fsp = require('fs/promises');
const path = require('path');
const readline = require('readline');

// Initialize Firebase Admin with prod credentials
const serviceAccount = require('../prod-creds.json');

admin.initializeApp({
  credential: admin.credential.cert(serviceAccount),
  // databaseURL: "https://schemessg-v3-dev.firebaseio.com"
});

const db = admin.firestore();

// Write a line to a stream, awaiting 'drain' when the buffer is full so memory
// stays bounded regardless of collection size.
function writeLine(stream, line) {
  if (stream.write(line)) return Promise.resolve();
  return new Promise(resolve => stream.once('drain', resolve));
}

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
  const out = fs.createWriteStream(ndjsonPath, { encoding: 'utf8' });
  const headers = new Set(['id']);
  let count = 0;

  await new Promise((resolve, reject) => {
    const stream = collection.stream();
    stream.on('data', async (doc) => {
      stream.pause();
      try {
        const data = doc.data();
        Object.keys(data).forEach(k => headers.add(k));
        await writeLine(out, JSON.stringify({ id: doc.id, data }) + '\n');
        count++;
        if (count % 5000 === 0) console.log(`    ...${count} docs`);
        stream.resume();
      } catch (e) {
        reject(e);
      }
    });
    stream.on('end', resolve);
    stream.on('error', reject);
  });

  await new Promise((resolve, reject) => out.end(err => err ? reject(err) : resolve()));
  return { count, headers };
}

// Build a CSV from the local NDJSON file (no re-query, bounded memory).
async function ndjsonToCsv(ndjsonPath, csvPath, headersSet) {
  const headers = Array.from(headersSet).sort((a, b) => {
    if (a === 'id') return -1;
    if (b === 'id') return 1;
    return a.localeCompare(b);
  });

  const out = fs.createWriteStream(csvPath, { encoding: 'utf8' });
  await writeLine(out, headers.map(csvEscape).join(',') + '\n');

  const rl = readline.createInterface({
    input: fs.createReadStream(ndjsonPath, { encoding: 'utf8' }),
    crlfDelay: Infinity,
  });
  for await (const line of rl) {
    if (!line) continue;
    const { id, data } = JSON.parse(line);
    const row = { id, ...data };
    await writeLine(out, headers.map(h => csvEscape(row[h])).join(',') + '\n');
  }
  await new Promise((resolve, reject) => out.end(err => err ? reject(err) : resolve()));
  return headers.length;
}

async function exportStructure() {
  try {
    const collections = await db.listCollections();
    const manifest = {};

    for (const collection of collections) {
      const id = collection.id;
      console.log(`\nExporting collection '${id}'...`);

      // Sample-based structure (small).
      const structure = await getCollectionStructure(collection);
      const structurePath = path.join(__dirname, `firestore-${id}-prod-structure.json`);
      await fsp.writeFile(structurePath, JSON.stringify(structure, null, 2));

      // Full data → NDJSON (memory-safe, no string-length cap).
      const ndjsonPath = path.join(__dirname, `firestore-${id}-prod.ndjson`);
      const { count, headers } = await streamCollectionToNdjson(collection, ndjsonPath);
      console.log(`  ${count} docs -> ${ndjsonPath}`);

      // CSV derived from the NDJSON.
      let csvCols = 0;
      if (count > 0) {
        const csvPath = path.join(__dirname, `firestore-${id}-prod.csv`);
        csvCols = await ndjsonToCsv(ndjsonPath, csvPath, headers);
        console.log(`  ${count} rows -> ${csvPath}`);
      }

      manifest[id] = { documentCount: count, columns: csvCols };
    }

    const manifestPath = path.join(__dirname, 'firestore-prod-manifest.json');
    await fsp.writeFile(manifestPath, JSON.stringify(manifest, null, 2));
    console.log(`\nManifest written to ${manifestPath}`);
    console.log('Done.');
    process.exit(0);
  } catch (error) {
    console.error('Export failed:', error);
    process.exit(1);
  }
}

exportStructure();
