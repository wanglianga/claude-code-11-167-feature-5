import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发模式：5173 端口，/api 代理到 FastAPI 8000。
// 生产/交付模式：npm run build 后由 FastAPI 直接托管 dist（Docker 单容器）。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    host: '0.0.0.0',
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 2000,
  },
})
