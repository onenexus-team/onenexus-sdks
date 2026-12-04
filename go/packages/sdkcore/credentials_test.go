package sdkcore_test

import (
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"math/big"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/onenexus-team/onenexus-sdks/go/packages/sdkcore"
)

type manualClock struct {
	mu          sync.Mutex
	local       time.Time
	offsetNanos int64
}

func newManualClock(t time.Time) *manualClock {
	return &manualClock{local: t.UTC()}
}

func (c *manualClock) Now() time.Time {
	c.mu.Lock()
	defer c.mu.Unlock()
	return c.local.Add(time.Duration(c.offsetNanos))
}

func (c *manualClock) ObserveServerTime(serverTime time.Time) {
	if serverTime.IsZero() {
		return
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	c.offsetNanos = int64(serverTime.UTC().Sub(c.local))
}

func (c *manualClock) Advance(d time.Duration) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.local = c.local.Add(d)
}

func TestTokenCacheSingleFlightAndCallerCancellation(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))
	cache := sdkcore.NewTokenCache(clock, 30*time.Second)

	started := make(chan struct{})
	release := make(chan struct{})
	var mintCalls atomic.Int32

	mint := func(_ context.Context, _ *sdkcore.TokenGrant) (sdkcore.TokenGrant, error) {
		if mintCalls.Add(1) == 1 {
			close(started)
		}
		<-release
		return sdkcore.TokenGrant{
			AccessToken: sdkcore.AccessToken{
				Value:     "tok-coalesced",
				TokenType: "Bearer",
				ExpiresAt: clock.Now().Add(5 * time.Minute),
				Lifetime:  5 * time.Minute,
			},
		}, nil
	}

	// Start waiter 1 with a cancelable context.
	ctx1, cancel1 := context.WithCancel(context.Background())
	err1Ch := make(chan error, 1)
	go func() {
		_, err := cache.GetOrRefresh(ctx1, mint)
		err1Ch <- err
	}()

	<-started

	// Start 4 other waiters joining the same in-flight refresh.
	var wg sync.WaitGroup
	tokens := make([]string, 4)
	errs := make([]error, 4)
	for i := range 4 {
		wg.Add(1)
		go func(idx int) {
			defer wg.Done()
			tok, err := cache.GetOrRefresh(context.Background(), mint)
			tokens[idx] = tok.Value
			errs[idx] = err
		}(i)
	}

	// Cancel waiter 1; it must unblock with context.Canceled while the shared refresh completes.
	cancel1()
	if err := <-err1Ch; !errors.Is(err, context.Canceled) {
		t.Fatalf("waiter 1 err = %v, want context.Canceled", err)
	}

	close(release)
	wg.Wait()

	if got := mintCalls.Load(); got != 1 {
		t.Fatalf("mintCalls = %d, want 1", got)
	}
	for i := range 4 {
		if errs[i] != nil || tokens[i] != "tok-coalesced" {
			t.Fatalf("waiter %d got (%q, %v), want (tok-coalesced, nil)", i, tokens[i], errs[i])
		}
	}
}

func TestTokenCacheShortLifetimeLeewayAndNoStaleFallback(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))
	cache := sdkcore.NewTokenCache(clock, 30*time.Second)

	// 20s lifetime clamps leeway to 10s (lifetime / 2).
	cache.Seed(sdkcore.TokenGrant{
		AccessToken: sdkcore.AccessToken{
			Value:     "short-lived",
			TokenType: "Bearer",
			ExpiresAt: clock.Now().Add(20 * time.Second),
			Lifetime:  20 * time.Second,
		},
	})

	// At t+5s (15s remaining > 10s clamped leeway), cache hit.
	clock.Advance(5 * time.Second)
	tok, err := cache.GetOrRefresh(context.Background(), func(context.Context, *sdkcore.TokenGrant) (sdkcore.TokenGrant, error) {
		t.Fatal("mint should not run while token is fresh")
		return sdkcore.TokenGrant{}, nil
	})
	if err != nil || tok.Value != "short-lived" {
		t.Fatalf("cache hit = (%q, %v), want short-lived", tok.Value, err)
	}

	// At t+11s (9s remaining <= 10s clamped leeway), refresh triggers; if mint fails, error is returned (never stale token).
	clock.Advance(6 * time.Second)
	boom := errors.New("upstream unavailable")
	if _, err := cache.GetOrRefresh(context.Background(), func(context.Context, *sdkcore.TokenGrant) (sdkcore.TokenGrant, error) {
		return sdkcore.TokenGrant{}, boom
	}); !errors.Is(err, boom) {
		t.Fatalf("failed refresh err = %v, want %v", err, boom)
	}
}

