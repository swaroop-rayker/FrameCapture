#include "core/util/perf_trace.h"

#include "core/logging/logger.h"

#include <windows.h>
// Must follow windows.h.
#include <d3d11.h>
#include <wrl/client.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <exception>
#include <filesystem>
#include <fstream>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace fc::perf {
namespace {

using Microsoft::WRL::ComPtr;

struct Event {
    std::int64_t begin_ns;
    std::int64_t duration_ns;
    std::int64_t value;
    std::uint32_t stage;
    std::uint32_t thread_id;
};

static_assert(sizeof(Event) == 32, "perf/analyze.py reads this layout");

/// About six minutes at 144 Hz capture. Past it events are counted and discarded.
constexpr std::size_t kCapacity = std::size_t{1} << 20;

std::wstring read_directory() {
    std::array<wchar_t, 1024> buffer{};
    const DWORD length = ::GetEnvironmentVariableW(L"FC_PERF_TRACE", buffer.data(), static_cast<DWORD>(buffer.size()));
    return length > 0 && length < buffer.size() ? std::wstring{buffer.data(), length} : std::wstring{};
}

struct Trace {
    std::wstring directory;
    std::vector<Event> events = std::vector<Event>(kCapacity);
    std::atomic<std::size_t> next{0};
    std::atomic<int> files{0};
};

std::unique_ptr<Trace> make_trace() noexcept {
    try {
        std::wstring directory = read_directory();
        if (directory.empty()) {
            return nullptr;
        }
        auto created = std::make_unique<Trace>();
        created->directory = std::move(directory);
        return created;
    } catch (const std::exception& e) {
        // No memory for the buffer. The recording matters and the trace does not.
        ::OutputDebugStringA(e.what());
        return nullptr;
    }
}

/// Null when tracing is off.
Trace* trace() noexcept {
    static const std::unique_ptr<Trace> kInstance = make_trace();
    return kInstance.get();
}

} // namespace

bool enabled() noexcept {
    return trace() != nullptr;
}

void record(Stage stage, std::int64_t begin_ns, std::int64_t duration_ns, std::int64_t value) noexcept {
    Trace* const state = trace();
    if (state == nullptr) {
        return;
    }
    const std::size_t index = state->next.fetch_add(1, std::memory_order_relaxed);
    if (index < kCapacity) {
        state->events[index] =
            Event{begin_ns, duration_ns, value, static_cast<std::uint32_t>(stage), ::GetCurrentThreadId()};
    }
}

void flush() noexcept {
    Trace* const state = trace();
    if (state == nullptr) {
        return;
    }
    const std::size_t count = state->next.exchange(0, std::memory_order_acq_rel);
    if (count == 0) {
        return;
    }
    try {
        const std::filesystem::path path =
            std::filesystem::path{state->directory} / ("trace_" + std::to_string(::GetCurrentProcessId()) + "_" +
                                                       std::to_string(state->files.fetch_add(1)) + ".bin");
        std::ofstream out(path, std::ios::binary);
        const std::size_t kept = std::min(count, kCapacity);
        out.write(reinterpret_cast<const char*>(state->events.data()),
                  static_cast<std::streamsize>(kept * sizeof(Event)));
        FC_LOG_INFO(Subsystem::App, "perf trace written",
                    LogFields{}
                        .add("path", path.string())
                        .add("events", static_cast<std::int64_t>(kept))
                        .add("lost", static_cast<std::int64_t>(count - kept))
                        .add("ok", out.good()));
    } catch (const std::exception& e) {
        // Not the logger: it can throw too, and this is the last thing between it and `stop`.
        ::OutputDebugStringA(e.what());
    }
}

// ---------------------------------------------------------------------------
// GpuTimer
// ---------------------------------------------------------------------------

namespace {

struct Sample {
    ComPtr<ID3D11Query> begin;
    ComPtr<ID3D11Query> end;
    std::int64_t issued_ns = 0;
    bool pending = false;
};

} // namespace

struct GpuTimer::Impl {
    std::array<Sample, 32> samples;
    ComPtr<ID3D11Query> disjoint;
    std::size_t head = 0;
    std::uint64_t frequency = 0;
    bool created = false;
    bool disjoint_open = false;
    bool active = false;

    bool create(ID3D11DeviceContext* context) {
        ComPtr<ID3D11Device> device;
        context->GetDevice(&device);
        const D3D11_QUERY_DESC timestamp{D3D11_QUERY_TIMESTAMP, 0};
        const D3D11_QUERY_DESC disjoint_desc{D3D11_QUERY_TIMESTAMP_DISJOINT, 0};
        for (Sample& sample : samples) {
            if (FAILED(device->CreateQuery(&timestamp, &sample.begin)) ||
                FAILED(device->CreateQuery(&timestamp, &sample.end))) {
                return false;
            }
        }
        return SUCCEEDED(device->CreateQuery(&disjoint_desc, &disjoint));
    }
};

GpuTimer::GpuTimer(Stage stage) noexcept : stage_(stage) {}

GpuTimer::~GpuTimer() = default;

void GpuTimer::reset() noexcept {
    impl_.reset();
}

void GpuTimer::begin(ID3D11DeviceContext* context) noexcept {
    if (!enabled() || context == nullptr) {
        return;
    }
    if (!impl_) {
        impl_ = std::make_unique<Impl>();
        impl_->created = impl_->create(context);
    }
    if (!impl_->created) {
        return;
    }

    // The tick rate, once per device. The counter is a fixed-rate crystal on both vendors
    // here; bracketing every span with its own disjoint query would overlap them across the
    // two threads that share this context.
    if (impl_->frequency == 0) {
        if (!impl_->disjoint_open) {
            context->Begin(impl_->disjoint.Get());
            context->End(impl_->disjoint.Get());
            impl_->disjoint_open = true;
        }
        D3D11_QUERY_DATA_TIMESTAMP_DISJOINT data{};
        if (context->GetData(impl_->disjoint.Get(), &data, sizeof(data), D3D11_ASYNC_GETDATA_DONOTFLUSH) == S_OK) {
            impl_->frequency = data.Frequency;
        }
    }

    for (Sample& sample : impl_->samples) {
        if (!sample.pending || impl_->frequency == 0) {
            continue;
        }
        std::uint64_t from = 0;
        std::uint64_t to = 0;
        if (context->GetData(sample.end.Get(), &to, sizeof(to), D3D11_ASYNC_GETDATA_DONOTFLUSH) != S_OK ||
            context->GetData(sample.begin.Get(), &from, sizeof(from), D3D11_ASYNC_GETDATA_DONOTFLUSH) != S_OK) {
            continue;
        }
        sample.pending = false;
        if (to >= from) {
            const auto ns =
                static_cast<std::int64_t>(static_cast<double>(to - from) * 1e9 / static_cast<double>(impl_->frequency));
            record(stage_, sample.issued_ns, ns);
        }
    }

    Sample& sample = impl_->samples[impl_->head];
    impl_->active = !sample.pending;
    if (impl_->active) {
        sample.issued_ns = timing::qpc_now_ns();
        context->End(sample.begin.Get());
    }
}

void GpuTimer::end(ID3D11DeviceContext* context) noexcept {
    if (!impl_ || !impl_->active || context == nullptr) {
        return;
    }
    Sample& sample = impl_->samples[impl_->head];
    context->End(sample.end.Get());
    sample.pending = true;
    impl_->active = false;
    impl_->head = (impl_->head + 1) % impl_->samples.size();
}

} // namespace fc::perf
