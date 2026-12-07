package sdkcore

import (
	"context"
	"crypto"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha256"
	"crypto/x509"
	"encoding/asn1"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"net/url"
	"strings"
)

const (
	// ClientAssertionType is the OAuth JWT-bearer client assertion type (RFC 7523).
	ClientAssertionType = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"

	clientAssertionJWTType   = "client-authentication+jwt"
	clientAssertionLifetimeS = 60
	minRSAKeyBits            = 2048
)

// SigningKey holds a registered private signing key and its JWT key ID.
type SigningKey struct {
	// KeyID is surfaced in the JWT "kid" header (required by CAS).
	KeyID string
	// Algorithm must be "RS256", "PS256", or "ES256". If empty, inferred from
	// Signer (*rsa.PrivateKey -> "RS256", *ecdsa.PrivateKey with P-256 -> "ES256").
	Algorithm string
	// Signer is the private key used to sign client assertions (for example,
	// *rsa.PrivateKey or *ecdsa.PrivateKey).
	Signer crypto.Signer
}

// SigningKeyProvider supplies a SigningKey on each token mint, supporting live
// key rotation. Implementations must honor ctx cancellation and deadlines so
// token acquisition stays bounded by the SDK timeout.
type SigningKeyProvider func(ctx context.Context) (SigningKey, error)

// PrivateKeyJWTConfig configures PrivateKeyJWTCredentials.
type PrivateKeyJWTConfig struct {
	OIDCOptions
	// SigningKey is a static signing key. Supply either SigningKey or SigningKeyProvider.
	SigningKey *SigningKey
	// SigningKeyProvider returns a fresh signing key on every token mint.
	SigningKeyProvider SigningKeyProvider
}

// PrivateKeyJWTCredentials acquires CAS access tokens via OAuth 2.0
// client_credentials authenticated with a signed private_key_jwt assertion.
type PrivateKeyJWTCredentials struct {
	cache *TokenCache
}

// NewPrivateKeyJWTCredentials constructs PrivateKeyJWTCredentials backed by
// this SDK's HTTP transport.
func (s *SDK) NewPrivateKeyJWTCredentials(cfg PrivateKeyJWTConfig) (*PrivateKeyJWTCredentials, error) {
	if s == nil {
		return nil, errors.New("sdkcore: SDK must not be nil")
	}
	if strings.TrimSpace(cfg.ClientID) == "" {
		return nil, errors.New("sdkcore: PrivateKeyJWTCredentials requires ClientID")
	}
	if (cfg.SigningKey == nil) == (cfg.SigningKeyProvider == nil) {
		return nil, errors.New("sdkcore: supply exactly one of SigningKey or SigningKeyProvider")
	}

	var provider SigningKeyProvider
	if cfg.SigningKey != nil {
		validated, err := validateSigningKey(*cfg.SigningKey)
		if err != nil {
			return nil, err
		}
		provider = func(context.Context) (SigningKey, error) {
			return validated, nil
		}
	} else {
		provider = cfg.SigningKeyProvider
	}

	oidc, err := newOIDCClient(s, cfg.OIDCOptions)
	if err != nil {
		return nil, err
	}

	mint := func(refreshCtx context.Context, _ *TokenGrant) (TokenGrant, error) {
		reqCtx, cancel := oidc.withTimeout(refreshCtx)
		defer cancel()

		// Discover before signing so any server Date header adjusts the clock
		// and the exact discovered issuer value is available for the aud claim.
		if _, err := oidc.discoverTokenEndpoint(reqCtx); err != nil {
			return TokenGrant{}, err
		}

		rawKey, err := provider(reqCtx)
		if err != nil {
			return TokenGrant{}, fmt.Errorf("sdkcore: resolve signing key: %w", err)
		}
		key, err := validateSigningKey(rawKey)
		if err != nil {
			return TokenGrant{}, err
		}

		assertion, err := signClientAssertion(key, oidc.options.ClientID, oidc.audienceIssuer(), oidc.sdk.clock.Now().Unix())
		if err != nil {
			return TokenGrant{}, err
		}
		form := url.Values{
			"grant_type":            {"client_credentials"},
			"client_id":             {oidc.options.ClientID},
			"client_assertion_type": {ClientAssertionType},
			"client_assertion":      {assertion},
		}
		return oidc.exchange(reqCtx, form, nil)
	}

	return &PrivateKeyJWTCredentials{
		cache: NewTokenCache(mint, s.clock, s.refreshLeeway),
	}, nil
}