func TestTokenGrantCredentialsStaticAndRefreshRotation(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))

	// Static token returns ErrStaleCredentials once within leeway.
	staticCreds, err := sdkcore.NewStaticTokenCredentials(sdkcore.AccessToken{
		Value:     "static-1",
		ExpiresAt: clock.Now().Add(60 * time.Second),
		Lifetime:  60 * time.Second,
	}, clock, 30*time.Second)
	if err != nil {
		t.Fatalf("NewStaticTokenCredentials failed: %v", err)
	}
	tok, err := staticCreds.Token(context.Background())
	if err != nil || tok.AuthorizationHeader() != "Bearer static-1" {
		t.Fatalf("static token = (%+v, %v)", tok, err)
	}
	clock.Advance(31 * time.Second)
	if _, err := staticCreds.Token(context.Background()); !errors.Is(err, sdkcore.ErrStaleCredentials) {
		t.Fatalf("stale static token err = %v, want ErrStaleCredentials", err)
	}

	// Refreshable token rotates access token and preserves prior refresh_token / id_token / scopes when omitted.
	var refreshCalls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header()["Date"] = nil
		switch r.URL.Path {
		case "/.well-known/openid-configuration":
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"issuer":         "http://" + r.Host,
				"token_endpoint": "http://" + r.Host + "/oauth/token",
			})
		case "/oauth/token":
			if err := r.ParseForm(); err != nil {
				t.Errorf("ParseForm failed: %v", err)
			}
			if r.Form.Get("grant_type") != "refresh_token" || r.Form.Get("refresh_token") != "rt-1" {
				t.Errorf("unexpected refresh form: %v", r.Form)
			}
			refreshCalls.Add(1)
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"access_token": "at-2",
				"token_type":   "Bearer",
				"expires_in":   120,
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	sdk, err := sdkcore.New(sdkcore.Options{Clock: clock})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}
	creds, err := sdk.NewTokenGrantCredentials(sdkcore.TokenGrant{
		AccessToken: sdkcore.AccessToken{
			Value:     "at-1",
			ExpiresAt: clock.Now().Add(5 * time.Second),
			Lifetime:  60 * time.Second,
		},
		RefreshToken: "rt-1",
		IDToken:      "id-1",
		Scopes:       []string{"openid", "cas.read"},
	}, sdkcore.OIDCOptions{
		Issuer:   server.URL,
		ClientID: "cli-client",
	})
	if err != nil {
		t.Fatalf("NewTokenGrantCredentials failed: %v", err)
	}

	refreshed, err := creds.Token(context.Background())
	if err != nil || refreshed.Value != "at-2" {
		t.Fatalf("refreshed token = (%+v, %v), want at-2", refreshed, err)
	}
	if refreshCalls.Load() != 1 {
		t.Fatalf("refreshCalls = %d, want 1", refreshCalls.Load())
	}
	snap, ok := creds.Snapshot()
	if !ok || snap.RefreshToken != "rt-1" || snap.IDToken != "id-1" || len(snap.Scopes) != 2 {
		t.Fatalf("snapshot did not preserve prior fields: %+v", snap)
	}
}

