#!/usr/bin/env dotnet
#:package System.CommandLine@3.0.0
#:property TargetFramework=net11.0
#:property Nullable=enable
#:property ImplicitUsings=enable
#:property PublishAot=false

// Post-generation tool that applies OpenAPI `required` and nullability metadata
// to Microsoft Kiota generated models across TypeScript, C#, and Python.
//
// Why this exists:
// Kiota currently emits every generated model property as optional/nullable even
// when OpenAPI marks a property `required` and non-nullable. This tool tightens
// the generated models deterministically right after `kiota generate`:
//   - typescript: tightens model interfaces in place in `models/index.ts`,
//                 preserves `number | string` on OpenAPI 3.1 `["integer", "string"]`
//                 request fields, emits a thin `public-models.ts` re-export barrel
//                 (keeping internal Kiota serializers/deserializers private and
//                 adding companion enum value exports), and marks internal Kiota
//                 files with `// @ts-nocheck` so `exactOptionalPropertyTypes`
//                 stays strict.
//   - csharp:     makes required non-nullable properties non-nullable in
//                 `Models/*.cs`, validates required enum presence, exact schema
//                 wire string membership, and defined enum membership in
//                 `CreateFromDiscriminatorValue` and `GetFieldDeserializers()`,
//                 and updates deserializer lambdas safely.
//   - python:     switches dataclasses with required fields to `kw_only=True`,
//                 removes `Optional[...]` / `= None` on required fields, and
//                 updates `create_from_discriminator_value` to initialize defaults
//                 and required nullable fields cleanly.
//
// Removal tracking:
// Eliminate this tool once Microsoft Kiota natively supports non-nullable
// required properties across generators:
//   - https://github.com/microsoft/kiota/issues/3911 (Kiota v2.0)
//   - https://github.com/microsoft/kiota/issues/3492 (Kiota v3.0)

using System.CommandLine;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

var languageOption = new Option<string>("--language", "-l")
{
    Description = "Target SDK language to post-process (typescript, csharp, python).",
    Required = true,
}.AcceptOnlyFromAmong("typescript", "csharp", "python");

var specOption = new Option<FileInfo>("--spec", "-s")
{
    Description = "Path to the OpenAPI JSON specification.",
    Required = true,
};

var outputOption = new Option<DirectoryInfo>("--output", "-o")
{
    Description = "Path to the Kiota-generated root directory.",
    Required = true,
};

var rootCommand = new RootCommand("Apply OpenAPI required/non-nullable constraints to Kiota-generated SDK models.")
{
    languageOption,
    specOption,
    outputOption,
};

rootCommand.SetAction(parseResult =>
{
    var language = parseResult.GetValue(languageOption)!;
    var specFile = parseResult.GetValue(specOption)!;
    var outputDir = parseResult.GetValue(outputOption)!;

    if (!specFile.Exists)
    {
        Console.Error.WriteLine($"OpenAPI spec not found: {specFile.FullName}");
        return 1;
    }

    if (!outputDir.Exists)
    {
        Console.Error.WriteLine($"Generated output directory not found: {outputDir.FullName}");
        return 1;
    }

    using var doc = JsonDocument.Parse(File.ReadAllBytes(specFile.FullName));
    var catalog = OpenApiSchemaCatalog.Load(doc.RootElement);

    return language switch
    {
        "typescript" => TypeScriptProcessor.Process(catalog, outputDir),
        "csharp" => CSharpProcessor.Process(catalog, outputDir),
        "python" => PythonProcessor.Process(catalog, outputDir),
        _ => throw new InvalidOperationException($"Unsupported language: {language}"),
    };
});

return rootCommand.Parse(args).Invoke();

// ============================================================================
// Shared OpenAPI 3.0 / 3.1 schema catalog
// ============================================================================

internal readonly record struct PropertyConstraint(
    bool IsRequired,
    bool IsNullable,
    bool AcceptsNumericString,
    IReadOnlyList<string>? EnumWireValues);

internal sealed record SchemaInfo(IReadOnlyDictionary<string, PropertyConstraint> Properties, bool IsRequestModel);

internal sealed class OpenApiSchemaCatalog
{
    private readonly Dictionary<string, JsonElement> _rawSchemas;
    private readonly Dictionary<string, string> _normalizedLookup;
    private readonly HashSet<string> _requestSchemas;
    private readonly Dictionary<string, SchemaInfo> _cache = new(StringComparer.Ordinal);

    private OpenApiSchemaCatalog(Dictionary<string, JsonElement> rawSchemas, HashSet<string> requestSchemas)
    {
        _rawSchemas = rawSchemas;
        _requestSchemas = requestSchemas;
        _normalizedLookup = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        foreach (var key in rawSchemas.Keys)
        {
            _normalizedLookup.TryAdd(key, key);
            var normalized = NormalizeKey(key);
            _normalizedLookup.TryAdd(normalized, key);
        }
    }

