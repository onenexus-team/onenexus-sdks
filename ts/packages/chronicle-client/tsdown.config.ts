import { defineConfig } from 'tsdown';

export default defineConfig({
    entry: { index: 'src/index.ts' },
    outDir: 'dist',
    format: ['esm'],
    platform: 'neutral',
    fixedExtension: false,
    target: 'es2022',
    dts: true,
    clean: true,
    sourcemap: true,
    treeshake: true,
    failOnWarn: true,
    // Keep shared runtime packages external so credentials, transport, and
    // Kiota abstractions live in one place at runtime.
    deps: {
        neverBundle: ['@onenexus-team/sdk-core', '@microsoft/kiota-abstractions'],
    },
});