func TestPrivateKeyJwtCredentialsAlgorithmsAndSignatureVerification(t *testing.T) {
	t.Parallel()

	rsaKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("rsa.GenerateKey failed: %v", err)
	}
	ecKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("ecdsa.GenerateKey failed: %v", err)
	}

	cases := []struct {
		name      string
		alg       string
		wantAlg   string
		kid       string
		signer    crypto.Signer
		verifySig func(t *testing.T, signingInput string, sig []byte)
	}{
		{
			name:    "RS256 inferred",
			alg:     "",
			wantAlg: "RS256",
			kid:     "kid-rsa-1",
			signer:  rsaKey,
			verifySig: func(t *testing.T, signingInput string, sig []byte) {
				digest := sha256.Sum256([]byte(signingInput))
				if err := rsa.VerifyPKCS1v15(&rsaKey.PublicKey, crypto.SHA256, digest[:], sig); err != nil {
					t.Fatalf("RS256 signature verification failed: %v", err)
				}
			},
		},
		{
			name:    "PS256 explicit",
			alg:     "PS256",
			wantAlg: "PS256",
			kid:     "kid-pss-1",
			signer:  rsaKey,
			verifySig: func(t *testing.T, signingInput string, sig []byte) {
				digest := sha256.Sum256([]byte(signingInput))
				if err := rsa.VerifyPSS(&rsaKey.PublicKey, crypto.SHA256, digest[:], sig, &rsa.PSSOptions{
					SaltLength: rsa.PSSSaltLengthEqualsHash,
					Hash:       crypto.SHA256,
				}); err != nil {
					t.Fatalf("PS256 signature verification failed: %v", err)
				}
			},
		},
		{
			name:    "ES256 inferred",
			alg:     "",
			wantAlg: "ES256",
			kid:     "kid-ec-1",
			signer:  ecKey,
			verifySig: func(t *testing.T, signingInput string, sig []byte) {
				if len(sig) != 64 {
					t.Fatalf("ES256 JWS signature length = %d, want 64", len(sig))
				}
				digest := sha256.Sum256([]byte(signingInput))
				r := new(big.Int).SetBytes(sig[:32])
				s := new(big.Int).SetBytes(sig[32:])
				if !ecdsa.Verify(&ecKey.PublicKey, digest[:], r, s) {
					t.Fatal("ES256 signature verification failed")
				}
			},
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			now := time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC)
			clock := newManualClock(now)

			var gotAssertion string
			var gotAudience string
			var gotScope string
			var issuerURL string

			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Date", now.Format(http.TimeFormat))
				switch r.URL.Path {
				case "/.well-known/openid-configuration":
					w.Header().Set("Content-Type", "application/json")
					_ = json.NewEncoder(w).Encode(map[string]any{
						"issuer":         issuerURL,
						"token_endpoint": issuerURL + "/oauth/token",
					})
				case "/oauth/token":
					if err := r.ParseForm(); err != nil {
						t.Errorf("ParseForm failed: %v", err)
					}
					if r.Form.Get("grant_type") != "client_credentials" {
						t.Errorf("grant_type = %q", r.Form.Get("grant_type"))
					}
					if r.Form.Get("client_assertion_type") != sdkcore.ClientAssertionType {
						t.Errorf("client_assertion_type = %q", r.Form.Get("client_assertion_type"))
					}
					gotAssertion = r.Form.Get("client_assertion")
					gotAudience = r.Form.Get("audience")
					gotScope = r.Form.Get("scope")
					w.Header().Set("Content-Type", "application/json")
					_ = json.NewEncoder(w).Encode(map[string]any{
						"access_token": "cas-tok-" + tc.wantAlg,
						"token_type":   "Bearer",
						"expires_in":   300,
					})
				default:
					http.NotFound(w, r)
				}
			}))
			defer server.Close()
			issuerURL = server.URL

			sdk, err := sdkcore.New(sdkcore.Options{Clock: clock})
			if err != nil {
				t.Fatalf("sdkcore.New failed: %v", err)
			}

			creds, err := sdk.NewPrivateKeyJwtCredentials(sdkcore.PrivateKeyJwtConfig{
				OIDCOptions: sdkcore.OIDCOptions{
					Issuer:   issuerURL,
					ClientID: "svc-billing",
					Audience: "onenexus-cas",
					Scopes:   []string{"billing.write", "cas.read"},
				},
				SigningKey: &sdkcore.SigningKey{
					KeyID:     tc.kid,
					Algorithm: tc.alg,
					Signer:    tc.signer,
				},
			})
			if err != nil {
				t.Fatalf("NewPrivateKeyJwtCredentials failed: %v", err)
			}

			tok, err := creds.Token(context.Background())
			if err != nil {
				t.Fatalf("Token() failed: %v", err)
			}
			if tok.Value != "cas-tok-"+tc.wantAlg {
				t.Fatalf("token = %q, want %q", tok.Value, "cas-tok-"+tc.wantAlg)
			}
			if gotAudience != "onenexus-cas" || gotScope != "billing.write cas.read" {
				t.Fatalf("audience=%q scope=%q", gotAudience, gotScope)
			}

			parts := strings.Split(gotAssertion, ".")
			if len(parts) != 3 {
				t.Fatalf("JWT parts = %d, want 3", len(parts))
			}

			headerBytes, err := base64.RawURLEncoding.DecodeString(parts[0])
			if err != nil {
				t.Fatalf("decode header: %v", err)
			}
			var header map[string]string
			if err := json.Unmarshal(headerBytes, &header); err != nil {
				t.Fatalf("unmarshal header: %v", err)
			}
			if header["alg"] != tc.wantAlg || header["kid"] != tc.kid || header["typ"] != "client-authentication+jwt" {
				t.Fatalf("unexpected JWT header: %+v", header)
			}

			payloadBytes, err := base64.RawURLEncoding.DecodeString(parts[1])
			if err != nil {
				t.Fatalf("decode payload: %v", err)
			}
			var claims struct {
				Iss string `json:"iss"`
				Sub string `json:"sub"`
				Aud string `json:"aud"`
				Iat int64  `json:"iat"`
				Nbf int64  `json:"nbf"`
				Exp int64  `json:"exp"`
				Jti string `json:"jti"`
			}
			if err := json.Unmarshal(payloadBytes, &claims); err != nil {
				t.Fatalf("unmarshal payload: %v", err)
			}
			if claims.Iss != "svc-billing" || claims.Sub != "svc-billing" || claims.Aud != issuerURL {
				t.Fatalf("unexpected identity claims: %+v", claims)
			}
			if claims.Iat != now.Unix() || claims.Nbf != now.Unix() || claims.Exp != now.Unix()+60 {
				t.Fatalf("unexpected timestamps: iat=%d nbf=%d exp=%d want=%d", claims.Iat, claims.Nbf, claims.Exp, now.Unix())
			}
			if len(claims.Jti) == 0 {
				t.Fatal("empty jti claim")
			}

			sigBytes, err := base64.RawURLEncoding.DecodeString(parts[2])
			if err != nil {
				t.Fatalf("decode signature: %v", err)
			}
			tc.verifySig(t, parts[0]+"."+parts[1], sigBytes)
		})
	}
}