    public static OpenApiSchemaCatalog Load(JsonElement root)
    {
        var schemas = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        if (root.TryGetProperty("components", out var components)
            && components.ValueKind == JsonValueKind.Object
            && components.TryGetProperty("schemas", out var schemasObj)
            && schemasObj.ValueKind == JsonValueKind.Object)
        {
            foreach (var prop in schemasObj.EnumerateObject())
            {
                schemas[prop.Name] = prop.Value;
            }
        }

        var requestSchemas = new HashSet<string>(StringComparer.Ordinal);
        if (root.TryGetProperty("paths", out var paths) && paths.ValueKind == JsonValueKind.Object)
        {
            foreach (var pathItem in paths.EnumerateObject())
            {
                if (pathItem.Value.ValueKind != JsonValueKind.Object)
                {
                    continue;
                }
                foreach (var operation in pathItem.Value.EnumerateObject())
                {
                    if (operation.Value.ValueKind == JsonValueKind.Object
                        && operation.Value.TryGetProperty("requestBody", out var requestBody))
                    {
                        CollectReferencedSchemas(requestBody, schemas, requestSchemas);
                    }
                }
            }
        }

        return new OpenApiSchemaCatalog(schemas, requestSchemas);
    }

    private static void CollectReferencedSchemas(
        JsonElement node,
        Dictionary<string, JsonElement> schemas,
        HashSet<string> collected)
    {
        switch (node.ValueKind)
        {
            case JsonValueKind.Object:
                if (node.TryGetProperty("$ref", out var refProp)
                    && refProp.ValueKind == JsonValueKind.String
                    && refProp.GetString() is { } refStr
                    && refStr.StartsWith("#/components/schemas/", StringComparison.Ordinal))
                {
                    var refName = refStr["#/components/schemas/".Length..];
                    if (collected.Add(refName) && schemas.TryGetValue(refName, out var target))
                    {
                        CollectReferencedSchemas(target, schemas, collected);
                    }
                }
                foreach (var prop in node.EnumerateObject())
                {
                    CollectReferencedSchemas(prop.Value, schemas, collected);
                }
                break;
            case JsonValueKind.Array:
                foreach (var item in node.EnumerateArray())
                {
                    CollectReferencedSchemas(item, schemas, collected);
                }
                break;
        }
    }

    public SchemaInfo? FindSchema(string className)
    {
        if (!_rawSchemas.ContainsKey(className))
        {
            if (!_normalizedLookup.TryGetValue(className, out var exact)
                && !_normalizedLookup.TryGetValue(NormalizeKey(className), out exact))
            {
                return null;
            }
            className = exact;
        }

        if (_cache.TryGetValue(className, out var cached))
        {
            return cached;
        }

        var required = new HashSet<string>(StringComparer.Ordinal);
        var propSchemas = new Dictionary<string, JsonElement>(StringComparer.Ordinal);
        var visited = new HashSet<string>(StringComparer.Ordinal);

        Visit(_rawSchemas[className], required, propSchemas, visited);

        var props = new Dictionary<string, PropertyConstraint>(StringComparer.Ordinal);
        foreach (var (wireName, propSchema) in propSchemas)
        {
            props[wireName] = new PropertyConstraint(
                IsRequired: required.Contains(wireName),
                IsNullable: IsNullable(propSchema, visited: new HashSet<string>(StringComparer.Ordinal)),
                AcceptsNumericString: AcceptsNumericString(propSchema, visited: new HashSet<string>(StringComparer.Ordinal)),
                EnumWireValues: ExtractEnumWireValues(propSchema, visited: new HashSet<string>(StringComparer.Ordinal)));
        }

        var info = new SchemaInfo(props, _requestSchemas.Contains(className));
        _cache[className] = info;
        return info;
    }

    private void Visit(
        JsonElement schema,
        HashSet<string> required,
        Dictionary<string, JsonElement> properties,
        HashSet<string> visited)
    {
        var resolved = Deref(schema, visited);
        if (resolved is not JsonElement node || node.ValueKind != JsonValueKind.Object)
        {
            return;
        }

        if (node.TryGetProperty("allOf", out var allOf) && allOf.ValueKind == JsonValueKind.Array)
        {
            foreach (var branch in allOf.EnumerateArray())
            {
                Visit(branch, required, properties, visited);
            }
        }

        if (node.TryGetProperty("required", out var reqArr) && reqArr.ValueKind == JsonValueKind.Array)
        {
            foreach (var item in reqArr.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.String && item.GetString() is { } name)
                {
                    required.Add(name);
                }
            }
        }

