#!/usr/bin/env python3
"""Source/race checks and independently installed Go sdkcore module verification."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("go_release", ROOT / "scripts/go-module-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

CONSUMER_SMOKE_TEST = """package consumer_test

import (
\t"context"
\t"crypto/ecdsa"
\t"crypto/elliptic"
\t"crypto/rand"
\t"encoding/json"
\t"net/http"
\t"net/http/httptest"
\t"testing"

\t"github.com/onenexus-team/onenexus-sdks/go/packages/sdkcore"
)

func TestInstalledSdkCoreSmoke(t *testing.T) {
\tvar server *httptest.Server
\tvar gotBearer string
\tserver = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
\t\tw.Header().Set("Content-Type", "application/json")
\t\tswitch r.URL.Path {
\t\tcase "/.well-known/openid-configuration":
\t\t\t_ = json.NewEncoder(w).Encode(map[string]any{
\t\t\t\t"issuer":         server.URL,
\t\t\t\t"token_endpoint": server.URL + "/oauth/token",
\t\t\t})
\t\tcase "/oauth/token":
\t\t\t_ = json.NewEncoder(w).Encode(map[string]any{
\t\t\t\t"access_token": "installed-sdkcore-token",
\t\t\t\t"token_type":   "Bearer",
\t\t\t\t"expires_in":   120,
\t\t\t})
\t\tcase "/ping":
\t\t\tgotBearer = r.Header.Get("Authorization")
\t\t\tw.WriteHeader(http.StatusOK)
\t\tdefault:
\t\t\thttp.NotFound(w, r)
\t\t}
\t}))
\tdefer server.Close()

\tcatalog, err := sdkcore.DefaultServiceCatalog().WithInsecureHTTP(
\t\t"internal-svc",
\t\t"http://internal-svc.cluster.local:8080/",
\t)
\tif err != nil {
\t\tt.Fatalf("WithInsecureHTTP failed: %v", err)
\t}

\tsdk, err := sdkcore.New(sdkcore.Options{Endpoints: catalog})
\tif err != nil {
\t\tt.Fatalf("sdkcore.New failed: %v", err)
\t}
\tdefer sdk.CloseIdleConnections()

\tresolved, err := sdk.ResolveEndpoint("internal-svc", sdkcore.ResolveEndpointOptions{})
\tif err != nil || resolved != "http://internal-svc.cluster.local:8080" {
\t\tt.Fatalf("ResolveEndpoint = (%q, %v)", resolved, err)
\t}

\twi, err := sdk.NewWorkloadIdentityCredentials(sdkcore.WorkloadIdentityConfig{
\t\tOIDCOptions: sdkcore.OIDCOptions{Issuer: server.URL},
\t\tSubjectTokenProvider: func(context.Context) (string, error) {
\t\t\treturn "svid-token", nil
\t\t},
\t})
\tif err != nil {
\t\tt.Fatalf("NewWorkloadIdentityCredentials failed: %v", err)
\t}
\tresp, err := sdk.AuthorizedClient(wi).Get(server.URL + "/ping")
\tif err != nil {
\t\tt.Fatalf("AuthorizedClient.Get failed: %v", err)
\t}
\tresp.Body.Close()
\tif gotBearer != "Bearer installed-sdkcore-token" {
\t\tt.Fatalf("Authorization = %q, want %q", gotBearer, "Bearer installed-sdkcore-token")
\t}

\tecKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
\tif err != nil {
\t\tt.Fatalf("GenerateKey failed: %v", err)
\t}
\tpk, err := sdk.NewPrivateKeyJWTCredentials(sdkcore.PrivateKeyJWTConfig{
\t\tOIDCOptions: sdkcore.OIDCOptions{
\t\t\tIssuer:   server.URL,
\t\t\tClientID: "smoke-client",
\t\t},
\t\tSigningKey: &sdkcore.SigningKey{
\t\t\tKeyID:  "smoke-kid",
\t\t\tSigner: ecKey,
\t\t},
\t})
\tif err != nil {
\t\tt.Fatalf("NewPrivateKeyJWTCredentials failed: %v", err)
\t}
\ttok2, err := pk.Token(context.Background())
\tif err != nil || tok2.Value != "installed-sdkcore-token" {
\t\tt.Fatalf("pk.Token = (%+v, %v)", tok2, err)
\t}
}
"""


def run(args, *, cwd=ROOT, env=None, capture=False, success=True):
    result = subprocess.run(args, cwd=cwd, env=env, text=True, capture_output=capture, timeout=300)
    if (result.returncode == 0) != success:
        raise RuntimeError("validation command returned unexpected status: " + str(args[:3]))
    return result


def main():
    out = ROOT / ".artifacts/go-sdkcore"
    out.mkdir(parents=True, exist_ok=True)
    sdk = os.environ.get("SDK_PACKAGE_VERSION", (ROOT / "VERSION").read_text().strip())
    module_root = ROOT / release.resolve_module_path("sdkcore")
    env = {**os.environ, "GOTOOLCHAIN": "local"}
    with tempfile.TemporaryDirectory(prefix="onenexus-go-sdkcore-check-") as temp:
        temp = Path(temp)
        source_env = {**env, "GOWORK": "off"}
        go_files = [str(p) for p in module_root.rglob("*.go")]
        if run(["gofmt", "-l", *go_files], capture=True).stdout.strip():
            raise ValueError("go_formatting_required")
        run(["go", "vet", "-mod=readonly", "./..."], cwd=module_root, env=source_env)
        run(["go", "test", "-mod=readonly", "-race", "-count=1", "./..."], cwd=module_root, env=source_env)

        # Serve the real sdkcore module ZIP from a private local proxy with GOPROXY=...,off
        # to prove zero third-party dependencies are required.
        proxy = temp / "proxy"
        module_path, _ = release.identity(sdk, module="sdkcore")
        entry = proxy / module_path / "@v"
        entry.mkdir(parents=True)
        (entry / f"v{sdk}.zip").write_bytes(release.archive(sdk, module="sdkcore"))
        (entry / f"v{sdk}.mod").write_bytes((module_root / "go.mod").read_bytes())
        (entry / f"v{sdk}.info").write_text(json.dumps({"Version": "v" + sdk, "Time": "2000-01-01T00:00:00Z"}))
        (entry / "list").write_text("v" + sdk + "\n")

        consumer = temp / "consumer"
        consumer.mkdir()
        (consumer / "go.mod").write_text(
            "module example.com/installed-sdkcore-consumer\n\ngo 1.26.0\nrequire " + module_path + " v" + sdk + "\n"
        )
        (consumer / "sdkcore_consumer_test.go").write_text(CONSUMER_SMOKE_TEST)

        installed_env = {
            **env,
            "GOWORK": "off",
            "GOMODCACHE": str(temp / "module-cache"),
            "GOPROXY": proxy.as_uri() + ",off",
            "GONOPROXY": "none",
            "GONOSUMDB": release.PREFIX + "*",
        }
        run(["go", "mod", "tidy"], cwd=consumer, env=installed_env)
        resolved = run(["go", "list", "-m", "-json", "all"], cwd=consumer, env=installed_env, capture=True).stdout
        if '"Replace"' in resolved:
            raise ValueError("installed_test_used_source_override")
        (out / "installed-modules.json").write_text(resolved)
        run(["go", "test", "-mod=readonly", "-race", "-count=1", "./..."], cwd=consumer, env=installed_env)

    archive = out / f"sdkcore-go-v{sdk}.zip"
    archive.write_bytes(release.archive(sdk, module="sdkcore"))
    release.verify(sdk, archive, module="sdkcore")
    print("PASS: Go sdkcore source, offline installed module, and race tests. " + str(out))


if __name__ == "__main__":
    main()