func TestPrivateKeyJwtKeyRotationAndClockSkewCorrection(t *testing.T) {
	t.Parallel()

	ecKey1, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("GenerateKey 1: %v", err)
	}
	ecKey2, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("GenerateKey 2: %v", err)
	}

	// Local clock is 10 minutes behind server clock.
	localNow := time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC)
	serverNow := localNow.Add(10 * time.Minute)
	clock := newManualClock(localNow)

	var seenKids []string
	var seenIats []int64
	var attempt atomic.Int32

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Date", serverNow.Format(http.TimeFormat))
		if err := r.ParseForm(); err != nil {
			t.Errorf("ParseForm: %v", err)
		}
		parts := strings.Split(r.Form.Get("client_assertion"), ".")
		headerBytes, _ := base64.RawURLEncoding.DecodeString(parts[0])
		payloadBytes, _ := base64.RawURLEncoding.DecodeString(parts[1])
		var header struct {
			Kid string `json:"kid"`
		}
		var claims struct {
			Iat int64 `json:"iat"`
		}
		_ = json.Unmarshal(headerBytes, &header)
		_ = json.Unmarshal(payloadBytes, &claims)
		seenKids = append(seenKids, header.Kid)
		seenIats = append(seenIats, claims.Iat)

		n := attempt.Add(1)
		if n == 1 {
			// Reject first attempt due to skewed iat with 400 invalid_client + Date header.
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(http.StatusBadRequest)
			_ = json.NewEncoder(w).Encode(map[string]any{"error": "invalid_client"})
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"access_token": "tok-after-skew-fix",
			"token_type":   "Bearer",
			"expires_in":   60,
		})
	}))
	defer server.Close()

	sdk, err := sdkcore.New(sdkcore.Options{Clock: clock})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}

	var keyCall atomic.Int32
	creds, err := sdk.NewPrivateKeyJwtCredentials(sdkcore.PrivateKeyJwtConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer:        server.URL,
			TokenEndpoint: server.URL + "/oauth/token",
			ClientID:      "svc-rotator",
		},
		SigningKeyProvider: func(context.Context) (sdkcore.SigningKey, error) {
			if keyCall.Add(1) == 1 {
				return sdkcore.SigningKey{KeyID: "kid-v1", Algorithm: "ES256", Signer: ecKey1}, nil
			}
			return sdkcore.SigningKey{KeyID: "kid-v2", Algorithm: "ES256", Signer: ecKey2}, nil
		},
	})
	if err != nil {
		t.Fatalf("NewPrivateKeyJwtCredentials failed: %v", err)
	}

	// First attempt returns *AuthenticationError with invalid_client, AND observes Date header.
	_, err = creds.Token(context.Background())
	var authErr *sdkcore.AuthenticationError
	if !errors.As(err, &authErr) || authErr.OAuthError != "invalid_client" || authErr.StatusCode != http.StatusBadRequest {
		t.Fatalf("first attempt err = %v, want AuthenticationError(invalid_client, 400)", err)
	}

	// Second attempt uses rotated key AND corrected server timestamp!
	tok, err := creds.Token(context.Background())
	if err != nil || tok.Value != "tok-after-skew-fix" {
		t.Fatalf("second attempt = (%+v, %v), want tok-after-skew-fix", tok, err)
	}

	if len(seenKids) != 2 || seenKids[0] != "kid-v1" || seenKids[1] != "kid-v2" {
		t.Fatalf("seenKids = %v, want [kid-v1 kid-v2]", seenKids)
	}
	if seenIats[0] != localNow.Unix() || seenIats[1] != serverNow.Unix() {
		t.Fatalf("seenIats = %v, want [%d %d]", seenIats, localNow.Unix(), serverNow.Unix())
	}
}