        if (node.TryGetProperty("properties", out var propsObj) && propsObj.ValueKind == JsonValueKind.Object)
        {
            foreach (var prop in propsObj.EnumerateObject())
            {
                properties[prop.Name] = prop.Value;
            }
        }
    }

    private JsonElement? Deref(JsonElement schema, HashSet<string> visited)
    {
        if (schema.ValueKind != JsonValueKind.Object)
        {
            return null;
        }

        if (schema.TryGetProperty("$ref", out var refProp)
            && refProp.ValueKind == JsonValueKind.String
            && refProp.GetString() is { } refStr
            && refStr.StartsWith("#/components/schemas/", StringComparison.Ordinal))
        {
            var refName = refStr["#/components/schemas/".Length..];
            if (!visited.Add(refName))
            {
                return null;
            }
            return _rawSchemas.TryGetValue(refName, out var target) ? Deref(target, visited) : null;
        }

        return schema;
    }

    private bool IsNullable(JsonElement schema, HashSet<string> visited)
    {
        if (schema.ValueKind != JsonValueKind.Object)
        {
            return false;
        }

        if (schema.TryGetProperty("nullable", out var nullableProp) && nullableProp.ValueKind == JsonValueKind.True)
        {
            return true;
        }

        if (schema.TryGetProperty("type", out var typeProp))
        {
            if (typeProp.ValueKind == JsonValueKind.String && typeProp.GetString() == "null")
            {
                return true;
            }
            if (typeProp.ValueKind == JsonValueKind.Array)
            {
                foreach (var item in typeProp.EnumerateArray())
                {
                    if (item.ValueKind == JsonValueKind.String && item.GetString() == "null")
                    {
                        return true;
                    }
                }
            }
        }

        foreach (var combinator in new[] { "anyOf", "oneOf" })
        {
            if (schema.TryGetProperty(combinator, out var branches) && branches.ValueKind == JsonValueKind.Array)
            {
                foreach (var branch in branches.EnumerateArray())
                {
                    if (IsNullable(branch, visited))
                    {
                        return true;
                    }
                }
            }
        }

        if (schema.TryGetProperty("$ref", out var refProp)
            && refProp.ValueKind == JsonValueKind.String
            && refProp.GetString() is { } refStr
            && refStr.StartsWith("#/components/schemas/", StringComparison.Ordinal))
        {
            var refName = refStr["#/components/schemas/".Length..];
            if (visited.Add(refName) && _rawSchemas.TryGetValue(refName, out var target))
            {
                return IsNullable(target, visited);
            }
        }

        return false;
    }

    private bool AcceptsNumericString(JsonElement schema, HashSet<string> visited)
    {
        if (schema.ValueKind != JsonValueKind.Object)
        {
            return false;
        }

        if (schema.TryGetProperty("type", out var typeProp) && typeProp.ValueKind == JsonValueKind.Array)
        {
            var hasString = false;
            var hasNumeric = false;
            foreach (var item in typeProp.EnumerateArray())
            {
                if (item.ValueKind != JsonValueKind.String)
                {
                    continue;
                }
                var t = item.GetString();
                if (t == "string")
                {
                    hasString = true;
                }
                else if (t is "integer" or "number")
                {
                    hasNumeric = true;
                }
            }
            if (hasString && hasNumeric)
            {
                return true;
            }
        }

        if (schema.TryGetProperty("$ref", out var refProp)
            && refProp.ValueKind == JsonValueKind.String
            && refProp.GetString() is { } refStr
            && refStr.StartsWith("#/components/schemas/", StringComparison.Ordinal))
        {
            var refName = refStr["#/components/schemas/".Length..];
            if (visited.Add(refName) && _rawSchemas.TryGetValue(refName, out var target))
            {
                return AcceptsNumericString(target, visited);
            }
        }

        return false;
    }

    private IReadOnlyList<string>? ExtractEnumWireValues(JsonElement schema, HashSet<string> visited)
    {
        if (schema.ValueKind != JsonValueKind.Object)
        {
            return null;
        }

        if (schema.TryGetProperty("enum", out var enumProp) && enumProp.ValueKind == JsonValueKind.Array)
        {
            var values = new List<string>();
            foreach (var item in enumProp.EnumerateArray())
            {
                if (item.ValueKind == JsonValueKind.String && item.GetString() is { } wireValue)
                {
                    values.Add(wireValue);
                }
            }
            return values.Count > 0 ? values : null;
        }

        if (schema.TryGetProperty("$ref", out var refProp)
            && refProp.ValueKind == JsonValueKind.String
            && refProp.GetString() is { } refStr
            && refStr.StartsWith("#/components/schemas/", StringComparison.Ordinal))
        {
            var refName = refStr["#/components/schemas/".Length..];
            if (visited.Add(refName) && _rawSchemas.TryGetValue(refName, out var target))
            {
                return ExtractEnumWireValues(target, visited);
            }
            return null;
        }

        foreach (var combinator in new[] { "allOf", "anyOf", "oneOf" })
        {
            if (schema.TryGetProperty(combinator, out var branches) && branches.ValueKind == JsonValueKind.Array)
            {
                var merged = new List<string>();
                foreach (var branch in branches.EnumerateArray())
                {
                    if (ExtractEnumWireValues(branch, visited) is { } branchValues)
                    {
                        merged.AddRange(branchValues);
                    }
                }
                if (merged.Count > 0)
                {
                    return merged.Distinct(StringComparer.Ordinal).ToList();
                }
            }
        }

        return null;
    }

    private static string NormalizeKey(string name)
    {
        var sb = new StringBuilder(name.Length);
        foreach (var ch in name)
        {
            if (char.IsLetterOrDigit(ch))
            {
                sb.Append(char.ToLowerInvariant(ch));
            }
        }
        return sb.ToString();
    }
}

// ============================================================================
// TypeScript post-processor
// ============================================================================

internal static class TypeScriptProcessor
{
    private const string TrackingComment =
        "// Strict required/non-nullable properties applied in place by scripts/strict-kiota-models.cs\n" +
        "// (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).";

    private static readonly Regex EnumTypeRegex = new(
        @"^export\s+type\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\(typeof\s+\1Object\)\[keyof\s+typeof\s+\1Object\];$",
        RegexOptions.Compiled);

