import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({base:'/chat/',plugins:[react()],
  // Vite would inline KaTeX's smallest font as a data: URL, which the page's CSP blocks.
  build:{assetsInlineLimit:0},
  server:{proxy:{'/v1':{target:process.env.HARNESS_DEV_TARGET || 'http://127.0.0.1:8200',changeOrigin:true}}}});