// Token returns a fresh CAS access token, minting a new one via private_key_jwt when needed.
func (c *PrivateKeyJWTCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.cache.Token(ctx)
}

// Invalidate reports that a service refused token; see TokenCache.Invalidate.
func (c *PrivateKeyJWTCredentials) Invalidate(token AccessToken) {
	c.cache.Invalidate(token)
}

// ParsePEMPrivateKey decodes the first PEM-encoded PKCS#8, PKCS#1 (RSA), or
// SEC 1 (EC) private key block from pemBytes into a crypto.Signer suitable for
// SigningKey, skipping leading non-key blocks such as EC PARAMETERS or CERTIFICATE.
func ParsePEMPrivateKey(pemBytes []byte) (crypto.Signer, error) {
	rest := pemBytes
	for {
		var block *pem.Block
		block, rest = pem.Decode(rest)
		if block == nil {
			return nil, errors.New("sdkcore: failed to decode PEM private key")
		}
		if !strings.HasSuffix(block.Type, "PRIVATE KEY") {
			continue
		}
		if key, err := x509.ParsePKCS8PrivateKey(block.Bytes); err == nil {
			if signer, ok := key.(crypto.Signer); ok {
				return signer, nil
			}
			return nil, errors.New("sdkcore: PKCS#8 key does not implement crypto.Signer")
		}
		if rsaKey, err := x509.ParsePKCS1PrivateKey(block.Bytes); err == nil {
			return rsaKey, nil
		}
		if ecKey, err := x509.ParseECPrivateKey(block.Bytes); err == nil {
			return ecKey, nil
		}
		return nil, errors.New("sdkcore: unsupported PEM private key format")
	}
}

func validateSigningKey(key SigningKey) (SigningKey, error) {
	if strings.TrimSpace(key.KeyID) == "" {
		return SigningKey{}, errors.New("sdkcore: SigningKey.KeyID must not be empty")
	}
	if key.Signer == nil {
		return SigningKey{}, errors.New("sdkcore: SigningKey.Signer must not be nil")
	}
	alg := strings.ToUpper(strings.TrimSpace(key.Algorithm))
	if alg == "" {
		switch pub := key.Signer.Public().(type) {
		case *rsa.PublicKey:
			alg = "RS256"
		case *ecdsa.PublicKey:
			if pub.Curve != elliptic.P256() {
				return SigningKey{}, errors.New("sdkcore: ES256 requires a P-256 ECDSA key")
			}
			alg = "ES256"
		default:
			return SigningKey{}, errors.New("sdkcore: SigningKey.Algorithm must be RS256, PS256, or ES256")
		}
	}
	switch alg {
	case "RS256", "PS256":
		pub, ok := key.Signer.Public().(*rsa.PublicKey)
		if !ok {
			return SigningKey{}, fmt.Errorf("sdkcore: %s requires an RSA signing key", alg)
		}
		if pub.N == nil || pub.N.BitLen() < minRSAKeyBits {
			return SigningKey{}, fmt.Errorf("sdkcore: %s requires an RSA signing key of at least %d bits", alg, minRSAKeyBits)
		}
	case "ES256":
		pub, ok := key.Signer.Public().(*ecdsa.PublicKey)
		if !ok || pub.Curve != elliptic.P256() {
			return SigningKey{}, errors.New("sdkcore: ES256 requires a P-256 ECDSA signing key")
		}
	default:
		return SigningKey{}, fmt.Errorf("sdkcore: unsupported signing algorithm %q (CAS requires RS256, PS256, or ES256)", alg)
	}
	key.Algorithm = alg
	return key, nil
}

