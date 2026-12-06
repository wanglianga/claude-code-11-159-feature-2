import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发模式：前端 5173，/api 与文件请求代理到本机 FastAPI 8000。
// 生产/Docker：前端构建产物由 FastAPI 单端口托管，无需代理。
export default defineConfig({
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
})