    private static readonly Regex InterfaceHeaderRegex = new(
        @"^export\s+interface\s+([A-Za-z_][A-Za-z0-9_]*)(\s+extends\s+[^{]+)?\s*\{$",
        RegexOptions.Compiled);

    private static readonly Regex PropertyLineRegex = new(
        @"^(\s*)((?:'[^']+'|""[^""]+""|[A-Za-z_$][A-Za-z0-9_$]*))(\??)\s*:\s*(.+);$",
        RegexOptions.Compiled);

    public static int Process(OpenApiSchemaCatalog catalog, DirectoryInfo outputDir)
    {
        var modelsPath = Path.Combine(outputDir.FullName, "models", "index.ts");
        if (!File.Exists(modelsPath))
        {
            Console.Error.WriteLine($"Kiota TypeScript models file not found: {modelsPath}");
            return 1;
        }

        var modelsText = File.ReadAllText(modelsPath);
        var lines = modelsText.Replace("\r\n", "\n").Split('\n');
        var enumNames = new List<string>();
        var interfaceNames = new List<string>();

        var i = 0;
        while (i < lines.Length)
        {
            var trimmed = lines[i].Trim();

            var enumMatch = EnumTypeRegex.Match(trimmed);
            if (enumMatch.Success)
            {
                enumNames.Add(enumMatch.Groups[1].Value);
                i++;
                continue;
            }

            var ifaceMatch = InterfaceHeaderRegex.Match(trimmed);
            if (ifaceMatch.Success)
            {
                var ifaceName = ifaceMatch.Groups[1].Value;
                interfaceNames.Add(ifaceName);
                var schemaInfo = catalog.FindSchema(ifaceName);
                i++;

                while (i < lines.Length)
                {
                    var memberTrimmed = lines[i].Trim();
                    if (memberTrimmed == "}")
                    {
                        i++;
                        break;
                    }

                    if (memberTrimmed.StartsWith("/**", StringComparison.Ordinal))
                    {
                        while (i < lines.Length)
                        {
                            if (lines[i].Contains("*/", StringComparison.Ordinal))
                            {
                                i++;
                                break;
                            }
                            i++;
                        }
                        continue;
                    }

                    if (schemaInfo is not null)
                    {
                        var propMatch = PropertyLineRegex.Match(lines[i]);
                        if (propMatch.Success)
                        {
                            var indent = propMatch.Groups[1].Value;
                            var rawKey = propMatch.Groups[2].Value;
                            var propName = Unquote(rawKey);
                            var typeText = propMatch.Groups[4].Value.Trim();

                            if (schemaInfo.Properties.TryGetValue(propName, out var constraint))
                            {
                                var finalType = constraint.IsNullable ? typeText : StripNullUnion(typeText);
                                if (schemaInfo.IsRequestModel && constraint.AcceptsNumericString)
                                {
                                    finalType = AddStringUnionToNumber(finalType);
                                }
                                var optToken = constraint.IsRequired ? "" : "?";
                                lines[i] = $"{indent}{rawKey}{optToken}: {finalType};";
                            }
                        }
                    }

                    i++;
                }

                continue;
            }

            i++;
        }

        var updatedModels = string.Join("\n", lines);
        if (!updatedModels.Contains("scripts/strict-kiota-models.cs", StringComparison.Ordinal))
        {
            updatedModels = TrackingComment + "\n" + updatedModels;
        }
        if (!updatedModels.StartsWith("// @ts-nocheck", StringComparison.Ordinal))
        {
            updatedModels = "// @ts-nocheck\n" + updatedModels;
        }

        File.WriteAllText(modelsPath, updatedModels, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));

        var outLines = new List<string>
        {
            "/* eslint-disable */",
            "// Generated by scripts/strict-kiota-models.cs — do not edit manually.",
            "//",
            "// Re-exports only the public model interfaces and enum value companions from",
            "// `./models/index.js` (already tightened in place) so internal Kiota",
            "// serializers, deserializers, and discriminator factories remain private.",
            "",
        };

        var sortedEnums = enumNames.Distinct(StringComparer.Ordinal).OrderBy(static x => x, StringComparer.Ordinal).ToList();
        if (sortedEnums.Count > 0)
        {
            var imports = sortedEnums.SelectMany(static n => new[] { $"{n}Object", $"type {n} as {n}Type" });
            outLines.Add($"import {{ {string.Join(", ", imports)} }} from './models/index.js';");
            outLines.Add("");
            foreach (var n in sortedEnums)
            {
                outLines.Add($"export {{ {n}Object }};");
                outLines.Add($"export const {n} = {n}Object;");
                outLines.Add($"export type {n} = {n}Type;");
            }
            outLines.Add("");
        }

        var sortedInterfaces = interfaceNames.Distinct(StringComparer.Ordinal).OrderBy(static x => x, StringComparer.Ordinal).ToList();
        if (sortedInterfaces.Count > 0)
        {
            outLines.Add("export type {");
            foreach (var name in sortedInterfaces)
            {
                outLines.Add($"    {name},");
            }
            outLines.Add("} from './models/index.js';");
            outLines.Add("");
        }

