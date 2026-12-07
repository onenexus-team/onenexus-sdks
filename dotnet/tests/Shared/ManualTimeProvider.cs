using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;

namespace OneNexus.Sdk.Tests;

internal sealed class ManualTimeProvider : TimeProvider
{
    private readonly Lock _gate = new Lock();
    private readonly List<ManualTimer> _timers = new List<ManualTimer>();
    private DateTimeOffset _now;
    private TaskCompletionSource? _timerRegistered;

    internal ManualTimeProvider(DateTimeOffset start) => _now = start;

    public override DateTimeOffset GetUtcNow()
    {
        lock (_gate)
        {
            return _now;
        }
    }

    // The monotonic clock moves with Advance too.
    public override long TimestampFrequency => TimeSpan.TicksPerSecond;

    public override long GetTimestamp() => GetUtcNow().UtcTicks;

    public override ITimer CreateTimer(TimerCallback callback, object? state, TimeSpan dueTime, TimeSpan period)
    {
        ArgumentNullException.ThrowIfNull(callback);
        var timer = new ManualTimer(this, callback, state);
        timer.Change(dueTime, period);
        return timer;
    }

    internal Task WaitForTimersAsync(int count, CancellationToken cancellationToken = default)
    {
        lock (_gate)
        {
            if (ActiveTimerCountLocked() >= count)
            {
                return Task.CompletedTask;
            }
            _timerRegistered ??= new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            return WaitLoopAsync(count, cancellationToken);
        }

        async Task WaitLoopAsync(int target, CancellationToken ct)
        {
            while (true)
            {
                Task signal;
                lock (_gate)
                {
                    if (ActiveTimerCountLocked() >= target)
                    {
                        return;
                    }
                    _timerRegistered ??= new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
                    signal = _timerRegistered.Task;
                }
                await signal.WaitAsync(ct).ConfigureAwait(false);
            }
        }
    }

    internal void Advance(TimeSpan delta)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(delta, TimeSpan.Zero);
        var due = new List<(TimerCallback Callback, object? State)>();
        lock (_gate)
        {
            _now = _now.Add(delta);
            foreach (ManualTimer timer in _timers)
            {
                if (timer.TryFireLocked(_now, out TimerCallback? callback, out object? state))
                {
                    due.Add((callback!, state));
                }
            }
        }

        foreach ((TimerCallback callback, object? state) in due)
        {
            callback(state);
        }
    }

    private int ActiveTimerCountLocked()
    {
        var active = 0;
        foreach (ManualTimer timer in _timers)
        {
            if (timer.IsScheduledLocked)
            {
                active++;
            }
        }
        return active;
    }

    private void RegisterLocked(ManualTimer timer)
    {
        if (!_timers.Contains(timer))
        {
            _timers.Add(timer);
        }
        TaskCompletionSource? signal = _timerRegistered;
        _timerRegistered = null;
        signal?.TrySetResult();
    }

    private void RemoveLocked(ManualTimer timer) => _timers.Remove(timer);

    private sealed class ManualTimer : ITimer
    {
        private readonly ManualTimeProvider _owner;
        private readonly TimerCallback _callback;
        private readonly object? _state;
        private DateTimeOffset? _dueAt;
        private bool _disposed;

        internal ManualTimer(ManualTimeProvider owner, TimerCallback callback, object? state)
        {
            _owner = owner;
            _callback = callback;
            _state = state;
        }

        internal bool IsScheduledLocked => !_disposed && _dueAt is not null;

        public bool Change(TimeSpan dueTime, TimeSpan period)
        {
            var fireNow = false;
            lock (_owner._gate)
            {
                if (_disposed)
                {
                    return false;
                }
                if (dueTime == Timeout.InfiniteTimeSpan)
                {
                    _dueAt = null;
                    return true;
                }
                if (dueTime <= TimeSpan.Zero)
                {
                    _dueAt = null;
                    fireNow = true;
                }
                else
                {
                    _dueAt = _owner._now.Add(dueTime);
                    _owner.RegisterLocked(this);
                }
            }
            if (fireNow)
            {
                _callback(_state);
            }
            return true;
        }

        internal bool TryFireLocked(DateTimeOffset now, out TimerCallback? callback, out object? state)
        {
            if (!_disposed && _dueAt is DateTimeOffset due && due <= now)
            {
                _dueAt = null;
                callback = _callback;
                state = _state;
                return true;
            }
            callback = null;
            state = null;
            return false;
        }

        public void Dispose()
        {
            lock (_owner._gate)
            {
                _disposed = true;
                _dueAt = null;
                _owner.RemoveLocked(this);
            }
        }

        public ValueTask DisposeAsync()
        {
            Dispose();
            return ValueTask.CompletedTask;
        }
    }
}
