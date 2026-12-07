package sdkcore

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strings"
)

const (
	// WorkloadIdentityGrantType is the custom OAuth grant type CAS recognizes
	// for exchanging external workload identity tokens.
	WorkloadIdentityGrantType = "urn:onenexus:params:oauth:grant-type:workload-identity"

	// WorkloadIdentitySubjectTokenType is the subject_token_type sent for JWT
	// workload identity tokens.
	WorkloadIdentitySubjectTokenType = "urn:ietf:params:oauth:token-type:jwt"

	// DefaultWorkloadIdentityTokenPath is the neutral default mount path for
	// runtime-projected workload identity tokens.
	DefaultWorkloadIdentityTokenPath = "/var/run/secrets/onenexus/token"
)

// SubjectTokenProvider returns a fresh workload subject token (for example, a
// SPIRE JWT-SVID or projected runtime assertion) on every token refresh.
// Implementations must honor ctx cancellation and deadlines so token
// acquisition stays bounded by the SDK timeout.
type SubjectTokenProvider func(ctx context.Context) (string, error)

// SubjectTokenFromFile returns a SubjectTokenProvider that reads and trims a
// projected workload identity token from tokenPath on every refresh. When
// tokenPath is empty, DefaultWorkloadIdentityTokenPath is used.
func SubjectTokenFromFile(tokenPath string) SubjectTokenProvider {
	resolved := strings.TrimSpace(tokenPath)
	if resolved == "" {
		resolved = DefaultWorkloadIdentityTokenPath
	}
	return func(ctx context.Context) (string, error) {
		if err := ctx.Err(); err != nil {
			return "", err
		}
		data, err := os.ReadFile(resolved)
		if err != nil {
			return "", fmt.Errorf("sdkcore: read workload identity token file %q: %w", resolved, err)
		}
		subject := strings.TrimSpace(string(data))
		if subject == "" {
			return "", fmt.Errorf("sdkcore: workload identity token file %q is empty", resolved)
		}
		return subject, nil
	}
}

// WorkloadIdentityConfig configures WorkloadIdentityCredentials.
type WorkloadIdentityConfig struct {
	OIDCOptions
	// SubjectTokenProvider supplies a fresh subject token on every refresh.
	SubjectTokenProvider SubjectTokenProvider
}

// WorkloadIdentityCredentials exchanges a dynamically supplied workload subject
// token for a CAS access token, invoking SubjectTokenProvider on every refresh.
type WorkloadIdentityCredentials struct {
	cache *TokenCache
}

// NewWorkloadIdentityCredentials constructs WorkloadIdentityCredentials backed
// by a caller-supplied SubjectTokenProvider and this SDK's HTTP transport.
func (s *SDK) NewWorkloadIdentityCredentials(cfg WorkloadIdentityConfig) (*WorkloadIdentityCredentials, error) {
	if s == nil {
		return nil, errors.New("sdkcore: SDK must not be nil")
	}
	if cfg.SubjectTokenProvider == nil {
		return nil, errors.New("sdkcore: WorkloadIdentityCredentials requires SubjectTokenProvider")
	}
	oidc, err := newOIDCClient(s, cfg.OIDCOptions)
	if err != nil {
		return nil, err
	}

	provider := cfg.SubjectTokenProvider
	mint := func(refreshCtx context.Context, _ *TokenGrant) (TokenGrant, error) {
		reqCtx, cancel := oidc.withTimeout(refreshCtx)
		defer cancel()

		// Perform OIDC discovery before calling the subject token provider so
		// issuer validation fails fast without minting unused subject tokens.
		if _, err := oidc.discoverTokenEndpoint(reqCtx); err != nil {
			return TokenGrant{}, err
		}

		raw, err := provider(reqCtx)
		if err != nil {
			return TokenGrant{}, err
		}
		subject := strings.TrimSpace(raw)
		if subject == "" {
			return TokenGrant{}, errors.New("sdkcore: workload identity subject token is empty")
		}

		form := url.Values{
			"grant_type":         {WorkloadIdentityGrantType},
			"subject_token_type": {WorkloadIdentitySubjectTokenType},
			"subject_token":      {subject},
		}
		return oidc.exchange(reqCtx, form, nil)
	}

	return &WorkloadIdentityCredentials{
		cache: NewTokenCache(mint, s.clock, s.refreshLeeway),
	}, nil
}

// Token returns a fresh CAS access token, exchanging a newly fetched subject
// token when the cached CAS token is missing or stale.
func (c *WorkloadIdentityCredentials) Token(ctx context.Context) (AccessToken, error) {
	return c.cache.Token(ctx)
}

// Invalidate reports that a service refused token; see TokenCache.Invalidate.
func (c *WorkloadIdentityCredentials) Invalidate(token AccessToken) {
	c.cache.Invalidate(token)
}

// WorkloadIdentityFileConfig configures file-backed WorkloadIdentityCredentials.
type WorkloadIdentityFileConfig struct {
	OIDCOptions
	// TokenPath is the filesystem path to the runtime-projected workload token.
	// Defaults to DefaultWorkloadIdentityTokenPath when empty.
	TokenPath string
}

// NewWorkloadIdentityFileCredentials constructs file-backed
// WorkloadIdentityCredentials that re-read cfg.TokenPath on every refresh.
func (s *SDK) NewWorkloadIdentityFileCredentials(cfg WorkloadIdentityFileConfig) (*WorkloadIdentityCredentials, error) {
	return s.NewWorkloadIdentityCredentials(WorkloadIdentityConfig{
		OIDCOptions:          cfg.OIDCOptions,
		SubjectTokenProvider: SubjectTokenFromFile(cfg.TokenPath),
	})
}
