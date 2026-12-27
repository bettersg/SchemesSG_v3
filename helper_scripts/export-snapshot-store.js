const fs = require('node:fs/promises');
const path = require('node:path');

const EXPORT_ROOT = path.join(__dirname, '..', 'data', 'firestore-prod');
const CURRENT_EXPORT = 'current';
const MANIFEST_NAME = 'firestore-prod-manifest.json';

async function readPublishedExport(root = EXPORT_ROOT) {
  let snapshot;
  try {
    snapshot = (await fs.readFile(path.join(root, CURRENT_EXPORT), 'utf8')).trim();
  } catch (error) {
    if (error.code === 'ENOENT') {
      throw new Error('No published Firestore export. Use --export-dir to select existing CSV files.', { cause: error });
    }
    throw error;
  }
  if (!/^snapshot-[a-zA-Z0-9]{6}$/.test(snapshot)) {
    throw new Error('The Firestore export pointer is invalid.');
  }
  const directory = path.join(root, snapshot);
  const manifest = JSON.parse(await fs.readFile(path.join(directory, MANIFEST_NAME), 'utf8'));
  if (!manifest || typeof manifest !== 'object' || Array.isArray(manifest)) {
    throw new Error('The Firestore export manifest is invalid.');
  }
  return { directory, manifest };
}

module.exports = { CURRENT_EXPORT, EXPORT_ROOT, MANIFEST_NAME, readPublishedExport };