func TestOIDCDiscoveryIssuerMismatchReturnsAuthenticationError(t *testing.T) {
	t.Parallel()

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"issuer":         "https://evil-issuer.example.com",
			"token_endpoint": "http://" + r.Host + "/oauth/token",
		})
	}))
	defer server.Close()

	sdk, err := sdkcore.New()
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}
	creds, err := sdk.NewWorkloadIdentityCredentials(sdkcore.WorkloadIdentityConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer: server.URL,
		},
		SubjectTokenProvider: func(context.Context) (string, error) {
			return "svid-jwt-1", nil
		},
	})
	if err != nil {
		t.Fatalf("NewWorkloadIdentityCredentials failed: %v", err)
	}

	_, err = creds.Token(context.Background())
	var authErr *sdkcore.AuthenticationError
	if !errors.As(err, &authErr) {
		t.Fatalf("err = %v, want *AuthenticationError", err)
	}
}

func TestParsePEMPrivateKeyFormats(t *testing.T) {
	t.Parallel()

	rsaKey, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatalf("rsa.GenerateKey: %v", err)
	}
	ecKey, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatalf("ecdsa.GenerateKey: %v", err)
	}

	pkcs8DER, err := x509.MarshalPKCS8PrivateKey(rsaKey)
	if err != nil {
		t.Fatalf("MarshalPKCS8PrivateKey: %v", err)
	}
	pkcs1DER := x509.MarshalPKCS1PrivateKey(rsaKey)
	ecDER, err := x509.MarshalECPrivateKey(ecKey)
	if err != nil {
		t.Fatalf("MarshalECPrivateKey: %v", err)
	}

	pemCases := []struct {
		name  string
		block *pem.Block
	}{
		{name: "PKCS8", block: &pem.Block{Type: "PRIVATE KEY", Bytes: pkcs8DER}},
		{name: "PKCS1", block: &pem.Block{Type: "RSA PRIVATE KEY", Bytes: pkcs1DER}},
		{name: "EC", block: &pem.Block{Type: "EC PRIVATE KEY", Bytes: ecDER}},
	}
	for _, tc := range pemCases {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			signer, err := sdkcore.ParsePEMPrivateKey(pem.EncodeToMemory(tc.block))
			if err != nil || signer == nil {
				t.Fatalf("ParsePEMPrivateKey(%s) = (%v, %v)", tc.name, signer, err)
			}
		})
	}

	if _, err := sdkcore.ParsePEMPrivateKey([]byte("not a pem")); err == nil {
		t.Fatal("ParsePEMPrivateKey accepted non-PEM input")
	}
}

