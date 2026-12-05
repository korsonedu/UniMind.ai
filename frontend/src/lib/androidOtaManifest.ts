interface AndroidOtaManifest {
  appId: string;
  nativeBuild: string;
  sequence: number;
  revision: string;
  sha256: string;
}

const decodeBase64 = (value: string) => Uint8Array.from(atob(value), char => char.charCodeAt(0));

export async function verifyAndroidOtaManifest(
  envelope: { payload?: unknown; signature?: unknown },
  publicKey: string,
  appId: string,
  nativeBuild: string,
): Promise<AndroidOtaManifest | null> {
  if (!envelope || typeof envelope.payload !== 'string' || envelope.payload.length > 2048
    || typeof envelope.signature !== 'string' || envelope.signature.length !== 88) return null;

  const payload = decodeBase64(envelope.payload);
  const signature = decodeBase64(envelope.signature);
  const key = await crypto.subtle.importKey('spki', decodeBase64(publicKey), { name: 'ECDSA', namedCurve: 'P-256' }, false, ['verify']);
  if (!await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key, signature, payload)) return null;

  const manifest: AndroidOtaManifest = JSON.parse(new TextDecoder().decode(payload));
  if (!manifest || manifest.appId !== appId || manifest.nativeBuild !== nativeBuild
    || !Number.isSafeInteger(manifest.sequence) || manifest.sequence < 1
    || typeof manifest.revision !== 'string' || !/^[a-f0-9]{40}$/.test(manifest.revision)
    || typeof manifest.sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(manifest.sha256)) return null;
  return manifest;
}
