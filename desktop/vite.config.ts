import { defineConfig } from 'vite'

// The chart renderer is shared by every analytical chart. Keep it out of the market
// entry and cached independently of the analytics views and chart configuration.
export default defineConfig({
  build: {
    rollupOptions: {
      output: {
        onlyExplicitManualChunks: true,
        manualChunks(id) {
          if (id.includes('/node_modules/zrender/')) return 'chart-renderer'
        },
      },
    },
  },
})