func TestWorkloadIdentityCredentialsProviderAndRotation(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))
	var seenSubjects []string
	var server *httptest.Server
	server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header()["Date"] = nil
		switch r.URL.Path {
		case "/.well-known/openid-configuration":
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"issuer":         server.URL,
				"token_endpoint": server.URL + "/oauth/token",
			})
		case "/oauth/token":
			if err := r.ParseForm(); err != nil {
				t.Errorf("ParseForm: %v", err)
			}
			if r.Form.Get("grant_type") != sdkcore.WorkloadIdentityGrantType {
				t.Errorf("grant_type = %q", r.Form.Get("grant_type"))
			}
			if r.Form.Get("subject_token_type") != sdkcore.WorkloadIdentitySubjectTokenType {
				t.Errorf("subject_token_type = %q", r.Form.Get("subject_token_type"))
			}
			subject := r.Form.Get("subject_token")
			seenSubjects = append(seenSubjects, subject)
			w.Header().Set("Content-Type", "application/json")
			_ = json.NewEncoder(w).Encode(map[string]any{
				"access_token": "cas-for-" + subject,
				"token_type":   "Bearer",
				"expires_in":   120,
			})
		default:
			http.NotFound(w, r)
		}
	}))
	defer server.Close()

	sdk, err := sdkcore.New(sdkcore.Options{Clock: clock})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}

	var count atomic.Int32
	creds, err := sdk.NewWorkloadIdentityCredentials(sdkcore.WorkloadIdentityConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer:   server.URL,
			ClientID: "spiffe-workload",
			Audience: "onenexus-cas",
		},
		SubjectTokenProvider: func(context.Context) (string, error) {
			if count.Add(1) == 1 {
				return "  jwt-svid-v1\n", nil
			}
			return "jwt-svid-v2", nil
		},
	})
	if err != nil {
		t.Fatalf("NewWorkloadIdentityCredentials failed: %v", err)
	}

	tok1, err := creds.Token(context.Background())
	if err != nil || tok1.Value != "cas-for-jwt-svid-v1" {
		t.Fatalf("tok1 = (%+v, %v)", tok1, err)
	}

	// Still fresh -> cached, provider not called again.
	tok1Cached, err := creds.Token(context.Background())
	if err != nil || tok1Cached.Value != "cas-for-jwt-svid-v1" || count.Load() != 1 {
		t.Fatalf("cached tok1 = (%+v, %v), count=%d", tok1Cached, err, count.Load())
	}

	// Advance past refresh leeway -> re-invokes provider and exchanges rotated SVID.
	clock.Advance(95 * time.Second)
	tok2, err := creds.Token(context.Background())
	if err != nil || tok2.Value != "cas-for-jwt-svid-v2" {
		t.Fatalf("tok2 = (%+v, %v)", tok2, err)
	}
	if len(seenSubjects) != 2 || seenSubjects[0] != "jwt-svid-v1" || seenSubjects[1] != "jwt-svid-v2" {
		t.Fatalf("seenSubjects = %v", seenSubjects)
	}

	// Empty subject token returns *AuthenticationError.
	emptyCreds, err := sdk.NewWorkloadIdentityCredentials(sdkcore.WorkloadIdentityConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer:        server.URL,
			TokenEndpoint: server.URL + "/oauth/token",
		},
		SubjectTokenProvider: func(context.Context) (string, error) {
			return "   ", nil
		},
	})
	if err != nil {
		t.Fatalf("NewWorkloadIdentityCredentials empty failed: %v", err)
	}
	_, err = emptyCreds.Token(context.Background())
	var authErr *sdkcore.AuthenticationError
	if !errors.As(err, &authErr) {
		t.Fatalf("empty subject token err = %v, want *AuthenticationError", err)
	}
}

