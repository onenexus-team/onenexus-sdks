using System;
using System.Collections.Generic;
using System.Diagnostics.CodeAnalysis;
using System.IO;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;
using Microsoft.Kiota.Abstractions;
using Microsoft.Kiota.Abstractions.Serialization;
using Microsoft.Kiota.Serialization.Json;
using SystemJsonElement = System.Text.Json.JsonElement;

namespace OneNexus.Sdk.Chronicle;

/// <summary>
/// Per-client Kiota JSON parse-node factory that rejects structural JSON type mismatches
/// (such as non-array values for object/primitive collections or non-object values for object models)
/// instead of silently coercing them to empty collections or empty objects.
/// </summary>
internal sealed class StrictJsonParseNodeFactory : IParseNodeFactory
{
    internal static StrictJsonParseNodeFactory Instance { get; } = new StrictJsonParseNodeFactory();

    public string ValidContentType => "application/json";

    public async Task<IParseNode> GetRootParseNodeAsync(
        string contentType,
        Stream content,
        CancellationToken cancellationToken = default)
    {
        ArgumentException.ThrowIfNullOrEmpty(contentType);
        ArgumentNullException.ThrowIfNull(content);

        var mediaType = contentType.Split(';', 2)[0].Trim();
        if (!mediaType.Equals(ValidContentType, StringComparison.OrdinalIgnoreCase)
            && !mediaType.EndsWith("+json", StringComparison.OrdinalIgnoreCase))
        {
            throw new ArgumentOutOfRangeException(nameof(contentType), $"Expected a JSON content type, got '{contentType}'.");
        }

        using JsonDocument document = await JsonDocument.ParseAsync(content, cancellationToken: cancellationToken).ConfigureAwait(false);
        return new StrictJsonParseNode(document.RootElement.Clone());
    }

    private sealed class StrictJsonParseNode : IParseNode
    {
        private readonly SystemJsonElement _element;
        private readonly JsonParseNode _inner;

        internal StrictJsonParseNode(SystemJsonElement element)
        {
            _element = element;
            _inner = new JsonParseNode(element);
        }

        public Action<IParsable>? OnBeforeAssignFieldValues { get; set; }

        public Action<IParsable>? OnAfterAssignFieldValues { get; set; }

        public IParseNode? GetChildNode(string identifier)
        {
            ArgumentException.ThrowIfNullOrEmpty(identifier);
            if (_element.ValueKind == JsonValueKind.Object && _element.TryGetProperty(identifier, out SystemJsonElement child))
            {
                return CreateChild(child);
            }
            return null;
        }

        public T GetObjectValue<T>(ParsableFactory<T> factory) where T : IParsable
        {
            ArgumentNullException.ThrowIfNull(factory);
            if (_element.ValueKind != JsonValueKind.Object)
            {
                throw new InvalidDataException($"Expected JSON object for {typeof(T).Name}, got {_element.ValueKind}.");
            }

            T item = factory(this);
            IDictionary<string, Action<IParseNode>> fieldDeserializers = item.GetFieldDeserializers();
            if (fieldDeserializers.Count == 0 && item is IAdditionalDataHolder)
            {
                _inner.OnBeforeAssignFieldValues = OnBeforeAssignFieldValues;
                _inner.OnAfterAssignFieldValues = OnAfterAssignFieldValues;
                return _inner.GetObjectValue(factory);
            }

            OnBeforeAssignFieldValues?.Invoke(item);
            foreach (JsonProperty property in _element.EnumerateObject())
            {
                if (fieldDeserializers.TryGetValue(property.Name, out Action<IParseNode>? deserializer)
                    && property.Value.ValueKind != JsonValueKind.Null)
                {
                    deserializer(CreateChild(property.Value));
                }
            }
            OnAfterAssignFieldValues?.Invoke(item);
            return item;
        }

        public IEnumerable<T> GetCollectionOfObjectValues<T>(ParsableFactory<T> factory) where T : IParsable
        {
            ArgumentNullException.ThrowIfNull(factory);
            if (_element.ValueKind != JsonValueKind.Array)
            {
                throw new InvalidDataException($"Expected JSON array for {typeof(T).Name} collection, got {_element.ValueKind}.");
            }

            var items = new List<T>(_element.GetArrayLength());
            foreach (SystemJsonElement element in _element.EnumerateArray())
            {
                items.Add(CreateChild(element).GetObjectValue(factory));
            }
            return items;
        }

        public IEnumerable<T> GetCollectionOfPrimitiveValues<[DynamicallyAccessedMembers(DynamicallyAccessedMemberTypes.PublicFields)] T>()
        {
            if (_element.ValueKind != JsonValueKind.Array)
            {
                throw new InvalidDataException($"Expected JSON array for {typeof(T).Name} collection, got {_element.ValueKind}.");
            }
            return _inner.GetCollectionOfPrimitiveValues<T>();
        }

        public IEnumerable<T?> GetCollectionOfEnumValues<[DynamicallyAccessedMembers(DynamicallyAccessedMemberTypes.PublicFields)] T>()
            where T : struct, Enum
        {
            if (_element.ValueKind != JsonValueKind.Array)
            {
                throw new InvalidDataException($"Expected JSON array for {typeof(T).Name} collection, got {_element.ValueKind}.");
            }
            return _inner.GetCollectionOfEnumValues<T>();
        }

        public string? GetStringValue() => _inner.GetStringValue();
        public bool? GetBoolValue() => _inner.GetBoolValue();
        public byte? GetByteValue() => _inner.GetByteValue();
        public sbyte? GetSbyteValue() => _inner.GetSbyteValue();
        public int? GetIntValue() => _inner.GetIntValue();
        public float? GetFloatValue() => _inner.GetFloatValue();
        public long? GetLongValue() => _inner.GetLongValue();
        public double? GetDoubleValue() => _inner.GetDoubleValue();
        public decimal? GetDecimalValue() => _inner.GetDecimalValue();
        public Guid? GetGuidValue() => _inner.GetGuidValue();
        public DateTimeOffset? GetDateTimeOffsetValue() => _inner.GetDateTimeOffsetValue();
        public TimeSpan? GetTimeSpanValue() => _inner.GetTimeSpanValue();
        public Date? GetDateValue() => _inner.GetDateValue();
        public Time? GetTimeValue() => _inner.GetTimeValue();
        public byte[]? GetByteArrayValue() => _inner.GetByteArrayValue();
        public T? GetEnumValue<[DynamicallyAccessedMembers(DynamicallyAccessedMemberTypes.PublicFields)] T>()
            where T : struct, Enum => _inner.GetEnumValue<T>();

        private StrictJsonParseNode CreateChild(SystemJsonElement element) => new StrictJsonParseNode(element)
        {
            OnBeforeAssignFieldValues = OnBeforeAssignFieldValues,
            OnAfterAssignFieldValues = OnAfterAssignFieldValues,
        };
    }
}