func signClientAssertion(key SigningKey, clientID, issuer string, nowUnix int64) (string, error) {
	var jtiBytes [16]byte
	if _, err := rand.Read(jtiBytes[:]); err != nil {
		return "", fmt.Errorf("sdkcore: generate jti: %w", err)
	}

	headerJSON, err := json.Marshal(struct {
		Alg string `json:"alg"`
		Kid string `json:"kid"`
		Typ string `json:"typ"`
	}{
		Alg: key.Algorithm,
		Kid: key.KeyID,
		Typ: clientAssertionJWTType,
	})
	if err != nil {
		return "", fmt.Errorf("sdkcore: marshal JWT header: %w", err)
	}

	payloadJSON, err := json.Marshal(struct {
		Iss string `json:"iss"`
		Sub string `json:"sub"`
		Aud string `json:"aud"`
		Iat int64  `json:"iat"`
		Nbf int64  `json:"nbf"`
		Exp int64  `json:"exp"`
		Jti string `json:"jti"`
	}{
		Iss: clientID,
		Sub: clientID,
		Aud: issuer,
		Iat: nowUnix,
		Nbf: nowUnix,
		Exp: nowUnix + clientAssertionLifetimeS,
		Jti: hex.EncodeToString(jtiBytes[:]),
	})
	if err != nil {
		return "", fmt.Errorf("sdkcore: marshal JWT payload: %w", err)
	}

	signingInput := base64.RawURLEncoding.EncodeToString(headerJSON) + "." +
		base64.RawURLEncoding.EncodeToString(payloadJSON)
	digest := sha256.Sum256([]byte(signingInput))

	var sig []byte
	switch key.Algorithm {
	case "RS256":
		sig, err = key.Signer.Sign(rand.Reader, digest[:], crypto.SHA256)
	case "PS256":
		sig, err = key.Signer.Sign(rand.Reader, digest[:], &rsa.PSSOptions{
			SaltLength: rsa.PSSSaltLengthEqualsHash,
			Hash:       crypto.SHA256,
		})
	case "ES256":
		var asn1Sig []byte
		asn1Sig, err = key.Signer.Sign(rand.Reader, digest[:], crypto.SHA256)
		if err == nil {
			sig, err = asn1ECDSAToJWS(asn1Sig, 32)
		}
	default:
		return "", fmt.Errorf("sdkcore: unsupported signing algorithm %q", key.Algorithm)
	}
	if err != nil {
		return "", fmt.Errorf("sdkcore: sign client assertion: %w", err)
	}

	return signingInput + "." + base64.RawURLEncoding.EncodeToString(sig), nil
}

func asn1ECDSAToJWS(der []byte, curveSize int) ([]byte, error) {
	var parsed struct {
		R, S *big.Int
	}
	if rest, err := asn1.Unmarshal(der, &parsed); err != nil || len(rest) != 0 {
		return nil, errors.New("sdkcore: invalid ASN.1 ECDSA signature")
	}
	if parsed.R == nil || parsed.S == nil || parsed.R.Sign() < 0 || parsed.S.Sign() < 0 {
		return nil, errors.New("sdkcore: invalid ECDSA signature components")
	}
	out := make([]byte, curveSize*2)
	rBytes := parsed.R.Bytes()
	sBytes := parsed.S.Bytes()
	if len(rBytes) > curveSize || len(sBytes) > curveSize {
		return nil, errors.New("sdkcore: ECDSA signature exceeds curve size")
	}
	copy(out[curveSize-len(rBytes):curveSize], rBytes)
	copy(out[curveSize*2-len(sBytes):], sBytes)
	return out, nil
}
