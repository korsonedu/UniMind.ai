import { createHash, createPrivateKey, createPublicKey, sign } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';

const [archive, keyPath, nativeBuild, sequenceArg, revision, output] = process.argv.slice(2);
const sequence = Number(sequenceArg);
if (!archive || !keyPath || !output || !/^[1-9]\d*$/.test(nativeBuild)
  || !Number.isSafeInteger(sequence) || sequence < 1 || !/^[a-f0-9]{40}$/.test(revision)) {
  throw new Error('Usage: node sign-ota-bundle.mjs <bundle.zip> <private-key.pem> <native-build> <sequence> <git-sha> <output-dir>');
}

const key = createPrivateKey(await readFile(keyPath));
const { publicKey } = JSON.parse(await readFile(new URL('../src/lib/androidOtaPublicKey.json', import.meta.url), 'utf8'));
if (createPublicKey(key).export({ type: 'spki', format: 'der' }).toString('base64') !== publicKey) {
  throw new Error('The signing key does not match the public key embedded in the Android app.');
}

const bytes = await readFile(archive);
const sha256 = createHash('sha256').update(bytes).digest('hex');
const payload = Buffer.from(JSON.stringify({ appId: 'com.korsonedu.unimind', nativeBuild, sequence, revision, sha256 }));
const signature = sign('sha256', payload, { key, dsaEncoding: 'ieee-p1363' });
await mkdir(output, { recursive: true });
await writeFile(join(output, `bundle-${sha256}.zip`), bytes, { flag: 'wx' });
await writeFile(join(output, 'latest.json'), JSON.stringify({
  payload: payload.toString('base64'),
  signature: signature.toString('base64'),
}) + '\n', { flag: 'wx' });
