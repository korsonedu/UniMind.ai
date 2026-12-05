import type { CapacitorConfig } from '@capacitor/cli';
import type {} from '@capgo/capacitor-updater';

const config: CapacitorConfig = {
  appId: 'com.korsonedu.unimind',
  appName: 'UniMind',
  webDir: 'dist',
  plugins: {
    CapacitorUpdater: { autoUpdate: false, statsUrl: '', updateUrl: '', appReadyTimeout: 30_000 },
    SystemBars: { insetsHandling: 'css', initialViewportFitValueHint: 'cover', style: 'LIGHT' },
  },
  server: {
    androidScheme: 'http',
    cleartext: true,
  },
};

export default config;