        var outPath = Path.Combine(outputDir.FullName, "public-models.ts");
        File.WriteAllText(outPath, string.Join("\n", outLines), new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));

        foreach (var file in outputDir.EnumerateFiles("*GeneratedClient.ts"))
        {
            PrependTsNoCheck(file.FullName);
        }

        return 0;
    }

    private static void PrependTsNoCheck(string filePath)
    {
        var content = File.ReadAllText(filePath);
        if (content.StartsWith("// @ts-nocheck", StringComparison.Ordinal))
        {
            return;
        }
        File.WriteAllText(filePath, "// @ts-nocheck\n" + content, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
    }

    private static string Unquote(string rawKey)
    {
        if (rawKey.Length >= 2 && ((rawKey[0] == '\'' && rawKey[^1] == '\'') || (rawKey[0] == '"' && rawKey[^1] == '"')))
        {
            return rawKey[1..^1];
        }
        return rawKey;
    }

    private static string StripNullUnion(string typeText)
    {
        var parts = SplitTopLevelUnion(typeText);
        var kept = parts.Where(static p => !string.Equals(p, "null", StringComparison.Ordinal)).ToList();
        return kept.Count > 0 ? string.Join(" | ", kept) : typeText;
    }

    private static string AddStringUnionToNumber(string typeText)
    {
        var parts = SplitTopLevelUnion(typeText);
        if (!parts.Contains("number", StringComparer.Ordinal) || parts.Contains("string", StringComparer.Ordinal))
        {
            return typeText;
        }
        var numberIndex = parts.FindIndex(static p => string.Equals(p, "number", StringComparison.Ordinal));
        parts.Insert(numberIndex + 1, "string");
        return string.Join(" | ", parts);
    }

    private static List<string> SplitTopLevelUnion(string text)
    {
        var result = new List<string>();
        var depth = 0;
        var start = 0;
        for (var i = 0; i < text.Length; i++)
        {
            switch (text[i])
            {
                case '(' or '[' or '{' or '<':
                    depth++;
                    break;
                case ')' or ']' or '}' or '>':
                    depth--;
                    break;
                case '|' when depth == 0:
                    result.Add(text[start..i].Trim());
                    start = i + 1;
                    break;
            }
        }
        result.Add(text[start..].Trim());
        return result;
    }
}

// ============================================================================
// C# post-processor
// ============================================================================

internal static class CSharpProcessor
{
    private const string TrackingComment =
        "// Strict required/non-nullable properties applied by scripts/strict-kiota-models.cs\n" +
        "// (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).";

    private static readonly Regex ClassDeclRegex = new(
        @"^\s*public\s+partial\s+class\s+([A-Za-z_][A-Za-z0-9_]*)\s*:\s*([^{]+)$",
        RegexOptions.Compiled);

    private static readonly Regex DeserializerEntryRegex = new(
        @"^(\s*\{\s*""([^""]+)""\s*,\s*n\s*=>\s*\{\s*)(@?[A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.+?)(;\s*\}\s*\},?\s*)$",
        RegexOptions.Compiled);

    private static readonly Regex EnumGetRegex = new(
        @"\.GetEnumValue<([^>]+)>\(\)",
        RegexOptions.Compiled);

    private static readonly Regex PropertyDeclRegex = new(
        @"^(\s*public\s+)(.+?)(\??)(\s+)(@?[A-Za-z_][A-Za-z0-9_]*)(\s*\{\s*get;\s*set;\s*\})(\s*=\s*default!;)?\s*$",
        RegexOptions.Compiled);

    public static int Process(OpenApiSchemaCatalog catalog, DirectoryInfo outputDir)
    {
        var modelsDir = Path.Combine(outputDir.FullName, "Models");
        if (!Directory.Exists(modelsDir))
        {
            Console.Error.WriteLine($"Kiota C# Models directory not found: {modelsDir}");
            return 1;
        }

        foreach (var file in Directory.EnumerateFiles(modelsDir, "*.cs").OrderBy(static f => f, StringComparer.Ordinal))
        {
            ProcessFile(catalog, file);
        }

        return 0;
    }

