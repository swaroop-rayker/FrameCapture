#pragma once

// Per-stage timing for profiling runs (perf/PLAN.md).
//
// Off unless `FC_PERF_TRACE` names a directory. Off, every call here is one load of a
// constant bool. On, an event is one `fetch_add` and a 32-byte store into a buffer
// allocated before the recording starts, so tracing adds no allocation, no lock and no I/O
// to the hot path (CLAUDE.md hard rule 4). The buffer reaches disk in `flush`, after the
// recording has stopped.

#include "core/timing/qpc_clock.h"

#include <cstdint>
#include <memory>

struct ID3D11Device;
struct ID3D11DeviceContext;

namespace fc::perf {

/// Order is the file format: `perf/analyze.py` names stages by index. Append only.
enum class Stage : std::uint32_t {
    CaptureCallback, ///< WGC callback. value: ns since the compositor's own timestamp
    CaptureWait,     ///< backend queue, callback to `fc-capture`
    StagingCopy,     ///< `submit`. value: encode queue depth afterwards, -1 if dropped
    EncodeWait,      ///< encode queue, push to pop
    ConvertCpu,      ///< recording the compute dispatch
    Pace,            ///< value: duplicates emitted, or -1 when the frame was discarded
    EncodeSubmit,    ///< pool copy, `avcodec_send_frame` and drain. value: pts
    MuxPush,         ///< waiting for room in the mux queue
    MuxWrite,        ///< `Muxer::write`. value: video pts, or -1 for audio
    PreviewOffer,    ///< preview work on `fc-capture`
    AudioEncode,     ///< one buffer through resample and AAC. value: queue depth
    GpuStagingCopy,  ///< GPU time, capture to staging
    GpuConvert,      ///< GPU time, BGRA to NV12
    GpuPoolCopy,     ///< GPU time, NV12 into the encoder's pool
    MuxDepth,        ///< value: mux queue depth, sampled per write
    AwaitingAudio,   ///< a frame discarded because the epoch is unresolved
};

[[nodiscard]] bool enabled() noexcept;

void record(Stage stage, std::int64_t begin_ns, std::int64_t duration_ns, std::int64_t value = 0) noexcept;

/// Writes everything recorded so far to `<dir>/trace_<pid>_<n>.bin` and starts again.
/// Never throws and never fails the caller: a lost trace must not cost a recording.
void flush() noexcept;

/// Times a scope. `value` may be set before it closes.
class Scope {
public:
    explicit Scope(Stage stage) noexcept : begin_ns_(enabled() ? timing::qpc_now_ns() : 0), stage_(stage) {}

    ~Scope() {
        if (begin_ns_ != 0) {
            record(stage_, begin_ns_, timing::qpc_now_ns() - begin_ns_, value);
        }
    }

    Scope(const Scope&) = delete;
    Scope& operator=(const Scope&) = delete;
    Scope(Scope&&) = delete;
    Scope& operator=(Scope&&) = delete;

    std::int64_t value = 0;

private:
    std::int64_t begin_ns_;
    Stage stage_;
};

/// GPU execution time of a span of immediate-context work, from D3D11 timestamp queries.
///
/// A CPU timer around a D3D call measures how long it took to *record* the command. This
/// measures the GPU. Results are collected by later `begin` calls without ever waiting, and
/// a sample whose turn comes round before it is ready is dropped rather than waited for.
/// One instance belongs to one thread. Does nothing when tracing is off.
class GpuTimer {
public:
    explicit GpuTimer(Stage stage) noexcept;
    ~GpuTimer();

    GpuTimer(const GpuTimer&) = delete;
    GpuTimer& operator=(const GpuTimer&) = delete;
    GpuTimer(GpuTimer&&) = delete;
    GpuTimer& operator=(GpuTimer&&) = delete;

    void begin(ID3D11DeviceContext* context) noexcept;
    void end(ID3D11DeviceContext* context) noexcept;
    /// Releases the queries. They belong to a device that a rebuild replaces.
    void reset() noexcept;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
    Stage stage_;
};

} // namespace fc::perf
