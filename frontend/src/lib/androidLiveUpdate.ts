import { App } from '@capacitor/app';
import { CapacitorHttp } from '@capacitor/core';
import { Preferences } from '@capacitor/preferences';
import { CapacitorUpdater } from '@capgo/capacitor-updater';
import { APP_BUILD } from '@/constants/version';
import { getServerOrigin, PRODUCTION_ORIGIN } from './serverConfig';
import { verifyAndroidOtaManifest } from './androidOtaManifest';
import { publicKey } from './androidOtaPublicKey.json';

let started = false;

export async function startAndroidLiveUpdate() {
  if (started) return;
  started = true;
  try {
    const { bundle: current } = await CapacitorUpdater.notifyAppReady();
    if (getServerOrigin() !== PRODUCTION_ORIGIN) return;

    const app = await App.getInfo();
    if (!/^\d+$/.test(app.build)) return;
    const base = `${PRODUCTION_ORIGIN}/static/android/ota/${app.build}`;
    const response = await CapacitorHttp.get({ url: `${base}/latest.json`, responseType: 'json',
      params: { t: String(Date.now()) }, disableRedirects: true, connectTimeout: 5_000, readTimeout: 5_000 });
    if (response.status !== 200) return;
    const manifest = await verifyAndroidOtaManifest(response.data, publicKey, app.id, app.build);
    if (!manifest || manifest.revision.slice(0, 7) === APP_BUILD) return;

    const version = `${app.version}-ota.${manifest.sequence}`;
    const preferenceKey = `unimind:android-ota:${app.build}`;
    const { value } = await Preferences.get({ key: preferenceKey });
    if (Number(value) >= manifest.sequence || current.version === version
      || (await CapacitorUpdater.getNextBundle())?.version === version) return;

    const bundle = await CapacitorUpdater.download({ url: `${base}/bundle-${manifest.sha256}.zip`,
      version, checksum: manifest.sha256 });
    // Keep a failed activation from retrying the same release after rollback.
    await Preferences.set({ key: preferenceKey, value: String(manifest.sequence) });
    try {
      await CapacitorUpdater.next({ id: bundle.id });
    } catch (error) {
      await Preferences.set({ key: preferenceKey, value: value ?? '0' });
      throw error;
    }
  } catch (error) {
    console.warn('Android web bundle update deferred', error);
  }
}
