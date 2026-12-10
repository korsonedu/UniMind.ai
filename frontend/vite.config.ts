import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { VitePWA } from 'vite-plugin-pwa'
import { execSync } from 'child_process'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const { version } = JSON.parse(readFileSync(new URL('./package.json', import.meta.url), 'utf8'))

function getBuild(): string {
  const revision = process.env.UNIMIND_BUILD_REVISION?.trim()
  if (revision) return revision.slice(0, 7)

  try {
    const commit = execSync('git rev-parse --short HEAD', { encoding: 'utf8' }).trim()
    const dirty = execSync('git diff HEAD --name-only', { encoding: 'utf8' }).trim()
    return `${commit}${dirty ? '-dirty' : ''}`
  } catch {
    return 'unknown'
  }
}

const API_TARGET = process.env.UNIMIND_API_TARGET || 'http://127.0.0.1:8000'
const apiTarget = new URL(API_TARGET)
const localApiTarget = ['http:', 'https:'].includes(apiTarget.protocol)
  && ['127.0.0.1', 'localhost', '[::1]'].includes(apiTarget.hostname)
  && !apiTarget.username && !apiTarget.password

// https://vite.dev/config/
export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      strategies: 'injectManifest',
      srcDir: 'src',
      filename: 'sw.ts',
      injectManifest: {
        globPatterns: [
          'index.html',
          'manifest*.webmanifest',
          'assets/*.{js,css}',
          'assets/*.woff2',
          'pwa-192x192.png',
          'pwa-512x512.png',
          'apple-touch-icon.png',
          'unimind_logo_small.png',
        ],
      },
      manifest: {
        lang: 'zh-CN',
        name: 'UniMind',
        short_name: 'UniMind',
        description: 'AI 驱动的智能学习助手',
        theme_color: '#1a1a2e',
        background_color: '#ffffff',
        display: 'standalone',
        scope: '/',
        start_url: '/',
        icons: [
          { src: 'pwa-192x192.png', sizes: '192x192', type: 'image/png' },
          { src: 'pwa-512x512.png', sizes: '512x512', type: 'image/png' },
        ],
      },
    }),
  ],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    proxy: {
      '/dsh-m0': {
        target: 'http://127.0.0.1:8791',
        rewrite: route => route.replace(/^\/dsh-m0/, ''),
      },
      '^/api/': {
        target: API_TARGET,
        changeOrigin: true,
      },
      '/media': {
        target: API_TARGET,
        changeOrigin: true,
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: {
          'vendor-react': ['react', 'react-dom', 'react-router-dom'],
          'vendor-katex': ['katex'],
          'vendor-clsx': ['clsx'],
          'vendor-recharts': ['recharts'],
          'vendor-radix': [
            '@radix-ui/react-dialog',
            '@radix-ui/react-dropdown-menu',
            '@radix-ui/react-select',
            '@radix-ui/react-tabs',
            '@radix-ui/react-tooltip',
            '@radix-ui/react-popover',
          ],
          'vendor-markdown': ['react-markdown', 'remark-gfm', 'remark-math', 'rehype-katex'],
          'vendor-tiptap': [
            '@tiptap/react',
            '@tiptap/starter-kit',
            '@tiptap/extension-bubble-menu',
            '@tiptap/extension-floating-menu',
            '@tiptap/extension-placeholder',
            '@tiptap/extension-underline',
          ],
          'vendor-axios': ['axios'],
        },
      },
    },
  },
  define: {
    __APP_VERSION__: JSON.stringify(version),
    __APP_BUILD__: JSON.stringify(getBuild()),
    'import.meta.env.VITE_LOCAL_CODEX_API_PROXY': JSON.stringify(String(localApiTarget)),
    'import.meta.env.VITE_SECURE_API_PROXY': JSON.stringify(String(localApiTarget || apiTarget.protocol === 'https:')),
  },
})
