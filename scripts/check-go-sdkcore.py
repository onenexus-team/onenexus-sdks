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
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/onenexus-team/onenexus-sdks/go/packages/sdkcore"
)

func TestInstalledSdkCoreSmoke(t *testing.T) {
	var server *httptest.Server
	var gotBearer string
	server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/.well-known/openid-configuration":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"issuer":         server.URL,
				"token_endpoint": server.URL + "/oauth/token",
			})
		case "/oauth/token":
			_ = json.NewEncoder(w).Encode(map[string]any{
				"access_token": "installed-sdkcore-token",
				"token_type":   "Bearer",
				"expires_in":   120,
			})
		case "/ping":
			gotBearer = r.Header.Get("Authorization")
			w.WriteHeader(http.StatusOK)
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	catalog, err := sdkcore.DefaultServiceCatalog().WithInsecureHTTP(
		"internal-svc",
		"http://internal-svc.cluster.local:8080/",
	)
	if err != nil {
		t.Fatalf("WithInsecureHTTP failed: %v", err)
	}

	sdk, err := sdkcore.New(sdkcore.Options{Endpoints: catalog})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}
	defer sdk.CloseIdleConnections()

	resolved, err := sdk.ResolveEndpoint("internal-svc", sdkcore.ResolveEndpointOptions{})
	if err != nil || resolved != "http://internal-svc.cluster.local:8080" {
		t.Fatalf("ResolveEndpoint = (%q, %v)", resolved, err)
	}

	wi, err := sdk.NewWorkloadIdentityCredentials(sdkcore.WorkloadIdentityConfig{
		OIDCOptions: sdkcore.OIDCOptions{Issuer: server.URL},
		SubjectTokenProvider: func(context.Context) (string, error) {
			return "svid-token", nil
		},
	})
	if err != nil {
		t.Fatalf("NewWorkloadIdentityCredentials failed: %v", err)
	}
	authClient, err := sdk.AuthorizedClient(server.URL, wi)
	if err != nil {
		t.Fatalf("AuthorizedClient failed: %v", err)
	}
	resp, err := authClient.Get(server.URL + "/ping")
	if err != nil {
		t.Fatalf("AuthorizedClient.Get failed: %v", err)
	}
	resp.Body.Close()
	if gotBearer != "Bearer installed-sdkcore-token" {
		t.Fatalf("Authorization = %q, want %q", gotBearer, "Bearer installed-sdkcore-token")
	}

	ecKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("GenerateKey failed: %v", err)
	}
	pk, err := sdk.NewPrivateKeyJWTCredentials(sdkcore.PrivateKeyJWTConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer:   server.URL,
			ClientID: "smoke-client",
		},
		SigningKey: &sdkcore.SigningKey{
			KeyID:  "smoke-kid",
			Signer: ecKey,
		},
	})
	if err != nil {
		t.Fatalf("NewPrivateKeyJWTCredentials failed: %v", err)
	}
	tok2, err := pk.Token(context.Background())
	if err != nil || tok2.Value != "installed-sdkcore-token" {
		t.Fatalf("pk.Token = (%+v, %v)", tok2, err)
	}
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
