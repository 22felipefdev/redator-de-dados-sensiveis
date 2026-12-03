import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import { defineConfig, type ProxyOptions } from 'vite';

const alvoApi = process.env.API_URL || process.env.VITE_API_URL || 'http://api:8000';

function injetarCredencial(
    proxy: Parameters<NonNullable<ProxyOptions['configure']>>[0],
): void {
    proxy.on('proxyReq', (proxyReq) => {
        const token = process.env.API_AUTH_TOKEN;
        if (token) proxyReq.setHeader('Authorization', `Bearer ${token}`);
    });
}

const proxyApi = (): ProxyOptions => ({
    target: alvoApi.replace(/\/$/, ''),
    changeOrigin: true,
    configure: injetarCredencial,
    proxyTimeout: 120_000,
});

export default defineConfig({
    plugins: [react()],
    resolve: {
        alias: {
            '@': fileURLToPath(new URL('./src', import.meta.url)),
        },
    },
    server: {
        host: '0.0.0.0',
        port: 5173,
        proxy: {
            '/api': proxyApi(),
        },
    },
    preview: {
        proxy: {
            '/api': proxyApi(),
        },
    },
});
