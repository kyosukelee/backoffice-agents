import react from '@vitejs/plugin-react';
import { defineConfig } from 'vite';

// production：AWSに置く本番の画面。それ以外（npm run dev、build:demo）：AWSにつながない見本版
export default defineConfig(({ mode }) => {
  const demo = mode !== 'production';
  return {
    plugins: [react()],
    base: demo ? './' : '/',            // 見本版はどのフォルダに置いても動く
    publicDir: demo ? 'public-demo' : 'public',
    build: { assetsInlineLimit: 0, outDir: demo ? 'dist-demo' : 'dist' },
  };
});
