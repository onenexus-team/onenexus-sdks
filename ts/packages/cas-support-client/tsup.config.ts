import { defineConfig } from 'tsup';

export default defineConfig({
    entry: { index: 'src/index.ts' },
    outDir: 'dist',
    format: ['esm'],
    target: 'es2022',
    dts: true,
    clean: true,
    sourcemap: true,
    treeshake: true,
    splitting: false,
    // Keep shared runtime packages external so credentials, transport, and
    // Kiota abstractions live in one place at runtime.
    external: ['@onenexus-team/sdk-core', '@microsoft/kiota-abstractions'],
});