func TestWorkloadIdentityFileCredentialsReReadsRotatedFile(t *testing.T) {
	t.Parallel()

	clock := newManualClock(time.Date(2026, 6, 1, 12, 0, 0, 0, time.UTC))
	dir := t.TempDir()
	tokenFile := filepath.Join(dir, "token")
	if err := os.WriteFile(tokenFile, []byte("  file-jwt-1\n"), 0o600); err != nil {
		t.Fatalf("WriteFile 1: %v", err)
	}

	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header()["Date"] = nil
		if err := r.ParseForm(); err != nil {
			t.Errorf("ParseForm: %v", err)
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"access_token": "exchanged-" + r.Form.Get("subject_token"),
			"token_type":   "Bearer",
			"expires_in":   120,
		})
	}))
	defer server.Close()

	sdk, err := sdkcore.New(sdkcore.Options{Clock: clock})
	if err != nil {
		t.Fatalf("sdkcore.New failed: %v", err)
	}

	creds, err := sdk.NewWorkloadIdentityFileCredentials(sdkcore.WorkloadIdentityFileConfig{
		OIDCOptions: sdkcore.OIDCOptions{
			Issuer:        server.URL,
			TokenEndpoint: server.URL + "/oauth/token",
		},
		TokenPath: tokenFile,
	})
	if err != nil {
		t.Fatalf("NewWorkloadIdentityFileCredentials failed: %v", err)
	}

	tok1, err := creds.Token(context.Background())
	if err != nil || tok1.Value != "exchanged-file-jwt-1" {
		t.Fatalf("tok1 = (%+v, %v)", tok1, err)
	}

	// Rotate token on disk and advance clock past leeway.
	if err := os.WriteFile(tokenFile, []byte("file-jwt-2\n"), 0o600); err != nil {
		t.Fatalf("WriteFile 2: %v", err)
	}
	clock.Advance(95 * time.Second)

	tok2, err := creds.Token(context.Background())
	if err != nil || tok2.Value != "exchanged-file-jwt-2" {
		t.Fatalf("tok2 = (%+v, %v)", tok2, err)
	}

	// Empty file returns *AuthenticationError.
	if err := os.WriteFile(tokenFile, []byte(" \n "), 0o600); err != nil {
		t.Fatalf("WriteFile empty: %v", err)
	}
	clock.Advance(95 * time.Second)
	_, err = creds.Token(context.Background())
	var authErr *sdkcore.AuthenticationError
	if !errors.As(err, &authErr) {
		t.Fatalf("empty file err = %v, want *AuthenticationError", err)
	}
}