    private static void ProcessFile(OpenApiSchemaCatalog catalog, string filePath)
    {
        var original = File.ReadAllText(filePath);
        var usesCrlf = original.Contains("\r\n", StringComparison.Ordinal);
        var lines = original.Replace("\r\n", "\n").Split('\n').ToList();

        // Find the top-level model class declaration and skip ApiError subclasses.
        string? topClassName = null;
        var topClassLine = -1;
        for (var idx = 0; idx < lines.Count; idx++)
        {
            var m = ClassDeclRegex.Match(lines[idx]);
            if (m.Success)
            {
                var bases = m.Groups[2].Value;
                if (bases.Contains("ApiError", StringComparison.Ordinal))
                {
                    return;
                }
                topClassName = m.Groups[1].Value;
                topClassLine = idx;
                break;
            }
        }

        if (topClassName is null)
        {
            return;
        }

        var schemaInfo = catalog.FindSchema(topClassName);
        if (schemaInfo is null)
        {
            return;
        }

        // First pass: map C# property names to OpenAPI wire names using GetFieldDeserializers()
        // within the top-level class body (braceDepth == 2 inside namespace { class { ... } }).
        var propToWire = new Dictionary<string, string>(StringComparer.Ordinal);
        var braceDepth = 0;
        var inTopClass = false;
        var topClassDepth = 0;

        for (var idx = 0; idx < lines.Count; idx++)
        {
            var line = lines[idx];
            if (idx == topClassLine)
            {
                inTopClass = true;
                topClassDepth = braceDepth + 1;
            }

            if (inTopClass && braceDepth >= topClassDepth)
            {
                // Stop scanning if we enter a nested class declaration.
                if (idx > topClassLine && ClassDeclRegex.IsMatch(line))
                {
                    inTopClass = false;
                }
                else
                {
                    var dm = DeserializerEntryRegex.Match(line);
                    if (dm.Success)
                    {
                        var wireName = dm.Groups[2].Value;
                        var csProp = dm.Groups[3].Value;
                        propToWire[csProp] = wireName;
                    }
                }
            }

            braceDepth += CountBraceDelta(line);
        }

        if (propToWire.Count == 0)
        {
            return;
        }

        var nonNullableProps = new HashSet<string>(StringComparer.Ordinal);
        foreach (var (csProp, wireName) in propToWire)
        {
            if (schemaInfo.Properties.TryGetValue(wireName, out var constraint)
                && constraint.IsRequired
                && !constraint.IsNullable)
            {
                nonNullableProps.Add(csProp);
            }
        }

        if (nonNullableProps.Count == 0)
        {
            return;
        }

        // Second pass: tighten property declarations and deserializer lambdas on top-level class.
        var modified = false;
        var inNullableEnable = false;
        braceDepth = 0;
        inTopClass = false;
        var tightenedProps = new HashSet<string>(StringComparer.Ordinal);
        var requiredEnums = new List<(string WireName, string CsProp, string EnumType, IReadOnlyList<string>? WireValues)>();
        var discriminatorNullCheckIdx = -1;

        for (var idx = 0; idx < lines.Count; idx++)
        {
            var line = lines[idx];
            var trimmed = line.Trim();

            if (trimmed == "#nullable enable")
            {
                inNullableEnable = true;
            }
            else if (trimmed == "#nullable restore" || trimmed == "#nullable disable")
            {
                inNullableEnable = false;
            }

            if (idx == topClassLine)
            {
                inTopClass = true;
                topClassDepth = braceDepth + 1;
            }
            else if (inTopClass && ClassDeclRegex.IsMatch(line))
            {
                inTopClass = false;
            }

            if (inTopClass && braceDepth == topClassDepth)
            {
                var pm = PropertyDeclRegex.Match(line);
                if (pm.Success)
                {
                    var propType = pm.Groups[2].Value.TrimEnd();
                    var qMark = pm.Groups[3].Value;
                    var propName = pm.Groups[5].Value;

                    if (nonNullableProps.Contains(propName) && qMark == "?")
                    {
                        var suffix = inNullableEnable ? " = default!;" : "";
                        lines[idx] = $"{pm.Groups[1].Value}{propType}{pm.Groups[4].Value}{propName}{pm.Groups[6].Value}{suffix}";
                        tightenedProps.Add(propName);
                        modified = true;
                    }
                }
            }
            else if (inTopClass && braceDepth > topClassDepth)
            {
                if (discriminatorNullCheckIdx == -1
                    && trimmed == "if(ReferenceEquals(parseNode, null)) throw new ArgumentNullException(nameof(parseNode));")
                {
                    discriminatorNullCheckIdx = idx;
                }

                var dm = DeserializerEntryRegex.Match(line);
                if (dm.Success)
                {
                    var wireName = dm.Groups[2].Value;
                    var csProp = dm.Groups[3].Value;
                    if (tightenedProps.Contains(csProp))
                    {
                        var rhs = dm.Groups[5].Value.Trim();
                        var enumMatch = EnumGetRegex.Match(rhs);
                        if (enumMatch.Success)
                        {
                            var enumType = enumMatch.Groups[1].Value;
                            var wireValues = schemaInfo.Properties.TryGetValue(wireName, out var enumConstraint)
                                ? enumConstraint.EnumWireValues
                                : null;
                            requiredEnums.Add((wireName, csProp, enumType, wireValues));
                            var wireCheck = wireValues is { Count: > 0 }
                                ? $"n.GetStringValue() is {FormatCSharpStringPattern(wireValues)} && "
                                : "";
                            lines[idx] =
                                $"{dm.Groups[1].Value}{csProp} = {wireCheck}{rhs} is {{ }} v && global::System.Enum.IsDefined(v) ? v : throw new global::System.InvalidOperationException(\"Unrecognized or null value for required enum property '{csProp}'.\"){dm.Groups[6].Value}";
                        }
                        else
                        {
                            lines[idx] = $"{dm.Groups[1].Value}if ({rhs} is {{ }} v) {csProp} = v{dm.Groups[6].Value}";
                        }
                        modified = true;
                    }
                }
            }

            braceDepth += CountBraceDelta(line);
        }

        // Validate presence, exact schema wire string, and defined enum membership for required
        // enum properties inside CreateFromDiscriminatorValue so missing, null, numeric ("0"),
        // or comma-combined ("Suspended, Provisioning") wire values cannot slip through
        // Enum.TryParse or fall back to CLR default(TEnum).
        if (requiredEnums.Count > 0 && discriminatorNullCheckIdx >= 0)
        {
            var indent = new string(lines[discriminatorNullCheckIdx].TakeWhile(char.IsWhiteSpace).ToArray());
            var guardLines = new List<string>(requiredEnums.Count);
            for (var enumIdx = 0; enumIdx < requiredEnums.Count; enumIdx++)
            {
                var (wireName, csProp, enumType, wireValues) = requiredEnums[enumIdx];
                var nodeVar = $"__enumNode_{enumIdx}";
                var wireGuard = wireValues is { Count: > 0 }
                    ? $" || {nodeVar}.GetStringValue() is not {FormatCSharpStringPattern(wireValues)}"
                    : "";
                guardLines.Add(
                    $"{indent}if (parseNode.GetChildNode(\"{wireName}\") is not {{ }} {nodeVar}{wireGuard} || {nodeVar}.GetEnumValue<{enumType}>() is not {{ }} __enum_{enumIdx} || !global::System.Enum.IsDefined(__enum_{enumIdx})) throw new global::System.InvalidOperationException(\"Missing, null, or unrecognized value for required enum property '{csProp}'.\");");
            }
            lines.InsertRange(discriminatorNullCheckIdx + 1, guardLines);
            modified = true;
        }

        if (!modified)
        {
            return;
        }

        var result = string.Join(usesCrlf ? "\r\n" : "\n", lines);
        if (!result.Contains("scripts/strict-kiota-models.cs", StringComparison.Ordinal))
        {
            var nl = usesCrlf ? "\r\n" : "\n";
            var marker = "// <auto-generated/>" + nl;
            var commentBlock = TrackingComment.Replace("\n", nl) + nl;
            result = result.StartsWith(marker, StringComparison.Ordinal)
                ? marker + commentBlock + result[marker.Length..]
                : commentBlock + result;
        }

        File.WriteAllText(filePath, result, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
    }

    private static string FormatCSharpStringPattern(IReadOnlyList<string> wireValues)
    {
        var literals = wireValues.Select(EscapeCSharpStringLiteral).ToList();
        return literals.Count == 1
            ? literals[0]
            : "(" + string.Join(" or ", literals) + ")";
    }

    private static string EscapeCSharpStringLiteral(string value)
    {
        var sb = new StringBuilder(value.Length + 2);
        sb.Append('"');
        foreach (var ch in value)
        {
            switch (ch)
            {
                case '\\': sb.Append(@"\\"); break;
                case '"': sb.Append(@"\"""); break;
                case '\r': sb.Append(@"\r"); break;
                case '\n': sb.Append(@"\n"); break;
                case '\t': sb.Append(@"\t"); break;
                default: sb.Append(ch); break;
            }
        }
        sb.Append('"');
        return sb.ToString();
    }

    private static int CountBraceDelta(string line)
    {
        var delta = 0;
        var inString = false;
        var escaped = false;
        for (var i = 0; i < line.Length; i++)
        {
            var ch = line[i];
            if (escaped)
            {
                escaped = false;
                continue;
            }
            if (ch == '\\' && inString)
            {
                escaped = true;
                continue;
            }
            if (ch == '"')
            {
                inString = !inString;
                continue;
            }
            if (!inString && ch == '/' && i + 1 < line.Length && line[i + 1] == '/')
            {
                break;
            }
            if (!inString)
            {
                if (ch == '{') delta++;
                else if (ch == '}') delta--;
            }
        }
        return delta;
    }
}

// ============================================================================
// Python post-processor
// ============================================================================

internal static class PythonProcessor
{
    private const string TrackingComment =
        "# Strict required/non-nullable fields applied by scripts/strict-kiota-models.cs\n" +
        "# (track microsoft/kiota#3911 and microsoft/kiota#3492 for native generator support).";

    private static readonly Regex ClassDeclRegex = new(
        @"^class\s+([A-Za-z_][A-Za-z0-9_]*)\(([^)]+)\):\s*$",
        RegexOptions.Compiled);

    private static readonly Regex DeserializerEntryRegex = new(
        @"^\s*""([^""]+)""\s*:\s*lambda\s+n\s*:\s*setattr\(self,\s*'([A-Za-z_][A-Za-z0-9_]*)',",
        RegexOptions.Compiled);

    private static readonly Regex FieldDeclRegex = new(
        @"^(    )([A-Za-z_][A-Za-z0-9_]*):\s*(.+?)(\s*=\s*None)?\s*$",
        RegexOptions.Compiled);

    private static readonly Regex DataclassImportRegex = new(
        @"^from dataclasses import (.+)$",
        RegexOptions.Compiled);

    public static int Process(OpenApiSchemaCatalog catalog, DirectoryInfo outputDir)
    {
        var modelsDir = Path.Combine(outputDir.FullName, "models");
        if (!Directory.Exists(modelsDir))
        {
            Console.Error.WriteLine($"Kiota Python models directory not found: {modelsDir}");
            return 1;
        }

        foreach (var file in Directory.EnumerateFiles(modelsDir, "*.py").OrderBy(static f => f, StringComparer.Ordinal))
        {
            if (Path.GetFileName(file) == "__init__.py")
            {
                continue;
            }
            ProcessFile(catalog, file);
        }

        return 0;
    }

    private static void ProcessFile(OpenApiSchemaCatalog catalog, string filePath)
    {
        var original = File.ReadAllText(filePath);
        var lines = original.Replace("\r\n", "\n").Split('\n').ToList();

        // Find class declaration and check it is a Parsable dataclass (skip Enum & APIError).
        string? className = null;
        var classLineIdx = -1;
        var dataclassLineIdx = -1;

        for (var i = 0; i < lines.Count; i++)
        {
            if (lines[i].Trim() is "@dataclass" or "@dataclass(kw_only=True)")
            {
                dataclassLineIdx = i;
                continue;
            }

            var cm = ClassDeclRegex.Match(lines[i]);
            if (cm.Success)
            {
                var bases = cm.Groups[2].Value;
                if (dataclassLineIdx == -1 || bases.Contains("Enum", StringComparison.Ordinal) || bases.Contains("APIError", StringComparison.Ordinal))
                {
                    return;
                }
                className = cm.Groups[1].Value;
                classLineIdx = i;
                break;
            }
        }

        if (className is null)
        {
            return;
        }

        var schemaInfo = catalog.FindSchema(className);
        if (schemaInfo is null)
        {
            return;
        }

        // Map Python attribute names to OpenAPI wire names from get_field_deserializers().
        var attrToWire = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var line in lines)
        {
            var dm = DeserializerEntryRegex.Match(line);
            if (dm.Success)
            {
                attrToWire[dm.Groups[2].Value] = dm.Groups[1].Value;
            }
        }

        if (attrToWire.Count == 0)
        {
            return;
        }

        var hasRequiredField = false;
        var modified = false;
        var requiredNullableFields = new List<string>();

        // Tighten field annotations inside the class body before the first method/decorator.
        for (var i = classLineIdx + 1; i < lines.Count; i++)
        {
            var line = lines[i];
            if (line.StartsWith("    @", StringComparison.Ordinal) || line.StartsWith("    def ", StringComparison.Ordinal))
            {
                break;
            }

            var fm = FieldDeclRegex.Match(line);
            if (!fm.Success)
            {
                continue;
            }

            var indent = fm.Groups[1].Value;
            var attrName = fm.Groups[2].Value;
            var typeExpr = fm.Groups[3].Value.Trim();

            if (!attrToWire.TryGetValue(attrName, out var wireName)
                || !schemaInfo.Properties.TryGetValue(wireName, out var constraint)
                || !constraint.IsRequired)
            {
                continue;
            }

            hasRequiredField = true;
            if (constraint.IsNullable)
            {
                requiredNullableFields.Add(attrName);
            }
            var newType = constraint.IsNullable ? typeExpr : StripPythonOptional(typeExpr);
            var newLine = $"{indent}{attrName}: {newType}";
            if (newLine != line)
            {
                lines[i] = newLine;
                modified = true;
            }
        }

        if (!hasRequiredField || !modified)
        {
            return;
        }

        // Use kw_only=True so required fields without defaults can appear in any order
        // alongside optional fields that retain `= None`.
        lines[dataclassLineIdx] = "@dataclass(kw_only=True)";

        // Ensure `MISSING` and `fields` are imported from `dataclasses`.
        for (var i = 0; i < lines.Count; i++)
        {
            var im = DataclassImportRegex.Match(lines[i]);
            if (im.Success)
            {
                var names = im.Groups[1].Value
                    .Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
                    .ToHashSet(StringComparer.Ordinal);
                names.Add("MISSING");
                names.Add("fields");
                lines[i] = $"from dataclasses import {string.Join(", ", names.OrderBy(static n => n, StringComparer.Ordinal))}";
                break;
            }
        }

        // Update `create_from_discriminator_value` so Kiota can allocate an instance
        // before running `get_field_deserializers()`, while initializing optional
        // defaults, default_factory fields, and required nullable fields cleanly.
        var returnNeedle = $"        return {className}()";
        var returnIdx = lines.FindIndex(l => l == returnNeedle);
        if (returnIdx >= 0)
        {
            lines.RemoveAt(returnIdx);
            var bodyLines = new List<string>
            {
                $"        instance = {className}.__new__({className})",
                $"        for _f in fields({className}):",
                "            if _f.default is not MISSING:",
                "                setattr(instance, _f.name, _f.default)",
                "            elif _f.default_factory is not MISSING:",
                "                setattr(instance, _f.name, _f.default_factory())",
            };
            foreach (var nullableAttr in requiredNullableFields)
            {
                bodyLines.Add($"        instance.{nullableAttr} = None");
            }
            bodyLines.Add("        return instance");
            lines.InsertRange(returnIdx, bodyLines);
        }

        var result = string.Join("\n", lines);
        if (!result.Contains("scripts/strict-kiota-models.cs", StringComparison.Ordinal))
        {
            result = TrackingComment + "\n" + result;
        }

        File.WriteAllText(filePath, result, new UTF8Encoding(encoderShouldEmitUTF8Identifier: false));
    }

    private static string StripPythonOptional(string typeExpr)
    {
        if (typeExpr.StartsWith("Optional[", StringComparison.Ordinal) && typeExpr.EndsWith(']'))
        {
            return typeExpr["Optional[".Length..^1].Trim();
        }
        return typeExpr;
    }
}
