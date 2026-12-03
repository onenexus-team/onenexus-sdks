using System.Text.Json;
using System.Text.Json.Serialization;

namespace OneNexus.Sdk.Core;

[JsonSourceGenerationOptions(JsonSerializerDefaults.Web, GenerationMode = JsonSourceGenerationMode.Metadata)]
[JsonSerializable(typeof(PlatformException.Problem))]
internal sealed partial class SdkJsonContext : JsonSerializerContext;

// OAuth 2.0 / OIDC parameter names are case-sensitive (RFC 6749 §1.9) and numeric lifetimes must be JSON numbers.
[JsonSourceGenerationOptions(GenerationMode = JsonSourceGenerationMode.Metadata)]
[JsonSerializable(typeof(OidcClient.DiscoveryMetadata))]
[JsonSerializable(typeof(OidcClient.ErrorResponse))]
[JsonSerializable(typeof(OidcClient.TokenResponse))]
internal sealed partial class OidcJsonContext : JsonSerializerContext;
