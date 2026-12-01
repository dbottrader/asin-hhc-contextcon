// Generate one genuine Pocket Pal sealed turn using Pal's own seal core,
// extracted verbatim from the shipped index.html (the same extraction the
// Pal test suite uses). Output: turn envelope JSON + the node pubkey.
import { readFileSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const html = readFileSync(join(here, '..', '..', '..', 'pocket-pal', 'index.html'), 'utf8');
function extract(tag) {
  const re = new RegExp('// ' + tag + '-BEGIN([\\s\\S]*?)// ' + tag + '-END');
  const m = html.match(re);
  if (!m) throw new Error('core block not found: ' + tag);
  return m[1].slice(m[1].indexOf('\n') + 1);
}
const coreSrc = extract('SEAL-CORE') + '\n' + extract('SENSE-CORE') + `
globalThis.__T = { canonical, sealEnvelope, verifyEnvelope, palGenerateKey, GLYPHS };
`;
const coreFile = join(tmpdir(), 'pal-core-node.mjs');
writeFileSync(coreFile, coreSrc);
await import(pathToFileURL(coreFile).href);
const T = globalThis.__T;

const { alg, keyPair } = await T.palGenerateKey();
const pub = await crypto.subtle.exportKey('jwk', keyPair.publicKey);
const header = { v: 'PAL-SEAL-1', seq: 1, epoch: Math.floor(Date.now() / 1000),
                 mode: 'record', glyph: T.GLYPHS.record, cards: ['hhc'], prev: 'GENESIS', alg };
const body = { user: 'What is HHC and when did it go live?',
               pal: 'HHC is the utility credit of ASIN-HHC, paid as the reward for verified work - value is adopted through work, not bought as a speculation. It is live on Base via Clanker since 2026-11-12, 1 billion supply. It is never an investment and Pocket Pal never talks about price or promises returns.' };
const env = await T.sealEnvelope(keyPair, alg, pub, header, body);
const v = await T.verifyEnvelope(env);
writeFileSync(process.argv[2], JSON.stringify({ envelope: env, pubkey_jwk: pub, alg, self_verified: v.ok }, null, 1));
console.log('sealed turn written; self-verify:', v.ok);
